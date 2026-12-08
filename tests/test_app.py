"""Teste de fumaça da interface: primeiro acesso, login e todas as telas abrem sem erro."""

from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app.py")
RAIZ = str(Path(__file__).resolve().parents[1])
PAGINAS = [
    "paginas.pagina_inicio", "paginas.pagina_lancamentos", "paginas.pagina_plano", "paginas.pagina_razao",
    "paginas.pagina_balancete", "paginas.pagina_dre", "paginas.pagina_balanco", "paginas.pagina_fechamento",
    "paginas.pagina_usuarios", "acesso.pagina_minha_conta",
    "fiscal_ui.pagina_parceiros", "fiscal_ui.pagina_nf_entrada", "fiscal_ui.pagina_faturamento",
    "fiscal_ui.pagina_contas_pagar", "fiscal_ui.pagina_contas_receber", "fiscal_ui.pagina_tributos",
]


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'teste.db'}")
    monkeypatch.delenv("SETUP_TOKEN", raising=False)
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=30)
    yield at
    st.cache_resource.clear()


def _primeiro_acesso(at):
    at.run()
    assert any("Primeiro acesso" in h.value for h in at.subheader)
    nome, login, senha, senha2 = at.text_input
    nome.input("Roberto Fogaça")
    login.input("roberto")
    senha.input("senha-forte-123")
    senha2.input("senha-forte-123")
    at.button[0].click()
    at.run()
    assert not at.exception


def _movimentar(uid):
    """Grava alguns lançamentos no mês corrente para as telas terem o que mostrar."""
    from datetime import date

    from erp import contas, fiscal, parceiros
    from erp.db import criar_engine, fabrica_sessao, sessao
    from erp.lancamentos import ItemPartida, criar_lancamento

    hoje = date.today()
    with sessao(fabrica_sessao(criar_engine())) as s:
        cod = {c.codigo: c.id for c in contas.listar(s)}
        for deb, cred, valor in [
            ("1.1.2.00.00", "6.1.1.00.00", 50_000),
            ("1.1.2.00.00", "7.1.7.00.00", 8_000),
            ("8.1.7.10.00", "1.1.2.00.00", 3_000),
        ]:
            criar_lancamento(
                s, hoje.replace(day=1), "teste",
                [ItemPartida(cod[deb], debito=valor), ItemPartida(cod[cred], credito=valor)], uid,
            )
        forn = parceiros.criar_parceiro(s, "11.222.333/0001-81", "Fornecedor Teste", True, False, uid)
        cli = parceiros.criar_parceiro(s, "11.444.777/0001-61", "Cliente Teste", False, True, uid)
        ret = fiscal.Retencoes(irrf=True, csrf=True, iss=True)
        fiscal.registrar_entrada(
            s, forn.id, "100", "1", hoje, hoje, "Consultoria", cod["8.1.9.00.00"],
            fiscal.calcular("entrada", 10_000, ret), uid,
        )
        fiscal.emitir_fatura(s, cli.id, hoje, hoje, "Assessoria", fiscal.calcular("saida", 20_000, ret), uid)


def test_primeiro_acesso_e_telas(app):
    _primeiro_acesso(app)
    assert any("Olá, Roberto" in t.value for t in app.title)
    uid = app.session_state["usuario_id"]
    _movimentar(uid)
    for pagina in PAGINAS:
        # AppTest só troca de página quando elas são arquivos; aqui cada tela é uma função.
        codigo = (
            f"import sys; sys.path.insert(0, {RAIZ!r})\n"
            "from erp.ui import paginas, acesso, fiscal_ui\n"
            f"{pagina}()\n"
        )
        at = AppTest.from_string(codigo, default_timeout=30)
        at.session_state["usuario_id"] = uid
        at.run()
        assert not at.exception, f"erro em {pagina}: {at.exception}"
        assert not at.error, f"st.error em {pagina}: {[e.value for e in at.error]}"


def test_login_apos_sair(app):
    _primeiro_acesso(app)
    app.session_state["usuario_id"] = None
    del app.session_state["usuario_id"]
    app.run()
    login, senha = app.text_input
    login.input("roberto")
    senha.input("errada")
    app.button[0].click()
    app.run()
    assert any("inválidos" in e.value for e in app.error)
    app.text_input[1].input("senha-forte-123")
    app.button[0].click()
    app.run()
    assert any("Olá, Roberto" in t.value for t in app.title)
