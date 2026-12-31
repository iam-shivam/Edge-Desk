"""Frozen table definitions shared by migration 0023 and dedicated FIX simulators."""
import sqlalchemy as sa

metadata = sa.MetaData()
sessions = sa.Table("edge_fix_sessions", metadata,
    sa.Column("account", sa.String(32), primary_key=True),
    sa.Column("owner", sa.String(96), primary_key=True),
    sa.Column("revision", sa.BigInteger, nullable=False),
    sa.Column("body", sa.JSON, nullable=False),
    sa.Column("digest", sa.String(64), nullable=False))

frames = sa.Table("edge_fix_frames", metadata,
    sa.Column("account", sa.String(32), primary_key=True),
    sa.Column("owner", sa.String(96), primary_key=True),
    sa.Column("epoch", sa.String(32), primary_key=True),
    sa.Column("ordinal", sa.Integer, primary_key=True),
    sa.Column("direction", sa.String(4), nullable=False),
    sa.Column("frame", sa.Text, nullable=False),
    sa.ForeignKeyConstraint(["account", "owner"], ["edge_fix_sessions.account", "edge_fix_sessions.owner"]))
