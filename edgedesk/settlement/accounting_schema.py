"""0027: transaction boundaries, immutable paper closes and a durable integrity monitor."""
import sqlalchemy as sa

from edgedesk.settlement.lifecycle_schema import identity, parent, SCOPE, heads

metadata = heads.metadata

cuts = sa.Table("edge_financial_cuts", metadata, *identity(),
    sa.Column("seq", sa.BigInteger, primary_key=True),
    sa.Column("recorded", sa.String(40), nullable=False),
    sa.Column("legacy", sa.Boolean, nullable=False),
    sa.Column("digest", sa.String(64), nullable=False),
    sa.UniqueConstraint(*SCOPE, "recorded"), parent())

closes = sa.Table("edge_financial_closes", metadata, *identity(),
    sa.Column("day", sa.String(10), primary_key=True),
    sa.Column("seq", sa.BigInteger, nullable=False),
    sa.Column("created", sa.String(40), nullable=False),
    sa.Column("request_id", sa.String(96), nullable=False),
    sa.Column("report", sa.JSON, nullable=False),
    sa.Column("proof", sa.String(64), nullable=False),
    sa.UniqueConstraint(*SCOPE, "request_id"),
    sa.ForeignKeyConstraint((*SCOPE, "seq"), ["edge_financial_cuts."+k for k in (*SCOPE, "seq")]))

# An independent inventory detects even a missing last report before the daily sweep can recreate it.
registry = sa.Table("edge_financial_registry", metadata, *identity(),
    sa.Column("proof", sa.String(64), nullable=False), parent())

watch = sa.Table("edge_financial_watch", metadata, *identity(),
    sa.Column("version", sa.BigInteger, nullable=False),
    sa.Column("revision", sa.BigInteger, nullable=False),
    sa.Column("due", sa.BigInteger, nullable=False),
    sa.Column("checked", sa.String(40), nullable=False),
    sa.Column("status", sa.String(12), nullable=False),
    sa.Column("checks", sa.JSON, nullable=False), parent())
sa.Index("ix_financial_due", watch.c.account, watch.c.due)

history = sa.Table("edge_financial_history", metadata, *identity(),
    sa.Column("revision", sa.BigInteger, primary_key=True),
    sa.Column("checked", sa.String(40), nullable=False),
    sa.Column("status", sa.String(12), nullable=False),
    sa.Column("seq", sa.BigInteger, nullable=False),
    sa.Column("failed", sa.JSON, nullable=False), parent())
