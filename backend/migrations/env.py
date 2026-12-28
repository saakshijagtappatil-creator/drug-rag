"""Alembic setup. The database address comes from the app settings, never from alembic.ini."""

from alembic import context
from sqlalchemy import create_engine

from app.config import get_settings
from app.db import Base

url = context.config.attributes.get("url") or get_settings().database_url()

if context.is_offline_mode():
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()
