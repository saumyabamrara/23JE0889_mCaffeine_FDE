import asyncio
import logging
import os

import psycopg
from fastapi import FastAPI
from fastapi.responses import JSONResponse

app = FastAPI(title="Purchase Orders")
logger = logging.getLogger("uvicorn.error")


@app.get("/")
async def home() -> dict[str, str]:
    return {"message": "Purchase Orders app is running"}


def check_database(database_url: str) -> None:
    with psycopg.connect(database_url, connect_timeout=3, sslmode="require") as connection:
        connection.execute("SET LOCAL statement_timeout = '2s'")
        connection.execute("SELECT 1").fetchone()


@app.get("/health")
async def health() -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        try:
            await asyncio.wait_for(asyncio.to_thread(check_database, database_url), timeout=5)
        except (psycopg.Error, TimeoutError, ValueError):
            logger.warning("Database health check failed")
        else:
            return JSONResponse({"status": "ok"}, headers=headers)
    else:
        logger.warning("Database health check failed: DATABASE_URL is missing")

    return JSONResponse({"status": "unavailable"}, status_code=503, headers=headers)
