"""One error envelope for every API failure (section 18):
{"error": {"code": "RATE_LIMITED|DEMO_FULL|NOT_FOUND|VALIDATION|SOLD_OUT|UNAUTHORIZED|INTERNAL",
           "message": "..."}}"""

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = structlog.get_logger()

STATUS = {
    "VALIDATION": 422,
    "NOT_FOUND": 404,
    "UNAUTHORIZED": 401,
    "RATE_LIMITED": 429,
    "DEMO_FULL": 503,
    "SOLD_OUT": 409,
    "INTERNAL": 500,
}


class ApiError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    @property
    def status(self) -> int:
        return STATUS.get(self.code, 400)


def envelope(code: str, message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api(_: Request, e: ApiError):
        return envelope(e.code, e.message, e.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, e: RequestValidationError):
        first = e.errors()[0] if e.errors() else {}
        loc = ".".join(str(x) for x in first.get("loc", []) if x != "body")
        return envelope("VALIDATION", f"{loc}: {first.get('msg', 'invalid')}".strip(": "), 422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, e: StarletteHTTPException):
        code = {404: "NOT_FOUND", 401: "UNAUTHORIZED", 405: "VALIDATION"}.get(
            e.status_code, "INTERNAL"
        )
        return envelope(code, str(e.detail), e.status_code)

    @app.exception_handler(Exception)
    async def _crash(_: Request, e: Exception):
        log.exception("unhandled_error", error=type(e).__name__)
        return envelope("INTERNAL", "Something went wrong. Please try again.", 500)
