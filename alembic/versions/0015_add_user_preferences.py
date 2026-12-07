"""Move profile preferences into a one-to-one table and add planner digest settings."""

import sqlalchemy as sa
from alembic import op

revision = '0015_user_preferences'
down_revision = '0014_auth_sessions'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'user_preferences',
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('timezone', sa.String(64), nullable=True),
        sa.Column('week_start_day', sa.String(32), nullable=False, server_default='monday'),
        sa.Column('merge_weekends', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('is_planner_digest_enabled', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('planner_digest_time', sa.Time(), nullable=False, server_default='08:00:00'),
    )
    op.execute('''
        INSERT INTO user_preferences (user_id, week_start_day, merge_weekends)
        SELECT id, week_start_day, merge_weekends FROM users
    ''')
    op.drop_column('users', 'week_start_day')
    op.drop_column('users', 'merge_weekends')
    # Cloud also inserts users directly; create their default preferences in the same transaction
    op.execute('''
        CREATE FUNCTION create_user_preferences() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO user_preferences (user_id) VALUES (NEW.id);
            RETURN NEW;
        END;
        $$
    ''')
    op.execute('''
        CREATE TRIGGER user_preferences_created AFTER INSERT ON users
        FOR EACH ROW EXECUTE FUNCTION create_user_preferences()
    ''')


def downgrade() -> None:
    op.execute('DROP TRIGGER user_preferences_created ON users')
    op.execute('DROP FUNCTION create_user_preferences()')
    op.add_column('users', sa.Column('week_start_day', sa.String(32), nullable=False, server_default='monday'))
    op.add_column('users', sa.Column('merge_weekends', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute('''
        UPDATE users SET week_start_day = preferences.week_start_day,
            merge_weekends = preferences.merge_weekends
        FROM user_preferences AS preferences WHERE users.id = preferences.user_id
    ''')
    op.alter_column('users', 'week_start_day', server_default=None)
    op.drop_table('user_preferences')
