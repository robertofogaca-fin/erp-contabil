"""Telas do módulo fiscal: parceiros, NF de entrada, faturamento, contas a pagar/receber e tributos."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pandas as pd
import streamlit as st

from erp import auth, contas, fiscal, parceiros
from erp.fiscal import Aliquotas, Retencoes
from erp.models import Conta, DocumentoFiscal, Parceiro
from erp.ui.comum import brl, db, exigir, periodo

AVISO_DIDATICO = (
    "Módulo didático: a numeração e os tributos são controle interno. "
    "Não há emissão de nota com validade jurídica nem envio a prefeitura ou Receita."
)


def _csv(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")


def _rotulo_parceiro(p: Parceiro) -> str:
    return f"{p.nome} · {parceiros.formatar_documento(p.documento)}"


def _rotulo_conta(c: Conta) -> str:
    return f"{c.codigo} · {c.nome}"


# --------------------------------------------------------------------------- parceiros
def pagina_parceiros() -> None:
    u = exigir("ver")
    st.title("Fornecedores e clientes")
    with db() as s:
        lista = parceiros.listar(s)
    if lista:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Nome": p.nome,
                        "CNPJ/CPF": parceiros.formatar_documento(p.documento),
                        "Fornecedor": p.fornecedor,
                        "Cliente": p.cliente,
                    }
                    for p in lista
                ]
            ),
            hide_index=True,
            use_container_width=True,
        )
    else:
        st.info("Nenhum parceiro cadastrado.")

    if not auth.pode(u, "lancar"):
        return
    st.subheader("Novo cadastro")
    with st.form("novo_parceiro", clear_on_submit=True):
        c1, c2 = st.columns([1, 2])
        doc = c1.text_input("CNPJ ou CPF")
        nome = c2.text_input("Razão social / nome")
        c3, c4 = st.columns(2)
        forn = c3.checkbox("Fornecedor")
        cli = c4.checkbox("Cliente")
        ok = st.form_submit_button("Cadastrar", type="primary")
    if ok:
        try:
            with db() as s:
                parceiros.criar_parceiro(s, doc, nome, forn, cli, u.id)
            st.success("Cadastro feito.")
            st.rerun()
        except ValueError as e:
            st.error(str(e))


# --------------------------------------------------------------------------- formulário de tributos
def _campos_tributos(tipo: str, valor: float, chave: str) -> fiscal.Calculo | None:
    """Retenções e alíquotas editáveis, com prévia do cálculo."""
    st.markdown("**Retenções na fonte**")
    r1, r2, r3, r4 = st.columns(4)
    ret = Retencoes(
        irrf=r1.checkbox("IRRF", key=f"{chave}_r_irrf"),
        csrf=r2.checkbox("PIS/COFINS/CSLL", key=f"{chave}_r_csrf"),
        iss=r3.checkbox("ISS", key=f"{chave}_r_iss"),
        inss=r4.checkbox("INSS", key=f"{chave}_r_inss"),
    )
    padrao = Aliquotas()
    with st.expander("Alíquotas (%)"):
        a1, a2, a3, a4 = st.columns(4)

        def campo(col, rotulo, nome):
            return Decimal(str(col.number_input(rotulo, 0.0, 100.0, float(getattr(padrao, nome)), 0.05,
                                                format="%.2f", key=f"{chave}_a_{nome}")))

        aliq = Aliquotas(
            iss=campo(a1, "ISS", "iss"),
            irrf=campo(a2, "IRRF", "irrf"),
            inss=campo(a3, "INSS", "inss"),
            pis_retido=campo(a4, "PIS retido", "pis_retido"),
            cofins_retido=campo(a1, "COFINS retida", "cofins_retido"),
            csll_retido=campo(a2, "CSLL retida", "csll_retido"),
            cbs=campo(a3, "CBS (teste 2026)", "cbs"),
            ibs=campo(a4, "IBS (teste 2026)", "ibs"),
            pis=campo(a1, "PIS (Lucro Real)", "pis") if tipo == "saida" else padrao.pis,
            cofins=campo(a2, "COFINS (Lucro Real)", "cofins") if tipo == "saida" else padrao.cofins,
        )
        if tipo == "entrada":
            st.caption("Na entrada, a alíquota de ISS só é usada se houver retenção de ISS.")
    if not valor:
        return None
    try:
        calc = fiscal.calcular(tipo, valor, ret, aliq)
    except ValueError as e:
        st.error(str(e))
        return None

    linhas = [("Valor do serviço", calc.valor_bruto)]
    if tipo == "saida":
        linhas += [("PIS (Lucro Real)", calc.pis), ("COFINS (Lucro Real)", calc.cofins), ("ISS devido", calc.iss)]
    linhas += [
        ("(-) IRRF retido", -calc.irrf),
        ("(-) PIS retido", -calc.pis_retido),
        ("(-) COFINS retida", -calc.cofins_retido),
        ("(-) CSLL retida", -calc.csll_retido),
        ("(-) ISS retido", -calc.iss_retido),
        ("(-) INSS retido", -calc.inss_retido),
        ("Valor líquido " + ("a pagar" if tipo == "entrada" else "a receber"), calc.valor_liquido),
        ("CBS destacada (informativa)", calc.cbs),
        ("IBS destacado (informativo)", calc.ibs),
    ]
    previa = pd.DataFrame([(d, brl(v)) for d, v in linhas if v != 0 or "líquido" in d], columns=["", "R$"])
    st.dataframe(previa, hide_index=True, use_container_width=True, height=35 * (len(previa) + 1) + 3)
    for aviso in calc.avisos:
        st.caption(aviso)
    return calc


# --------------------------------------------------------------------------- entrada
def pagina_nf_entrada() -> None:
    u = exigir("ver")
    st.title("Notas fiscais recebidas")
    st.caption(AVISO_DIDATICO)
    abas = st.tabs(["Consultar"] + (["Registrar NF"] if auth.pode(u, "lancar") else []))
    with abas[0]:
        _consultar_documentos("entrada", u)
    if len(abas) > 1:
        with abas[1]:
            _registrar_entrada(u)


def _registrar_entrada(u) -> None:
    with db() as s:
        fornecedores = parceiros.listar(s, fornecedores=True)
        despesas = [c for c in contas.listar(s, so_analiticas=True) if c.codigo.startswith("8")]
    if not fornecedores:
        st.info("Cadastre um fornecedor em **Fornecedores e clientes**.")
        return
    v = st.session_state.setdefault("nf_ent_v", 0)
    k = f"ent{v}"
    forn = st.selectbox("Fornecedor", fornecedores, format_func=_rotulo_parceiro, key=f"{k}_forn")
    c1, c2, c3, c4 = st.columns(4)
    numero = c1.text_input("Número da NF", key=f"{k}_num")
    serie = c2.text_input("Série", "1", key=f"{k}_serie")
    emissao = c3.date_input("Emissão", date.today(), format="DD/MM/YYYY", key=f"{k}_emi")
    venc = c4.date_input("Vencimento", date.today() + timedelta(days=30), format="DD/MM/YYYY", key=f"{k}_venc")
    c5, c6 = st.columns([3, 1])
    descricao = c5.text_input("Descrição do serviço", key=f"{k}_desc")
    cod_serv = c6.text_input("Item LC 116", placeholder="17.01", key=f"{k}_lc")
    conta = st.selectbox("Conta de despesa", despesas, format_func=_rotulo_conta, key=f"{k}_conta")
    valor = st.number_input("Valor do serviço (R$)", 0.0, step=100.0, format="%.2f", key=f"{k}_valor")
    calc = _campos_tributos("entrada", valor, k)

    if st.button("Registrar NF e gerar contas a pagar", type="primary", disabled=calc is None, key=f"{k}_ok"):
        try:
            with db() as s:
                doc = fiscal.registrar_entrada(
                    s, forn.id, numero, serie, emissao, venc, descricao, conta.id, calc, u.id, cod_serv
                )
                msg = f"NF {doc.numero}/{doc.serie} registrada: título a pagar de R$ {brl(doc.valor_liquido)} gerado."
            st.session_state["nf_ent_v"] = v + 1
            st.session_state["msg_fiscal"] = msg
            st.rerun()
        except ValueError as e:
            st.error(str(e))
    if msg := st.session_state.pop("msg_fiscal", None):
        st.success(msg)


# --------------------------------------------------------------------------- faturamento
def pagina_faturamento() -> None:
    u = exigir("ver")
    st.title("Faturamento")
    st.caption(AVISO_DIDATICO)
    abas = st.tabs(["Consultar"] + (["Emitir fatura"] if auth.pode(u, "lancar") else []))
    with abas[0]:
        _consultar_documentos("saida", u)
    if len(abas) > 1:
        with abas[1]:
            _emitir_fatura(u)


def _emitir_fatura(u) -> None:
    with db() as s:
        clientes = parceiros.listar(s, clientes=True)
        receitas = [c for c in contas.listar(s, so_analiticas=True) if c.codigo.startswith("7")]
    if not clientes:
        st.info("Cadastre um cliente em **Fornecedores e clientes**.")
        return
    v = st.session_state.setdefault("fat_v", 0)
    k = f"fat{v}"
    cli = st.selectbox("Cliente", clientes, format_func=_rotulo_parceiro, key=f"{k}_cli")
    c1, c2, c3 = st.columns(3)
    serie = c1.text_input("Série", "1", key=f"{k}_serie")
    emissao = c2.date_input("Emissão", date.today(), format="DD/MM/YYYY", key=f"{k}_emi")
    venc = c3.date_input("Vencimento", date.today() + timedelta(days=30), format="DD/MM/YYYY", key=f"{k}_venc")
    with db() as s:
        st.caption(f"Próximo número da série {serie or '1'}: **{fiscal.proximo_numero(s, serie or '1')}**")
    c4, c5 = st.columns([3, 1])
    descricao = c4.text_input("Descrição do serviço", key=f"{k}_desc")
    cod_serv = c5.text_input("Item LC 116", placeholder="17.19", key=f"{k}_lc")
    padrao = next((i for i, c in enumerate(receitas) if c.codigo == fiscal.CONTAS["receita_servicos"]), 0)
    conta = st.selectbox("Conta de receita", receitas, index=padrao, format_func=_rotulo_conta, key=f"{k}_conta")
    valor = st.number_input("Valor do serviço (R$)", 0.0, step=100.0, format="%.2f", key=f"{k}_valor")
    calc = _campos_tributos("saida", valor, k)

    if st.button("Emitir fatura e gerar contas a receber", type="primary", disabled=calc is None, key=f"{k}_ok"):
        try:
            with db() as s:
                doc = fiscal.emitir_fatura(
                    s, cli.id, emissao, venc, descricao, calc, u.id, serie, conta.id, cod_serv
                )
                msg = f"Fatura nº {doc.numero}/{doc.serie} emitida: título a receber de R$ {brl(doc.valor_liquido)}."
            st.session_state["fat_v"] = v + 1
            st.session_state["msg_fat"] = msg
            st.rerun()
        except ValueError as e:
            st.error(str(e))
    if msg := st.session_state.pop("msg_fat", None):
        st.success(msg)


# --------------------------------------------------------------------------- consulta e cancelamento
def _consultar_documentos(tipo: str, u) -> None:
    ini, fim = periodo(f"doc_{tipo}")
    with db() as s:
        docs = fiscal.documentos(s, tipo, ini, fim)
        linhas = [
            {
                "id": d.id,
                "Número": f"{d.numero}/{d.serie}",
                "Emissão": d.emissao.strftime("%d/%m/%Y"),
                "Vencimento": d.vencimento.strftime("%d/%m/%Y"),
                ("Fornecedor" if tipo == "entrada" else "Cliente"): d.parceiro.nome,
                "Bruto": float(d.valor_bruto),
                "Retido": float(d.total_retido),
                "Líquido": float(d.valor_liquido),
                "CBS": float(d.cbs),
                "IBS": float(d.ibs),
                "Situação": "cancelada" if d.cancelado else "ativa",
            }
            for d in docs
        ]
    if not linhas:
        st.info("Nenhuma nota no período.")
        return
    df = pd.DataFrame(linhas)
    money = {c: st.column_config.NumberColumn(format="%.2f") for c in ("Bruto", "Retido", "Líquido", "CBS", "IBS")}
    st.dataframe(df.drop(columns="id"), hide_index=True, use_container_width=True, column_config=money)
    st.download_button("Baixar CSV", _csv(df.drop(columns="id")), f"notas_{tipo}_{ini}_{fim}.csv", "text/csv",
                       key=f"csv_{tipo}")

    opcoes = {f"{r['Número']} · {r[('Fornecedor' if tipo == 'entrada' else 'Cliente')]}": r["id"] for r in linhas}
    escolha = st.selectbox("Ver nota", list(opcoes), key=f"ver_{tipo}")
    with db() as s:
        d = s.get(DocumentoFiscal, opcoes[escolha])
        _espelho(d)
        pode_cancelar = auth.pode(u, "estornar") and not d.cancelado
        doc_id = d.id
    if pode_cancelar:
        with st.expander("Cancelar esta nota"):
            with st.form(f"cancelar_{tipo}", clear_on_submit=True):
                data_c = st.date_input("Data do cancelamento", date.today(), format="DD/MM/YYYY")
                motivo = st.text_input("Motivo")
                ok = st.form_submit_button("Cancelar nota")
            if ok:
                try:
                    with db() as s:
                        fiscal.cancelar_documento(s, doc_id, data_c, motivo, u.id)
                    st.success("Nota cancelada: lançamento estornado e título cancelado.")
                    st.rerun()
                except ValueError as e:
                    st.error(str(e))


def _espelho(d: DocumentoFiscal) -> None:
    """Espelho da nota, no formato de leitura de uma NFS-e."""
    titulo = "NOTA FISCAL RECEBIDA" if d.tipo == "entrada" else "FATURA DE SERVIÇOS (controle interno)"
    papel = "Prestador" if d.tipo == "entrada" else "Tomador"
    linhas = [
        ("Valor do serviço", d.valor_bruto),
        ("PIS", d.pis), ("COFINS", d.cofins), ("ISS", d.iss),
        ("IRRF retido", d.irrf), ("PIS retido", d.pis_retido), ("COFINS retida", d.cofins_retido),
        ("CSLL retida", d.csll_retido), ("ISS retido", d.iss_retido), ("INSS retido", d.inss_retido),
        ("Valor líquido", d.valor_liquido),
        (f"CBS ({brl(d.base_cbs_ibs)} de base)", d.cbs), ("IBS", d.ibs),
    ]
    corpo = "".join(
        f"<tr><td>{a}</td><td style='text-align:right'>{brl(b)}</td></tr>"
        for a, b in linhas if b != 0 or a == "Valor líquido"
    )
    cancelada = "<p style='color:#C62828;font-weight:700'>CANCELADA</p>" if d.cancelado else ""
    st.markdown(
        f"""
<div style="border:1px solid #D0D0CC;border-top:4px solid #F56600;padding:14px 18px;background:white">
<div style="display:flex;justify-content:space-between"><b>{titulo}</b><b>Nº {d.numero} · Série {d.serie}</b></div>
{cancelada}
<p style="margin:8px 0 4px">{papel}: <b>{d.parceiro.nome}</b> · {parceiros.formatar_documento(d.parceiro.documento)}</p>
<p style="margin:0 0 4px">Emissão {d.emissao:%d/%m/%Y} · Vencimento {d.vencimento:%d/%m/%Y}
{(' · Item LC 116: ' + d.codigo_servico) if d.codigo_servico else ''}</p>
<p style="margin:0 0 8px">Serviço: {d.descricao}</p>
<table style="width:100%;border-collapse:collapse">{corpo}</table>
<p style="font-size:0.8rem;color:#666;margin-top:8px">CBS e IBS: destaque de teste de 2026, sem efeito no valor a pagar ou receber.</p>
</div>
""",
        unsafe_allow_html=True,
    )


# --------------------------------------------------------------------------- contas a pagar / receber
def pagina_contas_pagar() -> None:
    _pagina_titulos("pagar")


def pagina_contas_receber() -> None:
    _pagina_titulos("receber")


def _pagina_titulos(tipo: str) -> None:
    u = exigir("ver")
    st.title("Contas a pagar" if tipo == "pagar" else "Contas a receber")
    hoje = date.today()
    so_abertos = st.toggle("Só em aberto", value=True, key=f"abertos_{tipo}")
    with db() as s:
        lista = fiscal.titulos(s, tipo, so_abertos)
        bancos = [c for c in contas.listar(s, so_analiticas=True) if c.codigo.startswith("1.1")]
        linhas = [
            {
                "id": t.id,
                "Vencimento": t.vencimento,
                ("Fornecedor" if tipo == "pagar" else "Cliente"): t.parceiro.nome,
                "Documento": f"{t.documento.numero}/{t.documento.serie}",
                "Valor": float(t.valor),
                "Situação": t.situacao(hoje),
                "Baixa": t.data_baixa.strftime("%d/%m/%Y") if t.data_baixa else "",
            }
            for t in lista
        ]
    if msg := st.session_state.pop(f"msg_baixa_{tipo}", None):
        st.success(msg)
    if not linhas:
        st.info("Nenhum título.")
        return
    df = pd.DataFrame(linhas)
    abertos = df[df["Situação"].isin(["a vencer", "vencido"])]
    c1, c2, c3 = st.columns(3)
    c1.metric("Em aberto", f"R$ {brl(abertos['Valor'].sum())}")
    c2.metric("Vencido", f"R$ {brl(abertos[abertos['Situação'] == 'vencido']['Valor'].sum())}")
    c3.metric("Vence em 7 dias", f"R$ {brl(abertos[(abertos['Vencimento'] >= hoje) & (abertos['Vencimento'] <= hoje + timedelta(days=7))]['Valor'].sum())}")

    mostrar = df.drop(columns="id").assign(Vencimento=df["Vencimento"].map(lambda d: d.strftime("%d/%m/%Y")))
    st.dataframe(mostrar, hide_index=True, use_container_width=True,
                 column_config={"Valor": st.column_config.NumberColumn(format="%.2f")})
    st.download_button("Baixar CSV", _csv(mostrar), f"contas_a_{tipo}.csv", "text/csv", key=f"csv_tit_{tipo}")

    if not auth.pode(u, "lancar") or abertos.empty:
        return
    verbo = "Pagar" if tipo == "pagar" else "Receber"
    st.subheader(f"Registrar {'pagamento' if tipo == 'pagar' else 'recebimento'}")
    rotulos = {
        f"{r['Documento']} · {r[('Fornecedor' if tipo == 'pagar' else 'Cliente')]} · R$ {brl(r['Valor'])}": r["id"]
        for _, r in abertos.iterrows()
    }
    with st.form(f"baixa_{tipo}", clear_on_submit=True):
        alvo = st.selectbox("Título", list(rotulos))
        c1, c2 = st.columns(2)
        data_b = c1.date_input("Data", hoje, format="DD/MM/YYYY")
        padrao = next((i for i, c in enumerate(bancos) if c.codigo == fiscal.CONTAS["banco"]), 0)
        banco = c2.selectbox("Conta", bancos, index=padrao, format_func=_rotulo_conta)
        ok = st.form_submit_button(verbo, type="primary")
    if ok:
        try:
            with db() as s:
                fiscal.baixar_titulo(s, rotulos[alvo], data_b, banco.id, u.id)
            st.session_state[f"msg_baixa_{tipo}"] = f"Baixa de {alvo} registrada e contabilizada."
            st.rerun()
        except ValueError as e:
            st.error(str(e))


# --------------------------------------------------------------------------- tributos
def pagina_tributos() -> None:
    exigir("ver")
    st.title("Apuração de tributos")
    st.caption("Resumo das notas não canceladas emitidas no período. " + AVISO_DIDATICO)
    ini, fim = periodo("trib")
    with db() as s:
        a = fiscal.apuracao(s, ini, fim)

    def tabela(linhas):
        st.dataframe(pd.DataFrame([(d, brl(v)) for d, v in linhas], columns=["", "R$"]),
                     hide_index=True, use_container_width=True)

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Sobre o faturamento")
        tabela([
            ("Faturamento bruto", a["faturamento_bruto"]),
            ("PIS (1,65%)", a["pis"]),
            ("COFINS (7,6%)", a["cofins"]),
            ("ISS devido", a["iss"]),
            ("(-) ISS retido pelos clientes", -a["iss_retido_clientes"]),
            ("ISS a recolher", a["iss"] - a["iss_retido_clientes"]),
        ])
        st.subheader("Retidos pelos clientes")
        st.caption("Antecipações a compensar.")
        tabela([
            ("IRRF", a["irrf_compensar"]),
            ("PIS/COFINS/CSLL", a["csrf_compensar"]),
            ("INSS", a["inss_compensar"]),
        ])
    with c2:
        st.subheader("Retidos de fornecedores")
        st.caption("A empresa recolhe em nome do fornecedor.")
        tabela([
            ("IRRF", a["irrf_recolher"]),
            ("PIS/COFINS/CSLL", a["csrf_recolher"]),
            ("ISS", a["iss_retido_recolher"]),
            ("INSS", a["inss_recolher"]),
        ])
        st.subheader("Reforma Tributária (teste 2026)")
        tabela([
            ("CBS destacada nas saídas", a["cbs_saidas"]),
            ("IBS destacado nas saídas", a["ibs_saidas"]),
            ("CBS destacada nas entradas", a["cbs_entradas"]),
            ("IBS destacado nas entradas", a["ibs_entradas"]),
        ])
        st.caption(
            "Em 2026 a CBS (0,9%) e o IBS (0,1%) são destacados em caráter de teste: o valor é compensável "
            "com PIS/COFINS e o recolhimento é dispensado para quem cumpre as obrigações acessórias. "
            "Por isso aparecem aqui, mas não geram lançamento contábil."
        )
