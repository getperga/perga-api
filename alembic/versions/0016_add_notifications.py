"""Add notifications with pending, sent, and failed delivery states."""

import sqlalchemy as sa
from alembic import op


revision = '0016_notifications'
down_revision = '0015_user_preferences'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'notifications',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('created_dt', sa.DateTime(timezone=True)),
        sa.Column('updated_dt', sa.DateTime(timezone=True)),
        sa.Column('is_deleted', sa.Boolean()),
        sa.Column('deleted_dt', sa.DateTime(timezone=True)),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('notification_type', sa.String(32), nullable=False),
        sa.Column('context', sa.JSON(), nullable=False),
        sa.Column('send_dt', sa.DateTime(timezone=True), nullable=False),
        sa.Column('is_sent', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('status', sa.String(16), nullable=False, server_default='pending'),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('last_attempt_dt', sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('pending', 'sent', 'failed')", name='ck_notifications_status'),
    )
    op.create_index('ix_notifications_id', 'notifications', ['id'])
    op.create_index('ix_notifications_user_id', 'notifications', ['user_id'])
    op.create_index(
        'ix_notifications_pending_send_dt', 'notifications', ['send_dt'],
        postgresql_where=sa.text("status = 'pending' AND is_sent = false AND is_deleted = false"),
    )


def downgrade() -> None:
    op.drop_table('notifications')
