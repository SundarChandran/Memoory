"""notifications from rules

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-16 13:01:33.121406

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0006'
down_revision: Union[str, None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Notifications now come from YAML rules: rule name + dedupe key, optional cover."""
    # Nothing created notifications before this PR; clear any test rows so the
    # new NOT NULL columns can be added.
    op.execute("DELETE FROM notifications")
    op.add_column('notifications', sa.Column('cover_id', sa.Uuid(), nullable=True))
    op.add_column('notifications', sa.Column('rule', sa.String(length=64), nullable=False))
    op.add_column('notifications', sa.Column('dedupe_key', sa.String(length=255), nullable=False))
    op.drop_constraint('uq_notifications_product_event_due', 'notifications', type_='unique')
    op.create_index(op.f('ix_notifications_cover_id'), 'notifications', ['cover_id'], unique=False)
    op.create_unique_constraint('uq_notifications_user_key', 'notifications', ['user_id', 'dedupe_key'])
    op.create_foreign_key('fk_notifications_cover_id', 'notifications', 'covers', ['cover_id'], ['id'], ondelete='CASCADE')
    op.drop_column('notifications', 'event_type')


def downgrade() -> None:
    """Back to fixed event types (rule-based notifications are removed)."""
    op.execute("DELETE FROM notifications")
    op.add_column('notifications', sa.Column('event_type', sa.VARCHAR(length=32), autoincrement=False, nullable=False))
    op.drop_constraint('fk_notifications_cover_id', 'notifications', type_='foreignkey')
    op.drop_constraint('uq_notifications_user_key', 'notifications', type_='unique')
    op.drop_index(op.f('ix_notifications_cover_id'), table_name='notifications')
    op.create_unique_constraint('uq_notifications_product_event_due', 'notifications', ['product_id', 'event_type', 'due_date'], postgresql_nulls_not_distinct=False)
    op.drop_column('notifications', 'dedupe_key')
    op.drop_column('notifications', 'rule')
    op.drop_column('notifications', 'cover_id')
