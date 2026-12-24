"""Use the same transaction and credentials as the paper service."""
from alembic import context

config = context.config


def migrate(connection):
    context.configure(connection=connection, version_table="edge_paper_version")
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError("Paper schema migration needs a database connection")
if "connection" in config.attributes:
    migrate(config.attributes["connection"])
else:
    from paper_store import database_engine
    engine = database_engine()
    with engine.begin() as conn:
        migrate(conn)
    engine.dispose()
