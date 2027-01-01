"""second factor at sign-in, and more about each session"""
import sqlalchemy as sa
from alembic import op

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('totp_enc', sa.String(length=400), nullable=False, server_default=''))
    op.add_column('users', sa.Column('totp_on', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('users', sa.Column('totp_step', sa.BigInteger(), nullable=False, server_default='0'))
    op.add_column('users', sa.Column('recovery', sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
    op.add_column('user_sessions', sa.Column('client', sa.String(length=60), nullable=False, server_default=''))
    op.add_column('user_sessions', sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for c in ('last_seen_at', 'client'):
        op.drop_column('user_sessions', c)
    for c in ('recovery', 'totp_step', 'totp_on', 'totp_enc'):
        op.drop_column('users', c)
