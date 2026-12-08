"""Peças compartilhadas da interface: conexão, sessão do usuário, formatação e estilo."""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal

import streamlit as st

from erp import auth, sessoes
from erp.db import criar_engine, fabrica_sessao, inicializar, obter_database_url, sessao
from erp.models import Usuario

LARANJA = "#F56600"
PRETO = "#111111"
FUNDO = "#FAFAF8"

LOGO_SVG = f"""
<svg width="36" height="36" viewBox="0 0 37 37" xmlns="http://www.w3.org/2000/svg">
  <g fill="#BDBDBD">
    <rect x="0" y="4" width="9" height="9"/><rect x="12" y="4" width="9" height="9"/>
    <rect x="0" y="16" width="9" height="9"/><rect x="12" y="16" width="9" height="9"/>
    <rect x="24" y="16" width="9" height="9"/><rect x="0" y="28" width="9" height="9"/>
    <rect x="12" y="28" width="9" height="9"/><rect x="24" y="28" width="9" height="9"/>
  </g>
  <rect x="27" y="0" width="9" height="9" fill="{LARANJA}"/>
</svg>
"""

CSS = f"""
<style>
html, body, [class*="css"], .stMarkdown, .stDataFrame, button, input, textarea {{
    font-family: Arial, Helvetica, sans-serif !important;
}}
h1, h2, h3 {{ color: {PRETO}; font-weight: 700; }}
.rf-marca {{ display:flex; align-items:center; gap:10px; margin-bottom:4px; }}
.rf-marca span {{ font-weight:700; font-size:1.05rem; color:{PRETO}; }}
.rf-total {{ border-top: 2px solid {PRETO}; font-weight:700; }}
</style>
"""


@st.cache_resource
def _fabrica():
    engine = criar_engine()
    inicializar(engine)
    return fabrica_sessao(engine)


def db():
    """Context manager de sessão com commit/rollback automáticos."""
    return sessao(_fabrica())


def eh_sqlite() -> bool:
    return obter_database_url().startswith("sqlite")


def token_setup() -> str | None:
    try:
        t = st.secrets.get("SETUP_TOKEN")
        if t:
            return str(t)
    except Exception:
        pass
    return os.getenv("SETUP_TOKEN")


def aplicar_estilo() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def marca(local=st.sidebar) -> None:
    local.markdown(
        f'<div class="rf-marca">{LOGO_SVG}<span>ERP Contábil</span></div>',
        unsafe_allow_html=True,
    )


def _cookie_sessao() -> str | None:
    try:
        valor = st.context.cookies.get(sessoes.NOME_COOKIE)
    except Exception:  # fora de um navegador (ex.: testes)
        return None
    return valor if isinstance(valor, str) and valor else None


def entrar(usuario_id: int) -> None:
    """Marca o usuário como logado e agenda a gravação do cookie de sessão."""
    with db() as s:
        token = sessoes.criar(s, usuario_id)
    st.session_state["usuario_id"] = usuario_id
    st.session_state["token_sessao"] = token
    st.session_state["cookie_pendente"] = "gravar"


def sair() -> None:
    with db() as s:
        sessoes.revogar(s, st.session_state.get("token_sessao") or _cookie_sessao())
    st.session_state.clear()
    st.session_state["cookie_pendente"] = "apagar"
    st.rerun()


def sincronizar_cookie() -> None:
    """Grava ou apaga o cookie no navegador (via um componente invisível)."""
    acao = st.session_state.pop("cookie_pendente", None)
    if acao is None:
        return
    import streamlit.components.v1 as components

    if acao == "gravar":
        valor = st.session_state.get("token_sessao", "")
        atributos = f"path=/; max-age={int(sessoes.DURACAO.total_seconds())}; SameSite=Strict"
    else:
        valor, atributos = "", "path=/; max-age=0; SameSite=Strict"
    components.html(
        f"""<script>
        const seguro = window.parent.location.protocol === "https:" ? "; Secure" : "";
        window.parent.document.cookie = "{sessoes.NOME_COOKIE}={valor}; {atributos}" + seguro;
        </script>""",
        height=0,
    )


def usuario_atual() -> Usuario | None:
    """Recarrega o usuário a cada execução: se for desativado, perde o acesso na hora.

    Sem usuário na sessão do Streamlit (ex.: depois de um F5), tenta o cookie de sessão.
    """
    uid = st.session_state.get("usuario_id")
    if uid is None:
        token = _cookie_sessao()
        if not token or st.session_state.get("cookie_pendente") == "apagar":
            return None
        with db() as s:
            u = sessoes.validar(s, token)
            if u is None:
                return None
            st.session_state["usuario_id"] = u.id
            st.session_state["token_sessao"] = token
            s.expunge(u)
            return u
    with db() as s:
        u = s.get(Usuario, uid)
        if u is None or not u.ativo:
            st.session_state.pop("usuario_id", None)
            return None
        s.expunge(u)
        return u


def exigir(permissao: str) -> Usuario:
    u = usuario_atual()
    if u is None or not auth.pode(u, permissao):
        st.error("Você não tem permissão para acessar esta tela.")
        st.stop()
    return u


def brl(v) -> str:
    """1234.5 -> '1.234,50'."""
    if v is None:
        return ""
    v = Decimal(str(v))
    txt = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"-{txt}" if v < 0 else txt


def saldo_dc(v) -> str:
    """Saldo com indicação D (devedor) ou C (credor)."""
    v = Decimal(str(v or 0))
    if v == 0:
        return "0,00"
    return f"{brl(abs(v))} {'D' if v > 0 else 'C'}"


def periodo(prefixo: str, padrao_inicio: date | None = None) -> tuple[date, date]:
    hoje = date.today()
    c1, c2 = st.columns(2)
    ini = c1.date_input("De", padrao_inicio or hoje.replace(day=1), key=f"{prefixo}_ini", format="DD/MM/YYYY")
    fim = c2.date_input("Até", hoje, key=f"{prefixo}_fim", format="DD/MM/YYYY")
    if ini > fim:
        st.warning("A data inicial é posterior à final.")
        st.stop()
    return ini, fim
