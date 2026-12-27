from alembic import context
from sqlalchemy import create_engine

from app.core.config import get_settings
from app.models.entities import Base

engine = create_engine(get_settings().owner_db_url)
with engine.connect() as conn:
    context.configure(connection=conn, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()
