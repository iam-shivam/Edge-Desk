"""Storage contract for migration 0025. Each workspace has its own database or schema."""
import sqlalchemy as sa

metadata = sa.MetaData()


def identity():
    return [sa.Column("account", sa.String(32), primary_key=True),
            sa.Column("owner", sa.String(96), primary_key=True)]


books = sa.Table("edge_margin_books", metadata, *identity(),
    sa.Column("revision", sa.BigInteger, nullable=False),
    sa.Column("opened", sa.BigInteger, nullable=False),
    sa.Column("wake", sa.BigInteger, nullable=True),
    sa.Column("digest", sa.String(64), nullable=False))

sa.Index("ix_margin_due", books.c.account, books.c.wake)

journal = sa.Table("edge_margin_events", metadata, *identity(),
    sa.Column("revision", sa.BigInteger, primary_key=True),
    sa.Column("request_id", sa.String(100), nullable=False),
    sa.Column("created", sa.BigInteger, nullable=False),
    sa.Column("command", sa.JSON, nullable=False),
    sa.Column("receipt", sa.JSON, nullable=False),
    sa.UniqueConstraint("account", "owner", "request_id"),
    sa.ForeignKeyConstraint(["account", "owner"], ["edge_margin_books.account", "edge_margin_books.owner"]))
