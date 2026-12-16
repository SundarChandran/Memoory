"""covers table

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16 12:29:00.707394

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0004'
down_revision: Union[str, None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create `covers`, move each product's warranty/guarantee into it, drop the old columns."""
    op.create_table('covers',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('product_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.Enum('warranty', 'guarantee', 'extended_warranty', 'part', 'insurance', 'amc', name='cover_kind', native_enum=False, length=32), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=True),
    sa.Column('provider', sa.String(length=120), nullable=True),
    sa.Column('policy_number', sa.String(length=120), nullable=True),
    sa.Column('start_date', sa.Date(), nullable=True),
    sa.Column('years', sa.Numeric(precision=4, scale=1), nullable=True),
    sa.Column('end_date', sa.Date(), nullable=True),
    sa.Column('premium', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['product_id'], ['products.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_covers_end_date'), 'covers', ['end_date'], unique=False)
    op.create_index(op.f('ix_covers_product_id'), 'covers', ['product_id'], unique=False)
    op.create_index(op.f('ix_covers_user_id'), 'covers', ['user_id'], unique=False)

    # Data move: one cover row per existing warranty / guarantee. No data is lost.
    for kind in ("warranty", "guarantee"):
        op.execute(f"""
            INSERT INTO covers (id, user_id, product_id, kind, years, end_date, created_at)
            SELECT gen_random_uuid(), user_id, id, '{kind}', {kind}_years, {kind}_end_date, now()
            FROM products WHERE {kind}_years IS NOT NULL""")
    # The "missing" flag was renamed: warranty_years -> cover.
    op.execute("UPDATE products SET missing_fields = "
               "array_replace(missing_fields, 'warranty_years', 'cover')")

    op.drop_index('ix_products_guarantee_end_date', table_name='products')
    op.drop_index('ix_products_warranty_end_date', table_name='products')
    op.drop_column('products', 'warranty_end_date')
    op.drop_column('products', 'guarantee_years')
    op.drop_column('products', 'warranty_years')
    op.drop_column('products', 'guarantee_end_date')


def downgrade() -> None:
    """Copy main warranty/guarantee covers back into product columns, drop `covers`.

    Extra covers (parts, insurance, AMC) have no old column and are lost.
    """
    op.add_column('products', sa.Column('guarantee_end_date', sa.DATE(), autoincrement=False, nullable=True))
    op.add_column('products', sa.Column('warranty_years', sa.NUMERIC(precision=4, scale=1), autoincrement=False, nullable=True))
    op.add_column('products', sa.Column('guarantee_years', sa.NUMERIC(precision=4, scale=1), autoincrement=False, nullable=True))
    op.add_column('products', sa.Column('warranty_end_date', sa.DATE(), autoincrement=False, nullable=True))
    op.create_index('ix_products_warranty_end_date', 'products', ['warranty_end_date'], unique=False)
    op.create_index('ix_products_guarantee_end_date', 'products', ['guarantee_end_date'], unique=False)
    for kind in ("warranty", "guarantee"):
        op.execute(f"""
            UPDATE products p SET {kind}_years = c.years, {kind}_end_date = c.end_date
            FROM covers c
            WHERE c.product_id = p.id AND c.kind = '{kind}' AND c.name IS NULL""")
    op.execute("UPDATE products SET missing_fields = "
               "array_replace(missing_fields, 'cover', 'warranty_years')")
    op.drop_index(op.f('ix_covers_user_id'), table_name='covers')
    op.drop_index(op.f('ix_covers_product_id'), table_name='covers')
    op.drop_index(op.f('ix_covers_end_date'), table_name='covers')
    op.drop_table('covers')
