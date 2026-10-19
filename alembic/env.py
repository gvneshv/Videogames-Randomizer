from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

# this is the Alembic Config object, which provides access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Import our models so Base.metadata knows about all tables,
# and pull the DB URL from the app's own settings so migrations always target the same database the running app uses (no separate URL to keep in sync).
from app.db.session import Base, connect_args_for  # noqa: E402
from app.db import models  # noqa: E402, F401  (import registers models on Base.metadata)
from app.config import settings  # noqa: E402

target_metadata = Base.metadata
# Migrations may use their own URL (the direct PostgreSQL port instead of PgBouncer's, see Settings.migration_database_url); empty counts as unset.
migration_url = settings.migration_database_url or settings.database_url
# Alembic reads this value through ConfigParser, where "%" starts an interpolation:
# a URL-encoded character in a password (a password containing "@" is written "%40") would crash with "invalid interpolation syntax".
# Doubling the "%" is ConfigParser's escape for a literal one.
config.set_main_option("sqlalchemy.url", migration_url.replace("%", "%%"))

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        # Same driver arguments as the app, so migrations behave identically behind PgBouncer (no prepared statements).
        connect_args=connect_args_for(migration_url),
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()