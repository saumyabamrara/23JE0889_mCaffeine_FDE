import hmac
import logging
import os
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape

import storage
from database import connect, token_hash, verify_password
from pdf_extract import extract

router = APIRouter()
logger = logging.getLogger("uvicorn.error")
templates = Environment(loader=FileSystemLoader(Path(__file__).parent), autoescape=select_autoescape())
COOKIE = "po_session"
EDITABLE = {"DRAFT", "REJECTED"}
SESSION_HOURS = 8


def render(page, status=200, **context):
    return HTMLResponse(
        templates.get_template("workflow.html").render(page=page, **context),
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


def session_user(request: Request):
    token = request.cookies.get(COOKIE, "")
    if not token or len(token) > 128:
        raise HTTPException(401, "Sign in to continue.")
    with connect() as db:
        user = db.execute(
            """SELECT u.username,u.can_create,u.can_approve FROM po_app.sessions s
               JOIN po_app.users u USING (username) WHERE token_hash=%s AND expires_at > now()""",
            (token_hash(token),),
        ).fetchone()
    if user is None:
        raise HTTPException(401, "Your session expired. Sign in to continue.")
    return {**user, "csrf": token_hash(f"csrf:{token}")}


def verify_csrf(user, csrf):
    if not hmac.compare_digest(csrf.encode("utf-8"), user["csrf"].encode()):
        raise HTTPException(403, "This form expired. Refresh the page and try again.")


def can_edit(user, order):
    return user["can_create"] and user["username"] == order["owner"] and order["status"] in EDITABLE


def order_by_id(db, order_id, *, lock=False):
    query = "SELECT * FROM po_app.orders WHERE id=%s"
    if lock:
        query += " FOR UPDATE"
    order = db.execute(query, (order_id,)).fetchone()
    if order is None:
        raise HTTPException(404, "Purchase order not found.")
    return order


def readable_order(db, order_id, user):
    order = order_by_id(db, order_id)
    if order["owner"] != user["username"] and not (user["can_approve"] and order["status"] == "SUBMITTED"):
        raise HTTPException(404, "Purchase order not found.")
    return order


def order_page(db, user, order, *, items=None, error=None, fields=None, status=200):
    if items is None:
        items = db.execute(
            "SELECT * FROM po_app.items WHERE order_id=%s ORDER BY position", (order["id"],)
        ).fetchall()
    history = db.execute(
        "SELECT * FROM po_app.history WHERE order_id=%s ORDER BY id", (order["id"],)
    ).fetchall()
    return render(
        "order", status, user=user, order=order, items=items, history=history, error=error,
        field_errors=fields or {},
        editable=can_edit(user, order),
        can_decide=user["can_approve"] and order["owner"] != user["username"] and order["status"] == "SUBMITTED",
    )


@router.get("/login", response_class=HTMLResponse)
def login_form():
    return render("login")


@router.post("/login")
def login(request: Request, username: str = Form(), password: str = Form()):
    origin = request.headers.get("origin")
    allowed_origins = {str(request.base_url).rstrip("/"), os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")}
    if origin and origin not in allowed_origins:
        raise HTTPException(403, "Open the sign-in form on this site.")
    username = username.strip().lower()
    with connect() as db:
        account = db.execute("SELECT * FROM po_app.users WHERE username=%s", (username,)).fetchone()
        if not verify_password(password, account):
            return render("login", 401, error="The username or password is incorrect.")
        token = token_urlsafe(32)
        db.execute("DELETE FROM po_app.sessions WHERE expires_at <= now()")
        db.execute(
            "INSERT INTO po_app.sessions VALUES (%s,%s,now() + %s * interval '1 hour')",
            (token_hash(token), username, SESSION_HOURS),
        )
    response = RedirectResponse("/orders", 303)
    response.set_cookie(
        COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True,
        secure=request.url.scheme == "https" or bool(os.getenv("RENDER")), samesite="lax",
    )
    return response


@router.post("/logout")
def logout(request: Request, user=Depends(session_user), csrf: str = Form()):
    verify_csrf(user, csrf)
    with connect() as db:
        db.execute("DELETE FROM po_app.sessions WHERE token_hash=%s", (token_hash(request.cookies[COOKIE]),))
    response = RedirectResponse("/login", 303)
    response.delete_cookie(COOKIE)
    return response


@router.get("/orders")
def orders(user=Depends(session_user)):
    with connect() as db:
        mine = db.execute(
            """SELECT id,number,owner,vendor,status,document_total FROM po_app.orders
               WHERE owner=%s ORDER BY created_at DESC""", (user["username"],)
        ).fetchall() if user["can_create"] else []
        queue = db.execute(
            """SELECT id,number,owner,vendor,status,document_total FROM po_app.orders
               WHERE status='SUBMITTED' ORDER BY created_at"""
        ).fetchall() if user["can_approve"] else []
    return render("orders", user=user, mine=mine, queue=queue)


@router.post("/orders")
def create_order(user=Depends(session_user), csrf: str = Form(), pdf: UploadFile = File()):
    verify_csrf(user, csrf)
    if not user["can_create"]:
        raise HTTPException(403, "Only Creators can create a purchase order.")
    content = pdf.file.read(storage.MAX_BYTES + 1)
    if len(content) > storage.MAX_BYTES:
        raise HTTPException(413, "Upload a PDF that is 5 MB or smaller.")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(422, "Choose a valid PDF.")
    order_id = uuid4()
    key = f"{order_id}.pdf"
    filename = re.split(r"[/\\]", pdf.filename or "original.pdf")[-1][:180] or "original.pdf"
    header, extracted_items = extract(content)
    method = "unreadable"
    fields = dict(zip(("number", "po_date", "vendor", "document_total"), header)) if header else {}
    items = []
    calculated = None
    if header:
        method = "digital_header"
        try:
            fields, items, calculated = parse_details(fields.copy(), extracted_items, submit=False)
        except ValueError:
            fields, items, calculated = parse_details(fields.copy(), [], submit=False)
        if items:
            method = "digital_line_items"
    storage.upload(key, content)
    try:
        with connect() as db:
            db.execute(
                """INSERT INTO po_app.orders
                   (id,owner,object_key,filename,number,po_date,vendor,document_total,calculated_total,extraction_method)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (order_id, user["username"], key, filename, fields.get("number"), fields.get("po_date"),
                 fields.get("vendor", ""), fields.get("document_total"), calculated, method),
            )
            insert_items(db, order_id, items)
    except psycopg.Error as exc:
        try:
            storage.remove(key)
        except storage.StorageUnavailable:
            logger.warning("Could not clean up an unlinked PO upload")
        if isinstance(exc, psycopg.errors.UniqueViolation):
            raise HTTPException(409, "That PO number already exists.") from None
        raise
    return RedirectResponse(f"/orders/{order_id}", 303)


@router.get("/orders/{order_id}")
def order_details(order_id: UUID, user=Depends(session_user)):
    with connect() as db:
        return order_page(db, user, readable_order(db, order_id, user))


@router.get("/orders/{order_id}/pdf")
def original_pdf(order_id: UUID, user=Depends(session_user)):
    with connect() as db:
        key = readable_order(db, order_id, user)["object_key"]
    return RedirectResponse(storage.signed_url(key), 303, headers={"Cache-Control": "no-store"})


def parse_decimal(value, places=2, ceiling=Decimal("10000000000000")):
    value = re.sub(r"^(?:₹|INR|Rs\.?)\s*", "", value.strip(), flags=re.IGNORECASE).replace(",", "")
    if not re.fullmatch(r"\d{1,18}(?:\.\d{1," + str(places) + r"})?", value):
        raise ValueError
    result = Decimal(value)
    if result >= ceiling:
        raise ValueError
    return result


class InvalidDetails(ValueError):
    def __init__(self, fields):
        self.fields = fields
        super().__init__(" ".join(dict.fromkeys(fields.values())))


def parse_details(fields, items, *, submit):
    fields["number"] = fields["number"].strip().upper() or None
    fields["vendor"] = fields["vendor"].strip()
    errors = {}
    if submit:
        for name, label in (("number", "the PO number"), ("po_date", "the PO date"),
                            ("vendor", "the vendor"), ("document_total", "the printed total")):
            if not (fields[name] or "").strip():
                errors[name] = f"Enter {label}."
    if len(fields["number"] or "") > 100:
        errors["number"] = "Use at most 100 characters for the PO number."
    if len(fields["vendor"]) > 200:
        errors["vendor"] = "Use at most 200 characters for the vendor."
    try:
        fields["po_date"] = date.fromisoformat(fields["po_date"].strip()) if fields["po_date"].strip() else None
    except ValueError:
        errors["po_date"] = "Enter a valid PO date."
    try:
        fields["document_total"] = parse_decimal(fields["document_total"]) if fields["document_total"].strip() else None
    except (ValueError, InvalidOperation):
        errors["document_total"] = "Enter a non-negative printed total with up to two decimal places."
    if errors:
        raise InvalidDetails(errors)
    parsed = []
    for i, row in enumerate(items, start=1):
        row = {name: value.strip() for name, value in row.items()}
        try:
            quantity = parse_decimal(row["quantity"], 3, Decimal("1000000000"))
            unit_price = parse_decimal(row["unit_price"])
            line_total = parse_decimal(row["line_total"])
            if not row["sku"] or not row["description"] or quantity <= 0 or unit_price <= 0:
                raise ValueError
        except (ValueError, InvalidOperation):
            raise InvalidDetails({f"line_{i}": f"Line {i} needs a SKU, description, positive quantity and price, and a valid line amount."}) from None
        if submit and abs(quantity * unit_price - line_total) > 1:
            raise InvalidDetails({f"line_total_{i}": f"Line {i} amount should be {(quantity * unit_price):,.2f} (quantity × unit price)."})
        parsed.append((row["sku"], row["description"], quantity, unit_price, line_total))
    calculated = sum(row[4] for row in parsed) if parsed else None
    if calculated is not None and calculated >= Decimal("10000000000000"):
        raise InvalidDetails({"document_total": "The combined line amount exceeds the maximum supported total."})
    if submit and calculated is not None and abs(calculated - fields["document_total"]) > 1:
        raise InvalidDetails({"document_total": f"The {calculated:,.2f} line-item total differs from the {fields['document_total']:,.2f} printed total."})
    return fields, parsed, calculated


def insert_items(db, order_id, items):
    if items:
        with db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO po_app.items VALUES (%s,%s,%s,%s,%s,%s,%s)",
                [(order_id, i, *item) for i, item in enumerate(items)],
            )


@router.post("/orders/{order_id}")
def edit_order(
    order_id: UUID, user=Depends(session_user), csrf: str = Form(), action: str = Form(),
    number: str = Form(""), po_date: str = Form(""), vendor: str = Form(""),
    document_total: str = Form(""), sku: list[str] = Form(default=[]),
    description: list[str] = Form(default=[]), quantity: list[str] = Form(default=[]),
    unit_price: list[str] = Form(default=[]), line_total: list[str] = Form(default=[]),
):
    verify_csrf(user, csrf)
    if action not in {"save", "submit"}:
        raise HTTPException(422, "Choose Save draft or Submit.")
    if len(sku) > 100 or len({len(sku), len(description), len(quantity), len(unit_price), len(line_total)}) != 1:
        raise HTTPException(422, "Submit up to 100 complete line item rows.")
    item_fields = ("sku", "description", "quantity", "unit_price", "line_total")
    items = [
        dict(zip(item_fields, row))
        for row in zip(sku, description, quantity, unit_price, line_total) if any(x.strip() for x in row)
    ]
    fields = {"number": number, "po_date": po_date, "vendor": vendor, "document_total": document_total}
    with connect() as db:
        order = order_by_id(db, order_id, lock=True)
        if not user["can_create"] or order["owner"] != user["username"]:
            raise HTTPException(403, "Only the creator of this PO can edit or submit it.")
        if order["status"] not in EDITABLE:
            raise HTTPException(409, "This purchase order is locked.")
        try:
            cleaned, parsed, calculated = parse_details(fields.copy(), items, submit=action == "submit")
        except InvalidDetails as exc:
            return order_page(db, user, {**order, **fields}, items=items, error=str(exc), fields=exc.fields, status=422)
        try:
            with db.transaction():
                db.execute(
                    """UPDATE po_app.orders SET number=%s,po_date=%s,vendor=%s,document_total=%s,
                       calculated_total=%s WHERE id=%s""",
                    (cleaned["number"], cleaned["po_date"], cleaned["vendor"], cleaned["document_total"], calculated, order_id),
                )
                db.execute("DELETE FROM po_app.items WHERE order_id=%s", (order_id,))
                insert_items(db, order_id, parsed)
                if action == "submit":
                    change_status(db, order_id, user, "SUBMITTED", "resubmitted" if order["status"] == "REJECTED" else "submitted")
        except psycopg.errors.UniqueViolation:
            message = "That PO number already exists."
            return order_page(db, user, {**order, **fields}, items=items, error=message, fields={"number": message}, status=409)
    return RedirectResponse(f"/orders/{order_id}", 303)


def change_status(db, order_id, user, status, action, remark=""):
    db.execute("UPDATE po_app.orders SET status=%s WHERE id=%s", (status, order_id))
    db.execute(
        "INSERT INTO po_app.history (order_id,actor,action,remark) VALUES (%s,%s,%s,%s)",
        (order_id, user["username"], action, remark),
    )


@router.post("/orders/{order_id}/decision")
def decide(order_id: UUID, user=Depends(session_user), csrf: str = Form(),
           action: str = Form(), remark: str = Form("")):
    verify_csrf(user, csrf)
    if not user["can_approve"]:
        raise HTTPException(403, "Only Approvers can decide purchase orders.")
    if action not in {"approve", "reject"}:
        raise HTTPException(422, "Choose Approve or Reject.")
    remark = remark.strip()
    with connect() as db:
        order = order_by_id(db, order_id, lock=True)
        if order["owner"] == user["username"]:
            raise HTTPException(403, "You cannot decide your own purchase order.")
        if order["status"] != "SUBMITTED":
            raise HTTPException(409, "Only submitted purchase orders can be decided.")
        if len(remark) > 1000 or (action == "reject" and not remark):
            return order_page(db, user, order, error="Rejection requires a reason of 1–1,000 characters.", status=422)
        new_status, event = ("APPROVED", "approved") if action == "approve" else ("REJECTED", "rejected")
        change_status(db, order_id, user, new_status, event, remark)
    return RedirectResponse("/orders", 303)
