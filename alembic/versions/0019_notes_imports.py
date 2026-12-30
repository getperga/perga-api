"""Store per-user notes import results."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = '0019_notes_imports'
down_revision = '0018_planner_item_reminders'


def upgrade() -> None:
    op.create_table(
        'notes_imports',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('created_dt', sa.DateTime(timezone=True)),
        sa.Column('updated_dt', sa.DateTime(timezone=True)),
        sa.Column('is_deleted', sa.Boolean()),
        sa.Column('deleted_dt', sa.DateTime(timezone=True)),
        sa.Column('filename', sa.String(256), nullable=False),
        sa.Column('file_count', sa.Integer(), nullable=False),
        sa.Column('imported_count', sa.Integer(), nullable=False),
        sa.Column('error_count', sa.Integer(), nullable=False),
        sa.Column('errors', JSONB(), nullable=False),
    )
    op.create_index('ix_notes_imports_id', 'notes_imports', ['id'])
    op.create_index('ix_notes_imports_user_id_id', 'notes_imports', ['user_id', 'id'])


def downgrade() -> None:
    op.drop_table('notes_imports')
