import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, scoped_session

MIGRATIONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")

def create_db_engine(database_url: str):
    return create_engine(database_url)

def create_session_factory(engine):
    return scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))

def upgrade_database(database_url: str) -> None:
    """
        Apply the schema migrations (alembic, ``upgrade head``) to a database.

        :param database_url: The SQLAlchemy URL of the database.
    """
    from alembic import command
    from alembic.config import Config

    # No ini file: the migration environment then leaves the application's logging alone.
    config = Config()
    config.set_main_option("script_location", MIGRATIONS_DIR)
    # ConfigParser interpolation treats '%' specially.
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(config, "head")
    return
