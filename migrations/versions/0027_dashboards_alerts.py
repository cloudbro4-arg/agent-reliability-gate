"""편집할 수 있는 관측 대시보드와 알림 규칙(#565). PromQL 원문을 담는 열은 없다(지표 id·묶음·필터만).

Revision ID: 0027
Revises: 0026
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def _json():
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def _stamped():
    return [sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)]


def upgrade() -> None:
    op.create_table(
        "dashboards", *_stamped(),
        sa.Column("name", sa.String(80), nullable=False, unique=True),
        sa.Column("panels", _json(), nullable=False),
        sa.Column("created_by", sa.String(200), nullable=False),
        sa.Column("updated_by", sa.String(200), nullable=False),
    )
    op.create_table(
        "alert_rules", *_stamped(),
        sa.Column("name", sa.String(80), nullable=False, unique=True),
        sa.Column("metric", sa.String(40), nullable=False),
        sa.Column("group_by", sa.String(40), nullable=True),
        sa.Column("filters", _json(), nullable=False),
        sa.Column("window", sa.String(8), nullable=True),
        sa.Column("op", sa.String(2), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("for_minutes", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("no_data", sa.String(10), nullable=False, server_default=sa.text("'ok'")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("state", sa.String(10), nullable=False, server_default=sa.text("'ok'")),
        sa.Column("pending_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_value", sa.Float(), nullable=True),
        sa.Column("last_labels", _json(), nullable=False),
        sa.Column("last_error", sa.String(200), nullable=True),
        sa.Column("last_evaluated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_fired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(200), nullable=False),
    )
    op.create_table(
        "alert_events", *_stamped(),
        sa.Column("rule_id", sa.Uuid(), sa.ForeignKey("alert_rules.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("labels", _json(), nullable=False),
    )
    op.create_index("ix_alert_events_rule_time", "alert_events", ["rule_id", "created_at"])


def downgrade() -> None:
    op.drop_table("alert_events")
    op.drop_table("alert_rules")
    op.drop_table("dashboards")
