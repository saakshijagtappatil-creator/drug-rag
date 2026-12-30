from functools import lru_cache

from sqlalchemy import Engine, create_engine

from app.config import get_settings


@lru_cache
def get_engine() -> Engine:
    # Database errors must not repeat the values, which can hold a person's question.
    return create_engine(get_settings().database_url(), pool_pre_ping=True, hide_parameters=True)
