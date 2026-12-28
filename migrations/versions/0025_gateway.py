"""게이트웨이 모델·프로젝트 예산·키 (#515, #519). 키 원문 열은 없다.

Revision ID: 0025
Revises: 0024
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def _stamps():
    return [sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)]


def upgrade() -> None:
    op.create_table(
        "gateway_models", *_stamps(),
        sa.Column("provider_id", sa.Uuid(), sa.ForeignKey("llm_providers.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("model_name", sa.String(200), nullable=False, unique=True),
        sa.Column("gateway_model_id", sa.String(100), nullable=True),
        sa.Column("input_per_1m", sa.Float(), nullable=True),
        sa.Column("output_per_1m", sa.Float(), nullable=True),
        sa.Column("config_digest", sa.String(64), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("error", sa.String(300), nullable=True),
    )
    op.create_table(
        "gateway_projects", *_stamps(),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("team_id", sa.String(100), nullable=False),
        sa.Column("max_budget_usd", sa.Float(), nullable=True),
        sa.Column("budget_duration", sa.String(10), nullable=True),
        sa.Column("near_sent_for", sa.String(64), nullable=True),
        sa.Column("over_sent_for", sa.String(64), nullable=True),
    )
    op.create_table(
        "gateway_keys", *_stamps(),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("token_id", sa.String(128), nullable=False, unique=True),
        sa.Column("alias", sa.String(100), nullable=False),
        sa.Column("models", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False),
        sa.Column("max_budget_usd", sa.Float(), nullable=True),
        sa.Column("budget_duration", sa.String(10), nullable=True),
        sa.Column("created_by", sa.String(200), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.String(200), nullable=True),
        sa.Column("near_sent_for", sa.String(64), nullable=True),
        sa.Column("over_sent_for", sa.String(64), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("gateway_keys")
    op.drop_table("gateway_projects")
    op.drop_table("gateway_models")
