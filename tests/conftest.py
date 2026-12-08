import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from erp import auth, contas  # noqa: E402
from erp.db import criar_engine, fabrica_sessao, inicializar  # noqa: E402
from erp.models import Base  # noqa: E402

# Por padrão os testes usam SQLite em memória. Para testar no Postgres (como no CI):
# TEST_DATABASE_URL=postgresql://usuario:senha@localhost:5432/banco pytest
URL_TESTE = os.getenv("TEST_DATABASE_URL", "sqlite://")


@pytest.fixture
def s():
    engine = criar_engine(URL_TESTE)
    Base.metadata.drop_all(engine)
    inicializar(engine)
    sessao = fabrica_sessao(engine)()
    yield sessao
    sessao.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def admin(s):
    u = auth.criar_usuario(s, "admin", "Administrador", "senha-forte-123", "admin")
    s.commit()
    return u


@pytest.fixture
def plano(s, admin):
    contas.carregar_plano_padrao(s, admin.id)
    s.commit()
    return {c.codigo: c for c in contas.listar(s, so_ativas=False)}
