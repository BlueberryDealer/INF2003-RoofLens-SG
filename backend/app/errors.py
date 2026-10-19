"""Turn database refusals into HTTP answers (api-spec section 7).

The databases enforce the rules (constraints, validators, unique indexes,
privileges); the API does not re-check them in Python. When the database says
no, this module translates its error code into the right HTTP status, so
"second review -> 409" and "rating 6 -> 400" are the database speaking.

Response body everywhere: {"error": "<code>", "detail": "<message>"}
"""

from __future__ import annotations

import logging

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from pymongo.errors import DuplicateKeyError, OperationFailure, PyMongoError, WriteError

from app.services.reviews import ReviewError

log = logging.getLogger("rooflens.api")

# Postgres SQLSTATE -> (HTTP status, error code)
PG_CODES = {
    "23505": (409, "already_exists"),        # unique_violation
    "23503": (404, "unknown_reference"),     # foreign_key_violation (e.g. unknown block_id)
    "23514": (400, "invalid_value"),         # check_violation
    "23502": (400, "missing_value"),         # not_null_violation
    "22P02": (400, "invalid_input"),         # invalid_text_representation (e.g. 'abc' as a number)
    "57014": (503, "query_timeout"),         # statement_timeout (5 s on the app role)
    "23P01": (409, "slot_taken"),            # exclusion_violation (e.g. a viewing slot already booked)
    "40001": (409, "try_again"),             # serialization_failure
    "40P01": (409, "try_again"),             # deadlock_detected
}


def _body(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code, "detail": detail})


HTTP_CODES = {400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found",
              409: "conflict", 501: "not_implemented"}


def install(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, e: StarletteHTTPException):
        # Same {"error", "detail"} shape for errors raised by the API itself.
        return JSONResponse(status_code=e.status_code, headers=getattr(e, "headers", None),
                            content={"error": HTTP_CODES.get(e.status_code, "error"), "detail": e.detail})

    @app.exception_handler(ReviewError)
    async def review_error(_: Request, e: ReviewError):
        return _body(e.status, e.code, e.detail)

    @app.exception_handler(psycopg.Error)
    async def postgres_error(_: Request, e: psycopg.Error):
        if e.sqlstate and e.sqlstate.startswith("RL"):
            # Our own codes from migration 021's functions: 'RL409' = HTTP 409, with
            # a message written for the user ("this flat is no longer taking offers").
            status = int(e.sqlstate[2:])
            return _body(status, HTTP_CODES.get(status, "refused"), e.diag.message_primary)
        if e.sqlstate in PG_CODES:
            status, code = PG_CODES[e.sqlstate]
            # The constraint name tells the user which rule was broken.
            name = getattr(e.diag, "constraint_name", None) or ""
            return _body(status, code, f"{name}: {e.diag.message_primary}" if name else e.diag.message_primary)
        if e.sqlstate == "42501":
            # insufficient_privilege / row-level security: the API tried something
            # its role may not do. That is a bug in the API, not a user error.
            log.error("privilege refused: %s", e)
            return _body(500, "not_permitted", "the server is not allowed to do that")
        log.exception("postgres error")
        return _body(500, "database_error", "unexpected database error")

    @app.exception_handler(DuplicateKeyError)
    async def mongo_duplicate(_: Request, e: DuplicateKeyError):
        return _body(409, "already_exists", "duplicate key")

    @app.exception_handler(WriteError)
    async def mongo_write(_: Request, e: WriteError):
        if e.code == 121:                    # $jsonSchema validation failed
            return _body(400, "invalid_document", str(e.details.get("errInfo", ""))[:500])
        log.exception("mongo write error")
        return _body(500, "database_error", "unexpected database error")

    @app.exception_handler(OperationFailure)
    async def mongo_failure(_: Request, e: OperationFailure):
        if e.code == 13:                     # Unauthorized: an API bug, as above
            log.error("mongo privilege refused: %s", e)
            return _body(500, "not_permitted", "the server is not allowed to do that")
        log.exception("mongo error")
        return _body(500, "database_error", "unexpected database error")

    @app.exception_handler(PyMongoError)
    async def mongo_down(_: Request, e: PyMongoError):
        log.exception("mongo unavailable")
        return _body(503, "database_unavailable", "MongoDB is not reachable")
