import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from .api import agent, auth, checks, desktop, inventory, network, system, tenants, workspace
from .core.config import get_settings
from .core.redact import setup_logging
from .database.session import get_engine
from .services.agent import Runner

VERSION = "1.8.0"
setup_logging()
# Everything that waits for a model. In production a process of its own serves these paths, so that they cannot take threads from the rest.
AI_PATHS = ("/api/assistant/ask", "/api/voice/transcribe", "/api/voice/extract", "/api/onboarding/propose")
AI_STARTS = ("/api/agent/live/", "/api/agent/messages", "/api/agent/speed")

_docs = get_settings().environment != "production"


@asynccontextmanager
async def lifespan(_: FastAPI):
    runner = Runner() if get_settings().service_role in ("all", "ai") else None
    if runner:
        runner.start()
    yield
    if runner:
        runner.close()


app = FastAPI(title="Uplinko Agent API", version=VERSION, lifespan=lifespan, description="Network intelligence agent. Designed by DadaDevourer.",
              docs_url="/api/docs" if _docs else None, redoc_url=None, openapi_url="/api/openapi.json" if _docs else None)
for r in (auth.router, inventory.router, network.router, system.router, tenants.router, workspace.router, checks.router, desktop.router, agent.router):
    app.include_router(r, prefix="/api")


@app.middleware("http")
async def headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("Cache-Control", "no-store")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@app.middleware("http")
async def only_own_paths(request: Request, call_next):
    role = get_settings().service_role
    path = request.url.path.rstrip("/")
    if role != "all" and path != "/api/health" and (path in AI_PATHS or path.startswith(AI_STARTS)) != (role == "ai"):
        return JSONResponse({"detail": "This path belongs to another process of the server"}, 421)
    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, exc: RequestValidationError):
    """Field and problem, without the value: it may be a password."""
    return JSONResponse({"detail": [{"type": e["type"], "loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]}, 422)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    if isinstance(exc, DBAPIError) and (exc.connection_invalidated or type(exc.orig).__name__ == "OperationalError"):
        logging.getLogger("uplinko").error("Database not available on %s %s: %s", request.method, request.url.path, type(exc.orig).__name__)
        return JSONResponse({"detail": "The database is not available." + ("" if request.method == "GET" else " Nothing was saved.") + " Try again in a minute."}, 503)
    logging.getLogger("uplinko").exception("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    return JSONResponse({"detail": "Something went wrong on the server. The details are in the server log."}, 500)


@app.get("/api/health", tags=["system"])
def health() -> dict:
    try:
        with get_engine().connect() as c:
            c.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(503, "Database not available") from None
    return {"status": "ok", "version": VERSION}
