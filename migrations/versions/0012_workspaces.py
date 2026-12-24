"""Organization directory for a team installation. Account books live separately."""
from alembic import op
import sqlalchemy as sa

revision = "0012_workspaces"
down_revision = "0011_quotas"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("edge_organizations",
        sa.Column("source", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), primary_key=True),
        sa.Column("org", sa.String(24), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False))
    op.create_table("edge_workspace_books",
        sa.Column("source", sa.String(32), primary_key=True),
        sa.Column("org", sa.String(24), primary_key=True),
        sa.Column("account", sa.String(24), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("slot", sa.String(32), unique=True),
        sa.ForeignKeyConstraint(["source", "org"], ["edge_organizations.source", "edge_organizations.org"]))
    op.create_table("edge_workspace_history",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("org", sa.String(24), nullable=False),
        sa.Column("account", sa.String(24)),
        sa.Column("at", sa.String(40), nullable=False),
        sa.Column("actor", sa.String(40), nullable=False),
        sa.Column("action", sa.String(40), nullable=False))
    op.create_index("ix_workspace_history", "edge_workspace_history", ["source", "id"])


def downgrade():
    raise RuntimeError("Use a verified backup to roll back the workspace directory.")
