"""Duplicate protection. A client that sends an Idempotency-Key with a POST can repeat the request after a lost connection:
the work is done once, and the repetition gets the first answer. Requests without the header behave as before."""
import hashlib
import json
from datetime import timedelta

from fastapi import Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from ..auth.deps import COOKIE
from ..auth.security import hash_token
from ..database.session import system_session
from ..models import RequestKey, Tenant, User, UserSession, now

KEEP = timedelta(hours=24)
STUCK = timedelta(minutes=10)
MAX_STORED = 1_000_000


def _user(token: str) -> int | None:
    with system_session() as db:
        s = db.scalar(select(UserSession).where(UserSession.token_hash == hash_token(token)))
        u = db.get(User, s.user_id) if s and s.expires_at > now() else None
        if not u or not u.is_active or u.must_change_password:
            return None
        if u.tenant_id is not None and db.get(Tenant, u.tenant_id).status != "active":
            return None
        return u.id


def _claim(uid: int, key: str, fingerprint: str) -> JSONResponse | None:
    """None = this request does the work. Otherwise the answer to give instead."""
    with system_session() as db:
        db.execute(delete(RequestKey).where(RequestKey.created_at < now() - KEEP))
        db.execute(delete(RequestKey).where(RequestKey.user_id == uid, RequestKey.key == key, RequestKey.status.is_(None), RequestKey.created_at < now() - STUCK))
        db.commit()
        try:
            db.add(RequestKey(user_id=uid, key=key, fingerprint=fingerprint))
            db.commit()
            return None
        except IntegrityError:
            db.rollback()
        r = db.scalar(select(RequestKey).where(RequestKey.user_id == uid, RequestKey.key == key))
        if r is None:
            return JSONResponse({"detail": "Send the request again"}, 409)
        if r.fingerprint != fingerprint:
            return JSONResponse({"detail": "This request key was already used for something else"}, 422)
        if r.status is None:
            return JSONResponse({"detail": "The same request is still being processed"}, 409, {"Retry-After": "3"})
        return JSONResponse(r.response, r.status, {"Idempotency-Replayed": "true"}) if r.status != 204 else JSONResponse(None, 200, {"Idempotency-Replayed": "true"})


def _finish(uid: int, key: str, status: int | None, body: bytes) -> None:
    """Only successes are kept. After a refusal the same key may be used again with the same content."""
    with system_session() as db:
        r = db.scalar(select(RequestKey).where(RequestKey.user_id == uid, RequestKey.key == key))
        if not r:
            return
        if status is None or status >= 300 or len(body) > MAX_STORED:
            db.delete(r)
        else:
            r.status, r.response = status, json.loads(body) if body else None
        db.commit()


class OnceRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            key, token = request.headers.get("idempotency-key", ""), request.cookies.get(COOKIE)
            # Revealed secrets are never stored, so that route has no replay.
            if request.method != "POST" or not key or not token or request.url.path.endswith("/view") or request.headers.get("x-requested-with") != "uplinko":
                return await original(request)
            if not 16 <= len(key) <= 80:
                return JSONResponse({"detail": "The request key must have 16 to 80 characters"}, 422)
            uid = await run_in_threadpool(_user, token)
            if uid is None:
                return await original(request)
            h = hashlib.sha256(f"{request.url.path}?{request.url.query}\n".encode())
            ctype = request.headers.get("content-type", "")
            data = await request.body()
            if ctype.startswith("multipart/") and "boundary=" in ctype:  # the boundary is random for each attempt
                data = data.replace(ctype.split("boundary=")[1].strip('"').encode(), b"")
            h.update(data)
            if (given := await run_in_threadpool(_claim, uid, key, h.hexdigest())) is not None:
                return given
            status, body = None, b""
            try:
                r = await original(request)
                status, body = r.status_code, getattr(r, "body", b"")
                return r
            finally:
                await run_in_threadpool(_finish, uid, key, status, body)
        return handler
