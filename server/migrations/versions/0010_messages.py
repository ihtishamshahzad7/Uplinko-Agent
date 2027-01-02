"""conversation is stored apart from the tasks"""
import sqlalchemy as sa
from alembic import op

from app.core.config import get_settings

revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None

ADMIN = "current_setting('app.is_admin', true) = 'true'"
GROUPS = "ANY (string_to_array(nullif(current_setting('app.group_ids', true), ''), ',')::int[])"
TENANT = "nullif(current_setting('app.tenant_id', true), '')::int"
SCOPE = f"({ADMIN} OR (group_id = {GROUPS} AND ({TENANT} IS NULL OR tenant_id = {TENANT})))"
ME = "coalesce(current_setting('app.user_id', true), '')"  # empty: the server itself


def upgrade() -> None:
    """Adds one table and one column. Nothing that is stored is changed: earlier conversation stays where it is and is still shown."""
    op.add_column('agent_tasks', sa.Column('lane', sa.String(length=8), nullable=False, server_default='work'))
    op.create_table('agent_messages',
    sa.Column('instruction', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('answer', sa.Text(), nullable=False),
    sa.Column('pending', sa.JSON(), nullable=False),
    sa.Column('result', sa.JSON(), nullable=False),
    sa.Column('task_id', sa.Integer(), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('group_id', sa.Integer(), nullable=True),
    sa.Column('tenant_id', sa.Integer(), nullable=True),
    sa.Column('custom', sa.JSON(), nullable=False),
    sa.Column('owner_id', sa.Integer(), nullable=True),
    sa.Column('source', sa.String(length=20), nullable=False),
    sa.Column('source_ref', sa.String(length=300), nullable=False),
    sa.Column('verification_state', sa.String(length=12), nullable=False),
    sa.Column('last_verified_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['task_id'], ['agent_tasks.id'], name=op.f('fk_agent_messages_task_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['group_id'], ['groups.id'], name=op.f('fk_agent_messages_group_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name=op.f('fk_agent_messages_owner_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_agent_messages_tenant_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_agent_messages'))
    )
    op.create_index(op.f('ix_agent_messages_group_id'), 'agent_messages', ['group_id'], unique=False)
    op.create_index('ix_agent_messages_owner_id_id', 'agent_messages', ['owner_id', 'id'], unique=False)
    op.create_index(op.f('ix_agent_messages_task_id'), 'agent_messages', ['task_id'], unique=False)
    op.create_index(op.f('ix_agent_messages_tenant_id'), 'agent_messages', ['tenant_id'], unique=False)
    app = '"' + get_settings().db_app_user.replace('"', '') + '"'
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON agent_messages TO {app}")
    op.execute("ALTER TABLE agent_messages ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY group_scope ON agent_messages USING {SCOPE} WITH CHECK {SCOPE}")
    op.execute("CREATE TRIGGER set_tenant BEFORE INSERT OR UPDATE ON agent_messages FOR EACH ROW EXECUTE FUNCTION set_tenant_from_group()")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {app}")
    op.execute(f"CREATE POLICY own ON agent_messages AS RESTRICTIVE USING ({ME} = '' OR owner_id::text = {ME})")
    me = "nullif(current_setting('app.user_id', true), '')"
    op.execute(f"CREATE POLICY no_network ON agent_messages USING (group_id IS NULL AND owner_id::text = {me}) WITH CHECK (group_id IS NULL AND owner_id::text = {me})")


def downgrade() -> None:
    op.drop_table('agent_messages')
    op.drop_column('agent_tasks', 'lane')
