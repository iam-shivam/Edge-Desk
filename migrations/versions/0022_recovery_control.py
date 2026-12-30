"""Account-level recovery holds and operator decisions."""
from secrets import token_hex

from alembic import op
import sqlalchemy as sa

revision = "0022_recovery_control"
down_revision = "0021_trace_parent"
branch_labels = None
depends_on = None


def upgrade():
    control = op.create_table("edge_recovery_control",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_paper_accounts.account"), primary_key=True),
        sa.Column("secret", sa.String(64), nullable=False),
        sa.Column("phase", sa.String(16), nullable=False),
        sa.Column("version", sa.BigInteger, nullable=False),
        sa.Column("target", sa.JSON),
        sa.Column("maker", sa.String(64)),
        sa.CheckConstraint("phase IN ('OPEN','HELD','BLOCKED','REVIEW')", name="valid_recovery_phase"))
    db = op.get_bind()
    for source in db.scalars(sa.text("SELECT account FROM edge_paper_accounts")).all():
        db.execute(control.insert().values(account=source, secret=token_hex(32), phase="OPEN", version=0))
    op.create_table("edge_recovery_decisions",
        sa.Column("account", sa.String(32), sa.ForeignKey("edge_recovery_control.account"), primary_key=True),
        sa.Column("version", sa.BigInteger, primary_key=True),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("phase", sa.String(16), nullable=False),
        sa.Column("at", sa.String(40), nullable=False),
        sa.Column("note", sa.String(200), nullable=False),
        sa.Column("checks", sa.JSON, nullable=False),
        sa.Column("request_key", sa.String(96), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.UniqueConstraint("account", "request_key", name="unique_recovery_decision"))


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM edge_recovery_control WHERE phase <> 'OPEN'")).first():
        raise RuntimeError("Resolve outstanding recovery holds before downgrading.")
    op.drop_table("edge_recovery_decisions")
    op.drop_table("edge_recovery_control")
