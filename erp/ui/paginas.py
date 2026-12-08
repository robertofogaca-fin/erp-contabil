"""Telas contábeis: início, lançamentos, plano de contas, relatórios e administração."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd
import streamlit as st
from sqlalchemy import func, select

from erp import auth, contas
from erp import importacao as I
from erp import lancamentos as L
from erp import relatorios as R
from erp.lancamentos import ItemPartida
from erp.models import Auditoria, Conta, Lancamento, Usuario
from erp.ui.comum import brl, db, exigir, periodo, saldo_dc


def _rotulo(c: Conta) -> str:
    return f"{c.codigo} · {c.nome}"


def _csv(df: pd.DataFrame) -> bytes:
    # ; e vírgula decimal: abre direto no Excel em português.
    return df.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")


# --------------------------------------------------------------------------- início
def pagina_inicio() -> None:
    u = exigir("ver")
    st.title(f"Olá, {u.nome.split()[0]}")
    hoje = date.today()
    ini_mes = hoje.replace(day=1)
    with db() as s:
        bal = R.balanco(s, hoje)
        dre = R.dre(s, ini_mes, hoje).set_index("descricao")["valor"]
        disp = R.balancete(s, date(1900, 1, 1), hoje).set_index("codigo")
        n_mes = s.scalar(select(func.count(Lancamento.id)).where(Lancamento.data >= ini_mes)) or 0
        fechado = L.data_fechada_ate(s)
        tem_conta = s.scalar(select(func.count(Conta.id))) or 0

    if not tem_conta:
        st.info("O plano de contas está vazio. Um administrador pode carregá-lo em **Plano de contas**.")
        return

    disponivel = disp.loc["1.1.0.00.00", "saldo_atual"] if "1.1.0.00.00" in disp.index else Decimal("0")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Disponibilidades", f"R$ {brl(disponivel)}")
    c2.metric("Lucro/prejuízo do mês", f"R$ {brl(dre['Lucro/prejuízo líquido'])}")
    c3.metric("Total do ativo", f"R$ {brl(bal['total_ativo'])}")
    c4.metric("Lançamentos no mês", n_mes)

    st.caption(
        f"Período fechado até {fechado:%d/%m/%Y}." if fechado else "Nenhum período fechado ainda."
    )
    if bal["diferenca"] != 0:
        st.error(f"Balanço não fecha: diferença de R$ {brl(bal['diferenca'])}. Verifique os lançamentos.")


# --------------------------------------------------------------------------- lançamentos
def pagina_lancamentos() -> None:
    u = exigir("ver")
    st.title("Lançamentos")
    abas = ["Consultar"] + (["Novo lançamento", "Importar CSV"] if auth.pode(u, "lancar") else [])
    tabs = st.tabs(abas)

    with tabs[0]:
        _consultar_lancamentos(u)
    if len(tabs) > 1:
        with tabs[1]:
            _novo_lancamento(u)
        with tabs[2]:
            _importar_lancamentos(u)


LIMITE_CONSULTA = 1000


def _importar_lancamentos(u: Usuario) -> None:
    st.caption(
        "Cada linha é uma partida; as linhas com o mesmo **lote** formam um lançamento. "
        "Use colunas de débito e crédito, ou uma coluna de valor com outra de natureza (D/C). "
        "Tudo é validado antes de gravar."
    )
    st.download_button("Baixar modelo CSV", I.MODELO_CSV.encode("utf-8-sig"), "modelo_lancamentos.csv", "text/csv")
    versao = st.session_state.setdefault("imp_v", 0)
    arq = st.file_uploader("Arquivo CSV de lançamentos", type=["csv", "txt"], key=f"imp_lanc_arq_{versao}")
    if msg := st.session_state.pop("msg_importacao", None):
        st.success(msg)
    if arq is None:
        return
    try:
        df = I.ler_csv(arq.getvalue())
    except (ValueError, UnicodeDecodeError) as e:
        st.error(f"Não consegui ler o arquivo: {e}")
        return
    st.write(f"**{len(df):,} linhas** lidas. Prévia:".replace(",", "."))
    st.dataframe(df.head(5), hide_index=True, use_container_width=True)

    st.markdown("**Colunas do arquivo**")
    sugerido = I.sugerir_mapeamento(list(df.columns))
    opcoes = ["(não usar)"] + list(df.columns)
    mapa = {}
    cols = st.columns(4)
    for i, (campo, desc) in enumerate(I.CAMPOS.items()):
        atual = sugerido.get(campo)
        escolha = cols[i % 4].selectbox(
            campo, opcoes, index=opcoes.index(atual) if atual in opcoes else 0, help=desc, key=f"imp_map_{campo}"
        )
        mapa[campo] = None if escolha == "(não usar)" else escolha

    if not st.button("Validar arquivo", key="imp_validar"):
        v = st.session_state.get("imp_validacao")
        if v is None or st.session_state.get("imp_validacao_arq") != (arq.name, arq.size, tuple(mapa.items())):
            return
    else:
        try:
            with db() as s:
                with st.spinner("Validando..."):
                    v = I.validar(s, df, mapa)
        except ValueError as e:
            st.error(str(e))
            return
        st.session_state["imp_validacao"] = v
        st.session_state["imp_validacao_arq"] = (arq.name, arq.size, tuple(mapa.items()))

    validos = len(v.lancamentos)
    m1, m2, m3 = st.columns(3)
    m1.metric("Linhas", f"{v.linhas:,}".replace(",", "."))
    m2.metric("Lançamentos válidos", f"{validos:,}".replace(",", "."))
    m3.metric("Lançamentos com erro", f"{v.lotes_com_erro:,}".replace(",", "."))
    st.caption(f"Total a débito dos lançamentos válidos: R$ {brl(Decimal(v.total_centavos) / 100)}")
    if v.erros:
        st.warning(f"Problemas encontrados: {v.total_erros:,}.".replace(",", "."))
        with st.expander(f"Ver os {len(v.erros)} primeiros"):
            st.text("\n".join(v.erros))
    if validos == 0:
        return
    if per := I.periodo(v):
        st.caption(f"Período dos lançamentos válidos: {per[0]:%d/%m/%Y} a {per[1]:%d/%m/%Y}.")
    confirma = True
    if not v.ok:
        confirma = st.checkbox(f"Importar só os {validos:,} lançamentos válidos e ignorar os com erro".replace(",", "."))
    if st.button("Importar", type="primary", disabled=not confirma, key="imp_gravar"):
        barra = st.progress(0.0, "Gravando...")
        try:
            with db() as s:
                n = I.gravar(s, v, u.id, arq.name, progresso=lambda x: barra.progress(min(x, 1.0), "Gravando..."))
        except ValueError as e:
            st.error(str(e))
            return
        for k in ("imp_validacao", "imp_validacao_arq"):
            st.session_state.pop(k, None)
        st.session_state["imp_v"] = versao + 1
        st.session_state["msg_importacao"] = f"{n:,} lançamentos importados.".replace(",", ".")
        st.rerun()


def _novo_lancamento(u: Usuario) -> None:
    with db() as s:
        analiticas = contas.listar(s, so_analiticas=True)
        fechado = L.data_fechada_ate(s)
    if not analiticas:
        st.info("Cadastre contas analíticas antes de lançar.")
        return
    por_rotulo = {_rotulo(c): c.id for c in analiticas}

    if fechado:
        st.caption(f"Período fechado até {fechado:%d/%m/%Y}.")
    versao = st.session_state.setdefault("form_lanc_versao", 0)
    c1, c2 = st.columns([1, 3])
    data = c1.date_input("Data", date.today(), format="DD/MM/YYYY", key=f"lanc_data_{versao}")
    historico = c2.text_input("Histórico", key=f"lanc_hist_{versao}")

    vazio = pd.DataFrame(
        {"Conta": pd.Series([pd.NA, pd.NA], dtype="string"), "Débito": [0.0, 0.0], "Crédito": [0.0, 0.0]}
    )
    grade = st.data_editor(
        vazio,
        num_rows="dynamic",
        use_container_width=True,
        key=f"lanc_grade_{versao}",
        column_config={
            "Conta": st.column_config.SelectboxColumn("Conta", options=list(por_rotulo), required=True, width="large"),
            "Débito": st.column_config.NumberColumn("Débito", min_value=0.0, step=0.01, format="%.2f"),
            "Crédito": st.column_config.NumberColumn("Crédito", min_value=0.0, step=0.01, format="%.2f"),
        },
    )
    tot_d = sum(Decimal(str(v or 0)).quantize(Decimal("0.01")) for v in grade["Débito"].fillna(0))
    tot_c = sum(Decimal(str(v or 0)).quantize(Decimal("0.01")) for v in grade["Crédito"].fillna(0))
    m1, m2, m3 = st.columns(3)
    m1.metric("Total débitos", brl(tot_d))
    m2.metric("Total créditos", brl(tot_c))
    m3.metric("Diferença", brl(tot_d - tot_c))

    if st.button("Gravar lançamento", type="primary", disabled=tot_d == 0 or tot_d != tot_c):
        itens = []
        for _, linha in grade.iterrows():
            if pd.isna(linha["Conta"]) or not linha["Conta"]:
                if linha[["Débito", "Crédito"]].fillna(0).any():
                    st.error("Há valor em linha sem conta.")
                    return
                continue
            d = 0 if pd.isna(linha["Débito"]) else linha["Débito"]
            c = 0 if pd.isna(linha["Crédito"]) else linha["Crédito"]
            itens.append(ItemPartida(por_rotulo[linha["Conta"]], d, c))
        try:
            with db() as s:
                lanc = L.criar_lancamento(s, data, historico, itens, u.id)
                numero = lanc.id
            st.session_state["form_lanc_versao"] = versao + 1
            st.session_state["msg_lanc"] = f"Lançamento #{numero} gravado."
            st.rerun()
        except ValueError as e:
            st.error(str(e))
    if msg := st.session_state.pop("msg_lanc", None):
        st.success(msg)


def _consultar_lancamentos(u: Usuario) -> None:
    ini, fim = periodo("cons")
    with db() as s:
        total = L.contar(s, ini, fim)
        lista = L.listar(s, ini, fim, limite=LIMITE_CONSULTA)
        estornados = L.ids_estornados(s)
        linhas = []
        for lanc in lista:
            for p in lanc.partidas:
                linhas.append(
                    {
                        "Nº": lanc.id,
                        "Data": lanc.data.strftime("%d/%m/%Y"),
                        "Histórico": lanc.historico,
                        "Conta": _rotulo(p.conta),
                        "Débito": float(p.debito),
                        "Crédito": float(p.credito),
                        "Situação": "estornado" if lanc.id in estornados else ("estorno" if lanc.estorno_de else ""),
                        "Usuário": lanc.autor.login,
                    }
                )
    if not linhas:
        st.info("Nenhum lançamento no período.")
        return
    if total > LIMITE_CONSULTA:
        st.caption(
            f"Mostrando os {LIMITE_CONSULTA:,} lançamentos mais recentes de {total:,} no período. ".replace(",", ".")
            + "Reduza o período para ver os demais; os relatórios consideram todos."
        )
    df = pd.DataFrame(linhas)
    st.dataframe(
        df,
        hide_index=True,
        use_container_width=True,
        column_config={
            "Débito": st.column_config.NumberColumn(format="%.2f"),
            "Crédito": st.column_config.NumberColumn(format="%.2f"),
        },
    )
    st.download_button("Baixar CSV", _csv(df), f"lancamentos_{ini}_{fim}.csv", "text/csv")

    if auth.pode(u, "estornar"):
        candidatos = [lanc.id for lanc in lista if lanc.id not in estornados and not lanc.estorno_de]
        with st.expander("Estornar um lançamento"):
            if not candidatos:
                st.caption("Nenhum lançamento do período pode ser estornado.")
                return
            with st.form("estorno", clear_on_submit=True):
                alvo = st.selectbox("Lançamento nº", candidatos)
                data_est = st.date_input("Data do estorno", date.today(), format="DD/MM/YYYY")
                motivo = st.text_input("Motivo")
                ok = st.form_submit_button("Estornar")
            if ok:
                try:
                    with db() as s:
                        est = L.estornar(s, alvo, data_est, u.id, motivo)
                        numero = est.id
                    st.success(f"Estorno gravado como lançamento #{numero}.")
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))


# --------------------------------------------------------------------------- plano de contas
def pagina_plano() -> None:
    u = exigir("ver")
    st.title("Plano de contas")
    with db() as s:
        lista = contas.listar(s, so_ativas=False)
        df = pd.DataFrame(
            [
                {
                    "Código": c.codigo,
                    "Nome": ("    " * (contas.nivel(c.codigo) - 1)) + c.nome,
                    "Grupo": contas.grupo(c.codigo),
                    "Natureza": c.natureza,
                    "Tipo": "Analítica" if c.analitica else "Sintética",
                    "Ativa": c.ativa,
                }
                for c in lista
            ]
        )

    if not auth.pode(u, "plano"):
        st.dataframe(df, hide_index=True, use_container_width=True)
        return

    if df.empty:
        st.info("Plano de contas vazio.")
        if st.button("Carregar plano padrão (inspirado no COSIF)", type="primary"):
            with db() as s:
                n = contas.carregar_plano_padrao(s, u.id)
            st.success(f"{n} contas criadas.")
            st.rerun()
    else:
        st.dataframe(df, hide_index=True, use_container_width=True, height=420)
        c1, c2 = st.columns([1, 1])
        c1.download_button("Baixar CSV", _csv(df), "plano_de_contas.csv", "text/csv")
        if c2.button("Atualizar plano padrão", help="Cria as contas do plano padrão que ainda não existem, "
                     "como as do módulo fiscal. Não altera nem apaga contas existentes."):
            try:
                with db() as s:
                    n = contas.carregar_plano_padrao(s, u.id)
                st.success(f"{n} contas novas criadas." if n else "O plano já tem todas as contas padrão.")
                if n:
                    st.rerun()
            except ValueError as e:
                st.error(str(e))

    t1, t2 = st.tabs(["Nova conta", "Importar CSV"])
    with t1:
        with st.form("nova_conta", clear_on_submit=True):
            c1, c2 = st.columns([1, 2])
            codigo = c1.text_input("Código", placeholder="1.1.2.10.00")
            nome = c2.text_input("Nome")
            c3, c4 = st.columns(2)
            natureza = c3.radio("Natureza", ["D", "C"], horizontal=True)
            tipo = c4.radio("Tipo", ["Analítica", "Sintética"], horizontal=True)
            ok = st.form_submit_button("Criar conta", type="primary")
        if ok:
            try:
                with db() as s:
                    contas.criar_conta(s, codigo, nome, natureza, tipo == "Analítica", u.id)
                st.success("Conta criada.")
                st.rerun()
            except ValueError as e:
                st.error(str(e))
    with t2:
        st.caption("Colunas: codigo; nome; natureza (D/C); analitica (S/N). Contas já existentes são ignoradas.")
        arq = st.file_uploader("Arquivo CSV", type="csv")
        if arq and st.button("Importar"):
            try:
                with db() as s:
                    criadas, erros = contas.importar_csv(s, arq.getvalue().decode("utf-8-sig"), u.id)
                st.success(f"{criadas} contas criadas.")
                for e in erros:
                    st.warning(e)
            except (ValueError, UnicodeDecodeError) as e:
                st.error(str(e))


# --------------------------------------------------------------------------- relatórios
def pagina_razao() -> None:
    exigir("ver")
    st.title("Razão")
    with db() as s:
        analiticas = contas.listar(s, so_analiticas=True, so_ativas=False)
    if not analiticas:
        st.info("Sem contas analíticas.")
        return
    conta = st.selectbox("Conta", analiticas, format_func=_rotulo)
    ini, fim = periodo("razao")
    with db() as s:
        ant, df = R.razao(s, conta.id, ini, fim)
    st.write(f"Saldo anterior: **{saldo_dc(ant)}**")
    if df.empty:
        st.info("Sem movimento no período.")
        return
    saida = pd.DataFrame(
        {
            "Data": pd.to_datetime(df["data"]).dt.strftime("%d/%m/%Y"),
            "Nº": df["lancamento"],
            "Histórico": df["historico"],
            "Débito": df["debito"].map(brl),
            "Crédito": df["credito"].map(brl),
            "Saldo": df["saldo"].map(saldo_dc),
        }
    )
    st.dataframe(saida, hide_index=True, use_container_width=True)
    st.write(f"Saldo final: **{saldo_dc(df['saldo'].iloc[-1])}**")
    st.download_button("Baixar CSV", _csv(saida), f"razao_{conta.codigo}.csv", "text/csv")


def pagina_balancete() -> None:
    exigir("ver")
    st.title("Balancete de verificação")
    ini, fim = periodo("bal")
    c1, c2 = st.columns(2)
    zeradas = c1.toggle("Mostrar contas zeradas")
    so_analiticas = c2.toggle("Só analíticas")
    with db() as s:
        bal = R.balancete(s, ini, fim, incluir_zeradas=zeradas)
    if bal.empty:
        st.info("Sem movimento.")
        return
    deb, cred = R.totais_balancete(bal)
    if so_analiticas:
        bal = bal[bal["analitica"]]
    saida = pd.DataFrame(
        {
            "Código": bal["codigo"],
            "Conta": [("    " * (n - 1)) + nome for n, nome in zip(bal["nivel"], bal["nome"])],
            "Saldo anterior": bal["saldo_anterior"].map(saldo_dc),
            "Débitos": bal["debitos"].map(brl),
            "Créditos": bal["creditos"].map(brl),
            "Saldo atual": bal["saldo_atual"].map(saldo_dc),
        }
    )
    st.dataframe(saida, hide_index=True, use_container_width=True, height=520)
    m1, m2, m3 = st.columns(3)
    m1.metric("Total de débitos", brl(deb))
    m2.metric("Total de créditos", brl(cred))
    m3.metric("Diferença", brl(deb - cred))
    st.download_button("Baixar CSV", _csv(saida), f"balancete_{ini}_{fim}.csv", "text/csv")


def pagina_dre() -> None:
    exigir("ver")
    st.title("Demonstração do resultado")
    hoje = date.today()
    ini, fim = periodo("dre", hoje.replace(month=1, day=1))
    with db() as s:
        d = R.dre(s, ini, fim)
    _tabela_demonstrativo(d)
    st.download_button(
        "Baixar CSV", _csv(d.assign(valor=d["valor"].map(float))[["descricao", "valor"]]), "dre.csv", "text/csv"
    )


def _tabela_demonstrativo(d: pd.DataFrame) -> None:
    linhas = []
    for _, r in d.iterrows():
        desc = r["descricao"]
        if r["tipo"] == "conta":
            desc = f"&nbsp;&nbsp;&nbsp;&nbsp;{desc}"
        elif r["tipo"] in ("subtotal", "resultado"):
            desc = f"<b>{desc}</b>"
        valor = brl(r["valor"])
        cor = "#C62828" if r["valor"] < 0 and r["tipo"] == "resultado" else "inherit"
        estilo = ' class="rf-total"' if r["tipo"] == "resultado" else ""
        peso = "700" if r["tipo"] != "conta" else "400"
        linhas.append(
            f'<tr{estilo}><td style="font-weight:{peso}">{desc}</td>'
            f'<td style="text-align:right;font-weight:{peso};color:{cor}">{valor}</td></tr>'
        )
    st.markdown(
        '<table style="width:100%;border-collapse:collapse">' + "".join(linhas) + "</table>",
        unsafe_allow_html=True,
    )


def pagina_balanco() -> None:
    exigir("ver")
    st.title("Balanço patrimonial")
    data_base = st.date_input("Data-base", date.today(), format="DD/MM/YYYY")
    with db() as s:
        b = R.balanco(s, data_base)

    def mostrar(df: pd.DataFrame) -> None:
        if df.empty:
            st.caption("Sem saldo.")
            return
        st.dataframe(
            pd.DataFrame(
                {
                    "Código": df["codigo"],
                    "Conta": [("    " * (n - 1)) + nome for n, nome in zip(df["nivel"], df["nome"])],
                    "Valor": df["valor"].map(brl),
                }
            ),
            hide_index=True,
            use_container_width=True,
        )

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Ativo")
        mostrar(b["ativo"])
        st.metric("Total do ativo", f"R$ {brl(b['total_ativo'])}")
    with c2:
        st.subheader("Passivo")
        mostrar(b["passivo"])
        st.subheader("Patrimônio líquido")
        mostrar(b["pl"])
        st.write(f"Resultado do período (não encerrado): **R$ {brl(b['resultado_periodo'])}**")
        st.metric("Total do passivo + PL", f"R$ {brl(b['total_passivo'] + b['total_pl'])}")
    if b["diferenca"] == 0:
        st.success("Ativo = Passivo + PL.")
    else:
        st.error(f"Diferença de R$ {brl(b['diferenca'])}.")


# --------------------------------------------------------------------------- administração
def pagina_fechamento() -> None:
    u = exigir("fechar")
    st.title("Fechamento de período")
    with db() as s:
        atual = L.data_fechada_ate(s)
    st.write(f"Fechado até: **{atual:%d/%m/%Y}**" if atual else "Nenhum período fechado.")
    st.caption("Depois de fechar, ninguém lança nem estorna em datas até o fechamento. Não há reabertura.")
    with st.form("fechar"):
        ate = st.date_input("Fechar até", format="DD/MM/YYYY")
        confirma = st.checkbox("Confirmo que conferi o balancete do período")
        ok = st.form_submit_button("Fechar período", type="primary")
    if ok:
        if not confirma:
            st.warning("Marque a confirmação.")
            return
        try:
            with db() as s:
                L.fechar_periodo(s, ate, u.id)
            st.success(f"Período fechado até {ate:%d/%m/%Y}.")
            st.rerun()
        except ValueError as e:
            st.error(str(e))


def pagina_usuarios() -> None:
    u = exigir("usuarios")
    st.title("Usuários")
    with db() as s:
        usuarios = list(s.scalars(select(Usuario).order_by(Usuario.login)))
        trilha = list(s.scalars(select(Auditoria).order_by(Auditoria.id.desc()).limit(300)))
        logins = {x.id: x.login for x in usuarios}

    st.dataframe(
        pd.DataFrame(
            [{"Login": x.login, "Nome": x.nome, "Perfil": x.perfil, "Ativo": x.ativo} for x in usuarios]
        ),
        hide_index=True,
        use_container_width=True,
    )
    st.caption("Perfis: **admin** (tudo) · **contador** (lança e estorna) · **leitor** (só consulta).")

    t1, t2, t3 = st.tabs(["Novo usuário", "Ativar/desativar", "Trilha de auditoria"])
    with t1:
        with st.form("novo_usuario", clear_on_submit=True):
            nome = st.text_input("Nome")
            login = st.text_input("Login")
            perfil = st.selectbox("Perfil", auth.PERFIS, index=1)
            senha = st.text_input("Senha inicial (mín. 8 caracteres)", type="password")
            ok = st.form_submit_button("Criar usuário", type="primary")
        if ok:
            try:
                with db() as s:
                    auth.criar_usuario(s, login, nome, senha, perfil, u.id)
                st.success("Usuário criado. Peça para ele trocar a senha no primeiro acesso.")
                st.rerun()
            except ValueError as e:
                st.error(str(e))
    with t2:
        outros = [x for x in usuarios if x.id != u.id]
        if outros:
            alvo = st.selectbox("Usuário", outros, format_func=lambda x: f"{x.login} ({'ativo' if x.ativo else 'inativo'})")
            if st.button("Desativar" if alvo.ativo else "Reativar"):
                with db() as s:
                    auth.definir_ativo(s, alvo.id, not alvo.ativo, u.id)
                st.rerun()
        else:
            st.caption("Só existe você.")
    with t3:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Quando (UTC)": a.em.strftime("%d/%m/%Y %H:%M:%S"),
                        "Usuário": logins.get(a.usuario_id, "—"),
                        "Ação": a.acao,
                        "Detalhe": a.detalhe,
                    }
                    for a in trilha
                ]
            ),
            hide_index=True,
            use_container_width=True,
        )
