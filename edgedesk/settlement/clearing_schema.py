"""Storage for the paper FIX clearing journal, migration 0024."""
import sqlalchemy as sa

metadata = sa.MetaData()
scope = ("account", "owner", "epoch")


def identity():
    return [sa.Column(k, sa.String(size), primary_key=True) for k, size in zip(scope, (32, 96, 32))]


books = sa.Table("edge_clearing_books", metadata, *identity(),
    sa.Column("revision", sa.BigInteger, nullable=False),
    sa.Column("cursor", sa.Integer, nullable=False),
    sa.Column("digest", sa.String(64), nullable=False),
    sa.Column("updated", sa.String(40), nullable=False))

journal = sa.Table("edge_clearing_journal", metadata, *identity(),
    sa.Column("revision", sa.BigInteger, primary_key=True),
    sa.Column("request_id", sa.String(100), nullable=False),
    sa.Column("event", sa.JSON, nullable=False),
    sa.Column("receipt", sa.JSON, nullable=False),
    sa.Column("created", sa.String(40), nullable=False),
    sa.UniqueConstraint(*scope, "request_id"),
    sa.ForeignKeyConstraint(scope, ["edge_clearing_books." + k for k in scope]))
