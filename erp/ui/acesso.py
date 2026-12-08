"""Telas de login, primeiro acesso e troca de senha."""

from __future__ import annotations

import hmac

import streamlit as st

from erp import auth, contas, sessoes
from erp.ui.comum import LOGO_SVG, db, eh_sqlite, entrar, exigir, token_setup
from erp.ui.comum import sair as sair_da_sessao


def tela_login() -> None:
    _, meio, _ = st.columns([1, 1.3, 1])
    with meio:
        st.markdown(f'<div class="rf-marca">{LOGO_SVG}<span>ERP Contábil</span></div>', unsafe_allow_html=True)
        with st.form("login"):
            login = st.text_input("Login")
            senha = st.text_input("Senha", type="password")
            ok = st.form_submit_button("Entrar", type="primary", use_container_width=True)
        if ok:
            try:
                with db() as s:
                    u = auth.autenticar(s, login, senha)
                    uid = u.id
                entrar(uid)
                st.rerun()
            except auth.ErroAutenticacao as e:
                st.error(str(e))


def tela_primeiro_acesso() -> None:
    """Cria o primeiro administrador. Online, exige o SETUP_TOKEN definido nos secrets."""
    _, meio, _ = st.columns([1, 1.5, 1])
    with meio:
        st.markdown(f'<div class="rf-marca">{LOGO_SVG}<span>ERP Contábil</span></div>', unsafe_allow_html=True)
        st.subheader("Primeiro acesso")
        token = token_setup()
        if not eh_sqlite() and not token:
            st.error(
                "Defina SETUP_TOKEN nos secrets do app para criar o primeiro administrador. "
                "Sem isso, qualquer pessoa com o link poderia criar o admin."
            )
            st.stop()
        st.caption("Crie o usuário administrador. Esta tela some depois do primeiro cadastro.")
        with st.form("setup"):
            informado = st.text_input("Token de configuração (SETUP_TOKEN)", type="password") if token else ""
            nome = st.text_input("Nome")
            login = st.text_input("Login")
            senha = st.text_input("Senha (mín. 8 caracteres)", type="password")
            senha2 = st.text_input("Repita a senha", type="password")
            plano = st.checkbox("Carregar o plano de contas padrão (inspirado no COSIF)", value=True)
            ok = st.form_submit_button("Criar administrador", type="primary")
        if ok:
            if token and not hmac.compare_digest(informado.encode(), token.encode()):
                st.error("Token incorreto.")
                st.stop()
            if senha != senha2:
                st.error("As senhas não conferem.")
                st.stop()
            try:
                with db() as s:
                    if auth.existe_usuario(s):  # outra pessoa criou entre um clique e outro
                        st.rerun()
                    u = auth.criar_usuario(s, login, nome, senha, "admin")
                    if plano:
                        contas.carregar_plano_padrao(s, u.id)
                    uid = u.id
                entrar(uid)
                st.rerun()
            except ValueError as e:
                st.error(str(e))


def pagina_minha_conta() -> None:
    u = exigir("ver")
    st.title("Minha conta")
    st.write(f"**{u.nome}** · login `{u.login}` · perfil **{u.perfil}**")
    with st.form("trocar_senha", clear_on_submit=True):
        atual = st.text_input("Senha atual", type="password")
        nova = st.text_input("Nova senha (mín. 8 caracteres)", type="password")
        nova2 = st.text_input("Repita a nova senha", type="password")
        ok = st.form_submit_button("Trocar senha", type="primary")
    if ok:
        if nova != nova2:
            st.error("As senhas não conferem.")
            return
        try:
            with db() as s:
                auth.trocar_senha(s, u, atual, nova)
                sessoes.revogar_do_usuario(s, u.id, exceto_token=st.session_state.get("token_sessao"))
            st.success("Senha alterada.")
        except (ValueError, auth.ErroAutenticacao) as e:
            st.error(str(e))


def sair() -> None:
    sair_da_sessao()
