import hashlib
import os
from pathlib import Path

import bcrypt
import psycopg
from psycopg.rows import dict_row

SCHEMA = Path(__file__).with_name("schema.sql")
DEMO_HASH = "$2b$12$XYJou7ejDxE8e9AipciZfew9MTSoUASiFyaGsQdU8L2471kOj11eC"


def connect():
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise psycopg.OperationalError("Database configuration is missing")
    return psycopg.connect(
        database_url, connect_timeout=4, sslmode="require", row_factory=dict_row
    )


def initialize():
    if not os.getenv("DATABASE_URL"):
        return
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(230889)")
        db.execute(SCHEMA.read_text(encoding="utf-8"))
        with db.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO po_app.users (username,password_hash,can_create,can_approve)
                   VALUES (%s,%s,%s,%s) ON CONFLICT (username) DO NOTHING""",
                [
                    ("creator1", DEMO_HASH, True, False),
                    ("creator2", DEMO_HASH, True, False),
                    ("approver1", DEMO_HASH, False, True),
                    ("lead1", DEMO_HASH, True, True),
                ],
            )


def verify_password(password, account):
    encoded = password.encode("utf-8")
    if len(encoded) > 72:
        return False
    matched = bcrypt.checkpw(encoded, (account["password_hash"] if account else DEMO_HASH).encode())
    return bool(account and matched)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()
