import asyncio
import logging
import os
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

import database
import storage
import workflow

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app):
    try:
        await asyncio.to_thread(database.initialize)
    except (psycopg.Error, ValueError):
        logger.error("Could not initialize the purchase order database")
        raise RuntimeError("Purchase order database initialization failed") from None
    yield


app = FastAPI(title="Purchase Orders", lifespan=lifespan)
app.include_router(workflow.router)


@app.middleware("http")
async def limit_upload(request: Request, call_next):
    size = request.headers.get("content-length", "")
    if request.method == "POST" and request.url.path == "/orders" and size.isdecimal():
        if int(size) > storage.MAX_BYTES + 65536:
            return workflow.render("error", 413, error="Upload a PDF that is 5 MB or smaller.")
    return await call_next(request)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return workflow.render("error", exc.status_code, error=exc.detail)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    return workflow.render("error", 422, error="Check that all required form fields were sent.")


@app.exception_handler(psycopg.Error)
@app.exception_handler(storage.StorageUnavailable)
async def service_error(request: Request, exc: Exception):
    logger.warning("Purchase order operation failed (%s)", type(exc).__name__)
    return workflow.render("error", 503, error="A backend service is unavailable. Please try again shortly.")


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
