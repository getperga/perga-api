"""Store note references separately from literal @ characters in planner items."""

import sqlalchemy as sa
from alembic import op


revision = '0017_planner_note_links'
down_revision = '0016_notifications'
branch_labels = None
depends_on = None

ITEM_TABLES = ('planner_day_items', 'planner_agenda_items')


def upgrade() -> None:
    for table in ITEM_TABLES:
        op.add_column(table, sa.Column('note_links', sa.JSON(), nullable=False, server_default='[]'))


def downgrade() -> None:
    for table in ITEM_TABLES:
        op.drop_column(table, 'note_links')
