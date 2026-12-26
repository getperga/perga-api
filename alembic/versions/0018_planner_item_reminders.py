"""Link one current email reminder to a planner day item."""

from alembic import op
import sqlalchemy as sa

revision = '0018_planner_item_reminders'
down_revision = '0017_planner_note_links'


def upgrade() -> None:
    op.create_table(
        'planner_item_reminders',
        sa.Column('planner_item_id', sa.Integer(), nullable=False),
        sa.Column('notification_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['notification_id'], ['notifications.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['planner_item_id'], ['planner_day_items.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('planner_item_id'),
        sa.UniqueConstraint('notification_id'),
    )


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE notification_type = 'planner_item_reminder'")
    op.drop_table('planner_item_reminders')
