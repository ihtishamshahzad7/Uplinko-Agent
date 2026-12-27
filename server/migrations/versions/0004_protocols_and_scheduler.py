"""protocols and scheduler"""
import sqlalchemy as sa
from alembic import op

from app.core.config import get_settings

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None

NEW_TABLES = ("collection_jobs", "measurements", "interface_samples", "service_checks", "syslog_messages", "certificates")
ADMIN = "current_setting('app.is_admin', true) = 'true'"
GROUPS = "ANY (string_to_array(nullif(current_setting('app.group_ids', true), ''), ',')::int[])"
TENANT = "nullif(current_setting('app.tenant_id', true), '')::int"
SCOPE = f"({ADMIN} OR (group_id = {GROUPS} AND ({TENANT} IS NULL OR tenant_id = {TENANT})))"


def _security() -> None:
    """The same isolation as every other table: the account is copied from the network, and each row must match the session."""
    app = '"' + get_settings().db_app_user.replace('"', '') + '"'
    for t in NEW_TABLES:
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {t} TO {app}")
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY group_scope ON {t} USING {SCOPE} WITH CHECK {SCOPE}")
        op.execute(f"CREATE TRIGGER set_tenant BEFORE INSERT OR UPDATE ON {t} FOR EACH ROW EXECUTE FUNCTION set_tenant_from_group()")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {app}")


def upgrade() -> None:
    op.create_table('collection_jobs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('group_id', sa.Integer(), nullable=False),
    sa.Column('tenant_id', sa.Integer(), nullable=True),
    sa.Column('target_type', sa.String(length=10), nullable=False),
    sa.Column('target_id', sa.Integer(), nullable=False),
    sa.Column('interval_seconds', sa.Integer(), nullable=False),
    sa.Column('next_run_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('lease_owner', sa.String(length=80), nullable=False),
    sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_success_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=False),
    sa.Column('duration_ms', sa.Integer(), nullable=True),
    sa.Column('runs', sa.Integer(), nullable=False),
    sa.Column('consecutive_failures', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['group_id'], ['groups.id'], name=op.f('fk_collection_jobs_group_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_collection_jobs_tenant_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_collection_jobs')),
    sa.UniqueConstraint('target_type', 'target_id', name=op.f('uq_collection_jobs_target_type_target_id'))
    )
    op.create_index(op.f('ix_collection_jobs_group_id'), 'collection_jobs', ['group_id'], unique=False)
    op.create_index('ix_collection_jobs_next', 'collection_jobs', ['next_run_at'], unique=False)
    op.create_table('measurements',
    sa.Column('target_type', sa.String(length=10), nullable=False),
    sa.Column('target_id', sa.Integer(), nullable=False),
    sa.Column('metric', sa.String(length=30), nullable=False),
    sa.Column('value', sa.Float(), nullable=False),
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('group_id', sa.Integer(), nullable=False),
    sa.Column('tenant_id', sa.Integer(), nullable=True),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['group_id'], ['groups.id'], name=op.f('fk_measurements_group_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_measurements_tenant_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_measurements'))
    )
    op.create_index('ix_measurements_at', 'measurements', ['at'], unique=False)
    op.create_index(op.f('ix_measurements_group_id'), 'measurements', ['group_id'], unique=False)
    op.create_index('ix_measurements_series', 'measurements', ['target_type', 'target_id', 'metric', 'at'], unique=False)
    op.create_table('interface_samples',
    sa.Column('device_id', sa.Integer(), nullable=False),
    sa.Column('interface_name', sa.String(length=120), nullable=False),
    sa.Column('seconds', sa.Integer(), nullable=False),
    sa.Column('oper_up', sa.Boolean(), nullable=True),
    sa.Column('rx_bps', sa.BigInteger(), nullable=True),
    sa.Column('tx_bps', sa.BigInteger(), nullable=True),
    sa.Column('errors', sa.BigInteger(), nullable=True),
    sa.Column('discards', sa.BigInteger(), nullable=True),
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('group_id', sa.Integer(), nullable=False),
    sa.Column('tenant_id', sa.Integer(), nullable=True),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['device_id'], ['network_devices.id'], name=op.f('fk_interface_samples_device_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['group_id'], ['groups.id'], name=op.f('fk_interface_samples_group_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_interface_samples_tenant_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_interface_samples'))
    )
    op.create_index('ix_interface_samples_at', 'interface_samples', ['at'], unique=False)
    op.create_index(op.f('ix_interface_samples_group_id'), 'interface_samples', ['group_id'], unique=False)
    op.create_index('ix_interface_samples_series', 'interface_samples', ['device_id', 'interface_name', 'at'], unique=False)
    op.create_table('service_checks',
    sa.Column('name', sa.String(length=160), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('host', sa.String(length=255), nullable=False),
    sa.Column('port', sa.Integer(), nullable=True),
    sa.Column('options', sa.JSON(), nullable=False),
    sa.Column('device_id', sa.Integer(), nullable=True),
    sa.Column('client_id', sa.Integer(), nullable=True),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('interval_seconds', sa.Integer(), nullable=False),
    sa.Column('timeout_seconds', sa.Integer(), nullable=False),
    sa.Column('down_after_failures', sa.Integer(), nullable=False),
    sa.Column('state', sa.String(length=10), nullable=False),
    sa.Column('evidence', sa.Text(), nullable=False),
    sa.Column('response_ms', sa.Float(), nullable=True),
    sa.Column('details', sa.JSON(), nullable=False),
    sa.Column('last_checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_success_at', sa.DateTime(timezone=True), nullable=True),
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
    sa.ForeignKeyConstraint(['client_id'], ['clients.id'], name=op.f('fk_service_checks_client_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['device_id'], ['network_devices.id'], name=op.f('fk_service_checks_device_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['group_id'], ['groups.id'], name=op.f('fk_service_checks_group_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name=op.f('fk_service_checks_owner_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_service_checks_tenant_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_service_checks')),
    sa.UniqueConstraint('group_id', 'name', name=op.f('uq_service_checks_group_id_name'))
    )
    op.create_index(op.f('ix_service_checks_device_id'), 'service_checks', ['device_id'], unique=False)
    op.create_index(op.f('ix_service_checks_group_id'), 'service_checks', ['group_id'], unique=False)
    op.create_index(op.f('ix_service_checks_tenant_id'), 'service_checks', ['tenant_id'], unique=False)
    op.create_table('syslog_messages',
    sa.Column('device_id', sa.Integer(), nullable=False),
    sa.Column('source_ip', sa.String(length=64), nullable=False),
    sa.Column('reported_at', sa.String(length=40), nullable=False),
    sa.Column('facility', sa.String(length=12), nullable=False),
    sa.Column('severity', sa.Integer(), nullable=False),
    sa.Column('program', sa.String(length=80), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('group_id', sa.Integer(), nullable=False),
    sa.Column('tenant_id', sa.Integer(), nullable=True),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['device_id'], ['network_devices.id'], name=op.f('fk_syslog_messages_device_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['group_id'], ['groups.id'], name=op.f('fk_syslog_messages_group_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_syslog_messages_tenant_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_syslog_messages'))
    )
    op.create_index('ix_syslog_messages_at', 'syslog_messages', ['at'], unique=False)
    op.create_index('ix_syslog_messages_device', 'syslog_messages', ['device_id', 'id'], unique=False)
    op.create_index(op.f('ix_syslog_messages_group_id'), 'syslog_messages', ['group_id'], unique=False)
    op.create_index('ix_syslog_messages_group_id_id', 'syslog_messages', ['group_id', 'id'], unique=False)
    op.create_table('certificates',
    sa.Column('check_id', sa.Integer(), nullable=True),
    sa.Column('host', sa.String(length=255), nullable=False),
    sa.Column('port', sa.Integer(), nullable=False),
    sa.Column('fingerprint', sa.String(length=64), nullable=False),
    sa.Column('subject', sa.String(length=500), nullable=False),
    sa.Column('issuer', sa.String(length=500), nullable=False),
    sa.Column('serial', sa.String(length=80), nullable=False),
    sa.Column('sans', sa.JSON(), nullable=False),
    sa.Column('not_before', sa.DateTime(timezone=True), nullable=False),
    sa.Column('not_after', sa.DateTime(timezone=True), nullable=False),
    sa.Column('key', sa.String(length=40), nullable=False),
    sa.Column('signature', sa.String(length=40), nullable=False),
    sa.Column('self_signed', sa.Boolean(), nullable=False),
    sa.Column('chain', sa.JSON(), nullable=False),
    sa.Column('chain_ok', sa.Boolean(), nullable=True),
    sa.Column('chain_error', sa.String(length=300), nullable=False),
    sa.Column('hostname_ok', sa.Boolean(), nullable=True),
    sa.Column('protocols', sa.JSON(), nullable=False),
    sa.Column('weak_ciphers', sa.JSON(), nullable=False),
    sa.Column('grade', sa.String(length=12), nullable=False),
    sa.Column('is_current', sa.Boolean(), nullable=False),
    sa.Column('first_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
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
    sa.ForeignKeyConstraint(['check_id'], ['service_checks.id'], name=op.f('fk_certificates_check_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['group_id'], ['groups.id'], name=op.f('fk_certificates_group_id'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], name=op.f('fk_certificates_owner_id'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_certificates_tenant_id'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_certificates')),
    sa.UniqueConstraint('group_id', 'host', 'port', 'fingerprint', name=op.f('uq_certificates_group_id_host_port_fingerprint'))
    )
    op.create_index(op.f('ix_certificates_check_id'), 'certificates', ['check_id'], unique=False)
    op.create_index(op.f('ix_certificates_group_id'), 'certificates', ['group_id'], unique=False)
    op.create_index(op.f('ix_certificates_tenant_id'), 'certificates', ['tenant_id'], unique=False)
    op.add_column('device_interfaces', sa.Column('counter_bits', sa.Integer(), nullable=False, server_default=sa.text("64")))
    op.add_column('device_interfaces', sa.Column('speed_bps', sa.BigInteger(), nullable=True))
    op.add_column('device_interfaces', sa.Column('rx_bps', sa.BigInteger(), nullable=True))
    op.add_column('device_interfaces', sa.Column('tx_bps', sa.BigInteger(), nullable=True))
    op.add_column('device_interfaces', sa.Column('discards_added', sa.BigInteger(), nullable=False, server_default=sa.text("0")))
    op.add_column('device_interfaces', sa.Column('sample_counters', sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
    op.add_column('device_interfaces', sa.Column('sampled_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('groups', sa.Column('telnet_networks', sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
    op.add_column('monitoring_configs', sa.Column('history_interval_seconds', sa.Integer(), nullable=False, server_default=sa.text("300")))
    op.add_column('monitoring_configs', sa.Column('renew_reminder_days', sa.Integer(), nullable=False, server_default=sa.text("30")))
    op.add_column('network_devices', sa.Column('poll_interval_seconds', sa.Integer(), nullable=True))
    op.add_column('network_devices', sa.Column('timeout_seconds', sa.Integer(), nullable=True))
    op.add_column('network_devices', sa.Column('retries', sa.Integer(), nullable=True))
    op.add_column('network_devices', sa.Column('snmp_options', sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
    op.add_column('network_devices', sa.Column('telnet_approved_for', sa.String(length=64), nullable=False, server_default=sa.text("''")))
    op.add_column('network_devices', sa.Column('telnet_approved_by', sa.String(length=64), nullable=False, server_default=sa.text("''")))
    op.add_column('network_devices', sa.Column('health', sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
    op.add_column('network_devices', sa.Column('measured_at', sa.DateTime(timezone=True), nullable=True))
    _security()


def downgrade() -> None:
    op.drop_column('network_devices', 'measured_at')
    op.drop_column('network_devices', 'health')
    op.drop_column('network_devices', 'telnet_approved_by')
    op.drop_column('network_devices', 'telnet_approved_for')
    op.drop_column('network_devices', 'snmp_options')
    op.drop_column('network_devices', 'retries')
    op.drop_column('network_devices', 'timeout_seconds')
    op.drop_column('network_devices', 'poll_interval_seconds')
    op.drop_column('monitoring_configs', 'renew_reminder_days')
    op.drop_column('monitoring_configs', 'history_interval_seconds')
    op.drop_column('groups', 'telnet_networks')
    op.drop_column('device_interfaces', 'sampled_at')
    op.drop_column('device_interfaces', 'sample_counters')
    op.drop_column('device_interfaces', 'discards_added')
    op.drop_column('device_interfaces', 'tx_bps')
    op.drop_column('device_interfaces', 'rx_bps')
    op.drop_column('device_interfaces', 'speed_bps')
    op.drop_column('device_interfaces', 'counter_bits')
    op.drop_index(op.f('ix_certificates_tenant_id'), table_name='certificates')
    op.drop_index(op.f('ix_certificates_group_id'), table_name='certificates')
    op.drop_index(op.f('ix_certificates_check_id'), table_name='certificates')
    op.drop_table('certificates')
    op.drop_index('ix_syslog_messages_group_id_id', table_name='syslog_messages')
    op.drop_index(op.f('ix_syslog_messages_group_id'), table_name='syslog_messages')
    op.drop_index('ix_syslog_messages_device', table_name='syslog_messages')
    op.drop_index('ix_syslog_messages_at', table_name='syslog_messages')
    op.drop_table('syslog_messages')
    op.drop_index(op.f('ix_service_checks_tenant_id'), table_name='service_checks')
    op.drop_index(op.f('ix_service_checks_group_id'), table_name='service_checks')
    op.drop_index(op.f('ix_service_checks_device_id'), table_name='service_checks')
    op.drop_table('service_checks')
    op.drop_index('ix_interface_samples_series', table_name='interface_samples')
    op.drop_index(op.f('ix_interface_samples_group_id'), table_name='interface_samples')
    op.drop_index('ix_interface_samples_at', table_name='interface_samples')
    op.drop_table('interface_samples')
    op.drop_index('ix_measurements_series', table_name='measurements')
    op.drop_index(op.f('ix_measurements_group_id'), table_name='measurements')
    op.drop_index('ix_measurements_at', table_name='measurements')
    op.drop_table('measurements')
    op.drop_index('ix_collection_jobs_next', table_name='collection_jobs')
    op.drop_index(op.f('ix_collection_jobs_group_id'), table_name='collection_jobs')
    op.drop_table('collection_jobs')
