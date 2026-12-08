"""ERP Contábil — ponto de entrada do Streamlit.

Rodar localmente:  streamlit run app.py
"""

import streamlit as st

from erp import auth
from erp.ui import acesso, fiscal_ui, paginas
from erp.ui.comum import aplicar_estilo, db, marca, sincronizar_cookie, usuario_atual

st.set_page_config(page_title="ERP Contábil", page_icon="📒", layout="wide")
aplicar_estilo()

with db() as s:
    tem_usuario = auth.existe_usuario(s)

if not tem_usuario:
    acesso.tela_primeiro_acesso()
    st.stop()

u = usuario_atual()
sincronizar_cookie()  # grava o cookie depois do login ou apaga depois do logout
if u is None:
    acesso.tela_login()
    st.stop()

marca()
st.sidebar.caption(f"{u.nome} · {u.perfil}")

secoes = {
    "Contabilidade": [
        st.Page(paginas.pagina_inicio, title="Início", icon=":material/home:", url_path="inicio", default=True),
        st.Page(paginas.pagina_lancamentos, title="Lançamentos", icon=":material/edit_note:", url_path="lancamentos"),
        st.Page(paginas.pagina_plano, title="Plano de contas", icon=":material/account_tree:", url_path="plano"),
    ],
    "Fiscal e financeiro": [
        st.Page(fiscal_ui.pagina_parceiros, title="Fornecedores e clientes", icon=":material/contacts:", url_path="parceiros"),
        st.Page(fiscal_ui.pagina_nf_entrada, title="NF recebidas", icon=":material/move_to_inbox:", url_path="nf-entrada"),
        st.Page(fiscal_ui.pagina_faturamento, title="Faturamento", icon=":material/request_quote:", url_path="faturamento"),
        st.Page(fiscal_ui.pagina_contas_pagar, title="Contas a pagar", icon=":material/call_made:", url_path="contas-a-pagar"),
        st.Page(fiscal_ui.pagina_contas_receber, title="Contas a receber", icon=":material/call_received:", url_path="contas-a-receber"),
        st.Page(fiscal_ui.pagina_tributos, title="Tributos", icon=":material/account_balance_wallet:", url_path="tributos"),
    ],
    "Relatórios": [
        st.Page(paginas.pagina_razao, title="Razão", icon=":material/receipt_long:", url_path="razao"),
        st.Page(paginas.pagina_balancete, title="Balancete", icon=":material/balance:", url_path="balancete"),
        st.Page(paginas.pagina_dre, title="DRE", icon=":material/trending_up:", url_path="dre"),
        st.Page(paginas.pagina_balanco, title="Balanço", icon=":material/account_balance:", url_path="balanco"),
    ],
}
admin = []
if auth.pode(u, "fechar"):
    admin.append(st.Page(paginas.pagina_fechamento, title="Fechamento", icon=":material/lock:", url_path="fechamento"))
if auth.pode(u, "usuarios"):
    admin.append(st.Page(paginas.pagina_usuarios, title="Usuários", icon=":material/group:", url_path="usuarios"))
admin.append(st.Page(acesso.pagina_minha_conta, title="Minha conta", icon=":material/person:", url_path="conta"))
secoes["Conta"] = admin

st.navigation(secoes, expanded=True).run()

if st.sidebar.button("Sair", use_container_width=True):
    acesso.sair()
