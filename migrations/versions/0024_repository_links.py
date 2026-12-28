"""실행·비교의 저장소·PR·커밋 기록과 GitHub 저장소 연결(#516)

Revision ID: 0024
Revises: 0023
"""
import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("evaluation_runs", sa.Column("repo_full_name", sa.String(300), nullable=True))
    op.add_column("evaluation_runs", sa.Column("pr_number", sa.Integer(), nullable=True))
    op.add_column("evaluation_runs", sa.Column("commit_sha", sa.String(64), nullable=True))
    op.add_column("comparisons", sa.Column("repo_full_name", sa.String(300), nullable=True))
    op.add_column("comparisons", sa.Column("pr_number", sa.Integer(), nullable=True))
    op.add_column("comparisons", sa.Column("base_sha", sa.String(64), nullable=True))
    op.add_column("comparisons", sa.Column("head_sha", sa.String(64), nullable=True))
    op.create_index("ix_comparisons_repo", "comparisons", ["project_id", "repo_full_name", "created_at"])
    op.create_table(
        "github_repositories",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("installation_id", sa.BigInteger(), nullable=False),
        sa.Column("repo_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("full_name", sa.String(300), nullable=False, index=True),
        sa.Column("private", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("setup_pr_number", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("github_repositories")
    op.drop_index("ix_comparisons_repo", "comparisons")
    for column in ("head_sha", "base_sha", "pr_number", "repo_full_name"):
        op.drop_column("comparisons", column)
    for column in ("commit_sha", "pr_number", "repo_full_name"):
        op.drop_column("evaluation_runs", column)
