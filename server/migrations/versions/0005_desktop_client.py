"""request keys for the desktop client"""
import sqlalchemy as sa
from alembic import op

from app.core.config import get_settings

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('request_keys',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('key', sa.String(length=80), nullable=False),
    sa.Column('fingerprint', sa.String(length=64), nullable=False),
    sa.Column('status', sa.Integer(), nullable=True),
    sa.Column('response', sa.JSON(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_request_keys_user_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_request_keys')),
    sa.UniqueConstraint('user_id', 'key', name=op.f('uq_request_keys_user_id_key'))
    )
    op.create_index('ix_request_keys_created_at', 'request_keys', ['created_at'], unique=False)
    # Stored answers can contain a client's records. No session that serves a user can read them.
    app = '"' + get_settings().db_app_user.replace('"', '') + '"'
    admin = "current_setting('app.is_admin', true) = 'true'"
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON request_keys TO {app}")
    op.execute("ALTER TABLE request_keys ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY server_only ON request_keys USING ({admin}) WITH CHECK ({admin})")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {app}")


def downgrade() -> None:
    op.drop_table('request_keys')
