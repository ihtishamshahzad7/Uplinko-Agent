"""Database sessions with group isolation.

Every transaction sets two transaction-local PostgreSQL settings that the row-level-security
policies read (see migrations). A session with no scope sees no group-owned rows at all.
"""
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from ..core.config import get_settings


@lru_cache
def get_engine():
    return create_engine(get_settings().app_db_url, pool_pre_ping=True, pool_size=get_settings().db_pool, max_overflow=get_settings().db_pool,
                         hide_parameters=True)  # error messages and logs never show the values of a statement


@lru_cache
def _factory():
    return sessionmaker(get_engine(), expire_on_commit=False)


@event.listens_for(Session, "after_begin")
def _apply_scope(session: Session, _tx, connection) -> None:
    if connection.dialect.name != "postgresql":
        return
    connection.execute(
        text("SELECT set_config('app.group_ids', :g, true), set_config('app.is_admin', :a, true), set_config('app.tenant_id', :t, true), "
             "set_config('app.user_id', :u, true)"),
        {"g": ",".join(str(i) for i in session.info.get("group_ids", ())),
         "a": "true" if session.info.get("is_admin") else "false", "t": str(session.info.get("tenant_id") or ""), "u": str(session.info.get("user_id") or "")},
    )


def set_scope(db: Session, group_ids: list[int], is_admin: bool, tenant_id: int | None = None, user_id: int | None = None) -> None:
    db.commit()  # the scope is applied when the next transaction begins
    db.info["group_ids"] = list(group_ids)
    db.info["is_admin"] = is_admin
    db.info["tenant_id"] = tenant_id
    db.info["user_id"] = user_id  # empty only for the server itself


def get_db() -> Iterator[Session]:
    with _factory()() as db:
        yield db


def session() -> Session:
    """A session that sees nothing until set_scope is called."""
    return _factory()()


@contextmanager
def system_session() -> Iterator[Session]:
    """Unrestricted session for the CLI and the monitoring worker. Never use it to serve a request."""
    with _factory()() as db:
        db.info["is_admin"] = True
        yield db
