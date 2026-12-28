"""a conversation needs no network"""
from alembic import op

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column('agent_tasks', 'group_id', nullable=True)
    # Without a network the row belongs to one person only. The restrictive policy "own" of 0006 applies as well.
    me = "nullif(current_setting('app.user_id', true), '')"
    op.execute(f"CREATE POLICY no_network ON agent_tasks USING (group_id IS NULL AND owner_id::text = {me}) WITH CHECK (group_id IS NULL AND owner_id::text = {me})")


def downgrade() -> None:
    op.execute("DROP POLICY no_network ON agent_tasks")
    op.execute("DELETE FROM agent_tasks WHERE group_id IS NULL")
    op.alter_column('agent_tasks', 'group_id', nullable=False)
