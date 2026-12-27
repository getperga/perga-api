"""Add planner item reminders and use status as the sole notification delivery state."""

from alembic import op
import sqlalchemy as sa

revision = '0018_planner_item_reminders'
down_revision = '0017_planner_note_links'

PENDING_INDEX = 'ix_notifications_pending_send_dt'


def upgrade() -> None:
    op.drop_index(PENDING_INDEX, table_name='notifications')
    op.drop_column('notifications', 'is_sent')
    op.create_index(
        PENDING_INDEX, 'notifications', ['send_dt'],
        postgresql_where=sa.text("status = 'pending' AND is_deleted = false"),
    )

    op.create_table(
        'planner_item_reminders',
        sa.Column('planner_item_id', sa.Integer(), nullable=False),
        sa.Column('notification_id', sa.Integer(), nullable=False),
        sa.Column('local_time', sa.String(5), nullable=False),
        sa.ForeignKeyConstraint(['notification_id'], ['notifications.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['planner_item_id'], ['planner_day_items.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('planner_item_id'),
        sa.UniqueConstraint('notification_id'),
    )


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE notification_type = 'planner_item_reminder'")
    op.drop_table('planner_item_reminders')

    op.drop_index(PENDING_INDEX, table_name='notifications')
    op.add_column('notifications', sa.Column('is_sent', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute("UPDATE notifications SET is_sent = true WHERE status = 'sent'")
    op.create_index(
        PENDING_INDEX, 'notifications', ['send_dt'],
        postgresql_where=sa.text("status = 'pending' AND is_sent = false AND is_deleted = false"),
    )
