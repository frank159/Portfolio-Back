from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Connection

from .config import get_settings

engine = create_engine(
    get_settings().database_url,
    pool_pre_ping=True,
    pool_recycle=1800,
)


def get_conn() -> Iterator[Connection]:
    """Uma conexão/transação por requisição: commit se tudo der certo, rollback se der erro."""
    with engine.begin() as conn:
        yield conn
