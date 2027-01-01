"""SQL contract for 0026. Stream scope includes the workspace-local account and trader."""
import sqlalchemy as sa

metadata = sa.MetaData()
SCOPE = ("account", "owner", "epoch")


def identity():
    return [sa.Column(k, sa.String(n), primary_key=True) for k,n in zip(SCOPE, (32,96,32))]


def parent():
    return sa.ForeignKeyConstraint(SCOPE, ["edge_lifecycle_heads."+k for k in SCOPE])


heads = sa.Table("edge_lifecycle_heads", metadata, *identity(),
    sa.Column("version", sa.BigInteger, nullable=False),
    sa.Column("tail", sa.BigInteger, nullable=False),
    sa.Column("source_hash", sa.String(64), nullable=False),
    sa.Column("broker_hash", sa.String(64), nullable=False),
    sa.Column("cleared", sa.BigInteger, nullable=False),
    sa.Column("applied", sa.BigInteger, nullable=False),
    sa.Column("ack", sa.BigInteger, nullable=False),
    sa.Column("prefix", sa.String(64), nullable=False),
    sa.Column("state", sa.JSON, nullable=False),
    sa.Column("proof", sa.String(64), nullable=False),
    sa.Column("wake", sa.BigInteger),
    sa.Column("fault", sa.String(24), nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False),
    sa.Column("error", sa.String(96), nullable=False),
    sa.Column("updated", sa.String(40), nullable=False),
    sa.CheckConstraint("ack >= 0 AND applied >= ack AND applied <= ack + 1 AND tail >= applied"))
sa.Index("ix_lifecycle_wake", heads.c.account, heads.c.wake)

events = sa.Table("edge_lifecycle_events", metadata, *identity(),
    sa.Column("seq", sa.BigInteger, primary_key=True),
    sa.Column("envelope", sa.JSON, nullable=False),
    sa.Column("created", sa.String(40), nullable=False),
    sa.Column("digest", sa.String(64), nullable=False),
    parent())

controls = sa.Table("edge_lifecycle_controls", metadata, *identity(),
    sa.Column("request_id", sa.String(96), primary_key=True),
    sa.Column("command", sa.JSON, nullable=False),
    sa.Column("version", sa.BigInteger, nullable=False),
    sa.Column("created", sa.String(40), nullable=False),
    sa.Column("cursor", sa.BigInteger, nullable=False),
    parent())
