"""데이터셋의 라벨 집합과 평가 유형(#511)

Revision ID: 0023
Revises: 0022
"""
import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("datasets", sa.Column("labels", sa.JSON(), nullable=True))
    op.add_column("datasets", sa.Column("labels_digest", sa.String(64), nullable=True))
    op.add_column("datasets", sa.Column("eval_profile", sa.String(30), nullable=True))


def downgrade() -> None:
    op.drop_column("datasets", "eval_profile")
    op.drop_column("datasets", "labels_digest")
    op.drop_column("datasets", "labels")
