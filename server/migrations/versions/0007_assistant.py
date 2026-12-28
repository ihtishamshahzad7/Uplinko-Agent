"""groups of devices, scoped memory, private reminders, plans and open questions, search by meaning"""
import sqlalchemy as sa
from alembic import op

from app.core.config import get_settings

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None

ADMIN = "current_setting('app.is_admin', true) = 'true'"
GROUPS = "ANY (string_to_array(nullif(current_setting('app.group_ids', true), ''), ',')::int[])"
TENANT = "nullif(current_setting('app.tenant_id', true), '')::int"
SCOPE = f"({ADMIN} OR (group_id = {GROUPS} AND ({TENANT} IS NULL OR tenant_id = {TENANT})))"
ME = "coalesce(current_setting('app.user_id', true), '')"  # empty: the server itself


def upgrade() -> None:
    """Adds two tables and some columns with a default. Nothing that is stored is changed."""
    op.create_table('embeddings',
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('object_id', sa.Integer(), nullable=False),
    sa.Column('part', sa.Integer(), nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('model', sa.String(length=120), nullable=False),
    sa.Column('vector', sa.LargeBinary(), nullable=False),
    sa.Column('private', sa.Boolean(), nullable=False),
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
    sa.ForeignKeyConstraint(['group_id'], ['groups.id'], name=op.f('fk_embeddings_group_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name=op.f('fk_embeddings_owner_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_embeddings_tenant_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_embeddings')),
    sa.UniqueConstraint('kind', 'object_id', 'part', name=op.f('uq_embeddings_kind_object_id_part'))
    )
    op.create_index(op.f('ix_embeddings_group_id'), 'embeddings', ['group_id'], unique=False)
    op.create_index(op.f('ix_embeddings_tenant_id'), 'embeddings', ['tenant_id'], unique=False)
    op.create_table('device_groups',
    sa.Column('name', sa.String(length=160), nullable=False),
    sa.Column('code', sa.String(length=64), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('location_id', sa.Integer(), nullable=True),
    sa.Column('organization_id', sa.Integer(), nullable=True),
    sa.Column('parent_id', sa.Integer(), nullable=True),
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
    sa.ForeignKeyConstraint(['group_id'], ['groups.id'], name=op.f('fk_device_groups_group_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['location_id'], ['locations.id'], name=op.f('fk_device_groups_location_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], name=op.f('fk_device_groups_organization_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name=op.f('fk_device_groups_owner_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['parent_id'], ['device_groups.id'], name=op.f('fk_device_groups_parent_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_device_groups_tenant_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_device_groups'))
    )
    op.create_index(op.f('ix_device_groups_group_id'), 'device_groups', ['group_id'], unique=False)
    op.create_index(op.f('ix_device_groups_tenant_id'), 'device_groups', ['tenant_id'], unique=False)
    op.add_column('agent_tasks', sa.Column('plan', sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
    op.add_column('agent_tasks', sa.Column('pending', sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
    op.add_column('agent_tasks', sa.Column('timezone', sa.String(length=64), nullable=False, server_default=sa.text("'UTC'")))
    op.add_column('network_devices', sa.Column('device_group_id', sa.Integer(), nullable=True))
    op.create_foreign_key(op.f('fk_network_devices_device_group_id'), 'network_devices', 'device_groups', ['device_group_id'], ['id'], ondelete='SET NULL')
    op.add_column('notes', sa.Column('scope', sa.String(length=12), nullable=False, server_default=sa.text("'network'")))
    op.add_column('notes', sa.Column('category', sa.String(length=40), nullable=False, server_default=sa.text("''")))
    op.add_column('reminder_notifications', sa.Column('private', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('reminders', sa.Column('private', sa.Boolean(), nullable=False, server_default=sa.false()))
    app = '"' + get_settings().db_app_user.replace('"', '') + '"'
    for t in ("device_groups", "embeddings"):
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {t} TO {app}")
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY group_scope ON {t} USING {SCOPE} WITH CHECK {SCOPE}")
        op.execute(f"CREATE TRIGGER set_tenant BEFORE INSERT OR UPDATE ON {t} FOR EACH ROW EXECUTE FUNCTION set_tenant_from_group()")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {app}")
    for t in ("embeddings", "reminders", "reminder_notifications"):
        op.execute(f"CREATE POLICY own ON {t} AS RESTRICTIVE USING ({ME} = '' OR NOT private OR owner_id::text = {ME})")


def downgrade() -> None:
    for t in ("reminders", "reminder_notifications"):
        op.execute(f"DROP POLICY own ON {t}")
        op.drop_column(t, 'private')
    for c in ("scope", "category"):
        op.drop_column('notes', c)
    for c in ("plan", "pending", "timezone"):
        op.drop_column('agent_tasks', c)
    op.drop_column('network_devices', 'device_group_id')
    op.drop_table('embeddings')
    op.drop_table('device_groups')
