"""tasks of the agent, connections between devices, private notes"""
import sqlalchemy as sa
from alembic import op

from app.core.config import get_settings

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None

ADMIN = "current_setting('app.is_admin', true) = 'true'"
GROUPS = "ANY (string_to_array(nullif(current_setting('app.group_ids', true), ''), ',')::int[])"
TENANT = "nullif(current_setting('app.tenant_id', true), '')::int"
SCOPE = f"({ADMIN} OR (group_id = {GROUPS} AND ({TENANT} IS NULL OR tenant_id = {TENANT})))"
ME = "coalesce(current_setting('app.user_id', true), '')"  # empty: the server itself


def upgrade() -> None:
    """Adds two tables and one column. Nothing that is stored is changed."""
    op.create_table('agent_tasks',
    sa.Column('instruction', sa.Text(), nullable=False),
    sa.Column('sealed', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('steps', sa.JSON(), nullable=False),
    sa.Column('answer', sa.Text(), nullable=False),
    sa.Column('result', sa.JSON(), nullable=False),
    sa.Column('document_id', sa.Integer(), nullable=True),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('group_id', sa.Integer(), nullable=False),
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
    sa.ForeignKeyConstraint(['document_id'], ['documents.id'], name=op.f('fk_agent_tasks_document_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['group_id'], ['groups.id'], name=op.f('fk_agent_tasks_group_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name=op.f('fk_agent_tasks_owner_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_agent_tasks_tenant_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_agent_tasks'))
    )
    op.create_index(op.f('ix_agent_tasks_group_id'), 'agent_tasks', ['group_id'], unique=False)
    op.create_index('ix_agent_tasks_owner_id_id', 'agent_tasks', ['owner_id', 'id'], unique=False)
    op.create_index('ix_agent_tasks_status_id', 'agent_tasks', ['status', 'id'], unique=False)
    op.create_index(op.f('ix_agent_tasks_tenant_id'), 'agent_tasks', ['tenant_id'], unique=False)
    op.create_table('device_links',
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('device_id', sa.Integer(), nullable=False),
    sa.Column('interface', sa.String(length=120), nullable=False),
    sa.Column('other_id', sa.Integer(), nullable=True),
    sa.Column('other_name', sa.String(length=300), nullable=False),
    sa.Column('other_interface', sa.String(length=120), nullable=False),
    sa.Column('protocol', sa.String(length=12), nullable=False),
    sa.Column('first_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('group_id', sa.Integer(), nullable=False),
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
    sa.ForeignKeyConstraint(['device_id'], ['network_devices.id'], name=op.f('fk_device_links_device_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['group_id'], ['groups.id'], name=op.f('fk_device_links_group_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['other_id'], ['network_devices.id'], name=op.f('fk_device_links_other_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name=op.f('fk_device_links_owner_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_device_links_tenant_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_device_links'))
    )
    op.create_index('ix_device_links_device_id', 'device_links', ['device_id'], unique=False)
    op.create_index(op.f('ix_device_links_group_id'), 'device_links', ['group_id'], unique=False)
    op.create_index('ix_device_links_other_id', 'device_links', ['other_id'], unique=False)
    op.create_index(op.f('ix_device_links_tenant_id'), 'device_links', ['tenant_id'], unique=False)
    op.add_column('notes', sa.Column('private', sa.Boolean(), nullable=False, server_default=sa.false()))
    app = '"' + get_settings().db_app_user.replace('"', '') + '"'
    for t in ("agent_tasks", "device_links"):
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {t} TO {app}")
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY group_scope ON {t} USING {SCOPE} WITH CHECK {SCOPE}")
        op.execute(f"CREATE TRIGGER set_tenant BEFORE INSERT OR UPDATE ON {t} FOR EACH ROW EXECUTE FUNCTION set_tenant_from_group()")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {app}")
    # In addition to the network: what belongs to one person. It also holds for administrators of the program.
    op.execute(f"CREATE POLICY own ON agent_tasks AS RESTRICTIVE USING ({ME} = '' OR owner_id::text = {ME})")
    op.execute(f"CREATE POLICY own ON notes AS RESTRICTIVE USING ({ME} = '' OR NOT private OR owner_id::text = {ME})")


def downgrade() -> None:
    op.execute("DROP POLICY own ON notes")
    op.drop_column('notes', 'private')
    op.drop_table('device_links')
    op.drop_table('agent_tasks')
