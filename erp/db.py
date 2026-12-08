"""Conexão com o banco de dados.

A URL vem, nesta ordem, de:
1. st.secrets["DATABASE_URL"] (Streamlit Cloud);
2. variável de ambiente DATABASE_URL;
3. SQLite local (erp.db), para desenvolvimento.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from erp.models import Base

_SQLITE_PADRAO = "sqlite:///erp.db"


def obter_database_url() -> str:
    try:
        import streamlit as st

        url = st.secrets.get("DATABASE_URL")
        if url:
            return _normalizar(url)
    except Exception:
        pass
    return _normalizar(os.getenv("DATABASE_URL", _SQLITE_PADRAO))


def _normalizar(url: str) -> str:
    # Supabase/Neon entregam "postgres://" ou "postgresql://". Fixamos o driver psycopg (v3),
    # o mesmo do requirements.txt, para não depender do padrão de cada versão do SQLAlchemy.
    for prefixo in ("postgres://", "postgresql://"):
        if url.startswith(prefixo):
            return "postgresql+psycopg://" + url[len(prefixo):]
    return url


def criar_engine(url: str | None = None) -> Engine:
    url = _normalizar(url or obter_database_url())
    kwargs: dict = {"future": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_pre_ping"] = True
    return create_engine(url, **kwargs)


def inicializar(engine: Engine) -> None:
    """Cria as tabelas que ainda não existem."""
    Base.metadata.create_all(engine)


def fabrica_sessao(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def sessao(fabrica: sessionmaker[Session]) -> Iterator[Session]:
    s = fabrica()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
