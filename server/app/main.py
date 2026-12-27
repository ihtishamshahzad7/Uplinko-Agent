import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from .api import auth, checks, inventory, network, system, tenants, workspace
from .core.config import get_settings
from .database.session import get_engine

VERSION = "1.2.0"
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

_docs = get_settings().environment != "production"
app = FastAPI(title="Uplinko Agent API", version=VERSION, description="Network intelligence agent. Designed by DadaDevourer.",
              docs_url="/api/docs" if _docs else None, redoc_url=None, openapi_url="/api/openapi.json" if _docs else None)
for r in (auth.router, inventory.router, network.router, system.router, tenants.router, workspace.router, checks.router):
    app.include_router(r, prefix="/api")


@app.middleware("http")
async def headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("Cache-Control", "no-store")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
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
