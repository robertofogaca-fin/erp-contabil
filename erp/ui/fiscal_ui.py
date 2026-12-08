"""Telas do módulo fiscal: parceiros, NF de entrada, faturamento, contas a pagar/receber e tributos."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pandas as pd
import streamlit as st

from sqlalchemy import select

from erp import auth, contas, fiscal, nfse_xml, parceiros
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
    abas = st.tabs(["Consultar"] + (["Registrar NF", "Importar XML"] if auth.pode(u, "lancar") else []))
    with abas[0]:
        _consultar_documentos("entrada", u)
    if len(abas) > 1:
        with abas[1]:
            _registrar_entrada(u)
        with abas[2]:
            _importar_xml(u)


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


def _importar_xml(u) -> None:
    st.caption(
        "Envie o XML de uma NFS-e de padrão nacional recebida. O ERP lê prestador, número, valores, "
        "retenções e CBS/IBS da própria nota; você confere, escolhe a conta e o vencimento e grava."
    )
    v = st.session_state.setdefault("xml_v", 0)
    arq = st.file_uploader("XML da NFS-e", type=["xml"], key=f"xml_arq_{v}")
    if msg := st.session_state.pop("msg_xml", None):
        st.success(msg)
    if arq is None:
        return
    try:
        nota = nfse_xml.ler(arq.getvalue())
        calc = nota.calculo()
    except ValueError as e:
        st.error(str(e))
        return

    with db() as s:
        existente = s.scalar(select(Parceiro).where(Parceiro.documento == nota.prestador_documento))
        despesas = [c for c in contas.listar(s, so_analiticas=True) if c.codigo.startswith("8")]
        nome_existente = existente.nome if existente else None

    st.markdown(
        f"**NFS-e nº {nota.numero}** · emitida em {nota.emissao:%d/%m/%Y}  \n"
        f"Prestador: **{nota.prestador_nome or '(sem nome)'}** · {parceiros.formatar_documento(nota.prestador_documento)}  \n"
        f"Tomador: {nota.tomador_nome or '—'} · {parceiros.formatar_documento(nota.tomador_documento) or '—'}  \n"
        f"Serviço: {nota.descricao or '—'}" + (f" · item LC 116 {nota.codigo_servico}" if nota.codigo_servico else "")
    )
    linhas = [
        ("Valor do serviço", calc.valor_bruto),
        ("(-) IRRF retido", -calc.irrf),
        ("(-) PIS retido", -calc.pis_retido),
        ("(-) COFINS retida", -calc.cofins_retido),
        ("(-) CSLL retida", -calc.csll_retido),
        ("(-) ISS retido", -calc.iss_retido),
        ("(-) INSS retido", -calc.inss_retido),
        ("Valor líquido a pagar", calc.valor_liquido),
        ("CBS destacada (informativa)", calc.cbs),
        ("IBS destacado (informativo)", calc.ibs),
    ]
    tabela = pd.DataFrame([(d, brl(x)) for d, x in linhas if x != 0 or "líquido" in d], columns=["", "R$"])
    st.dataframe(tabela, hide_index=True, use_container_width=True, height=35 * (len(tabela) + 1) + 3)
    if calc.csll_retido:
        st.caption("A NFS-e traz PIS, COFINS e CSLL retidos somados (vRetCSLL); a divisão usa 0,65% / 3% / 1%.")
    for aviso in nota.avisos:
        st.warning(aviso)

    if existente:
        st.caption(f"Fornecedor já cadastrado: {nome_existente}.")
    else:
        st.info("Prestador ainda não cadastrado: ele será incluído como fornecedor ao gravar.")
    c1, c2 = st.columns([2, 1])
    conta = c1.selectbox("Conta de despesa", despesas, format_func=_rotulo_conta, key=f"xml_conta_{v}")
    venc = c2.date_input("Vencimento", nota.emissao + timedelta(days=30), format="DD/MM/YYYY", key=f"xml_venc_{v}")
    descricao = st.text_input("Descrição", nota.descricao or f"NFS-e {nota.numero}", key=f"xml_desc_{v}")

    if st.button("Registrar NF e gerar contas a pagar", type="primary", key=f"xml_ok_{v}"):
        try:
            with db() as s:
                forn, _ = parceiros.garantir(
                    s, nota.prestador_documento, nota.prestador_nome, fornecedor=True, usuario_id=u.id
                )
                doc = fiscal.registrar_entrada(
                    s, forn.id, nota.numero, "1", nota.emissao, venc, descricao, conta.id, calc, u.id,
                    nota.codigo_servico,
                )
                msg = f"NFS-e {doc.numero} importada: título a pagar de R$ {brl(doc.valor_liquido)} gerado."
            st.session_state["xml_v"] = v + 1
            st.session_state["msg_xml"] = msg
            st.rerun()
        except ValueError as e:
            st.error(str(e))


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
    pagar = tipo == "pagar"
    st.title("Contas a pagar" if pagar else "Contas a receber")
    hoje = date.today()
    quem = "Fornecedor" if pagar else "Cliente"
    so_abertos = st.toggle("Só em aberto", value=True, key=f"abertos_{tipo}")
    with db() as s:
        lista = fiscal.titulos(s, tipo, so_abertos)
        bancos = [c for c in contas.listar(s, so_analiticas=True) if c.codigo.startswith("1.1")]
        linhas = [
            {
                "id": t.id,
                "Vencimento": t.vencimento,
                quem: t.parceiro.nome,
                "Documento": f"{t.documento.numero}/{t.documento.serie}",
                "Valor": float(t.valor),
                "Baixado": float(t.valor_baixado),
                "Saldo": float(t.saldo if not t.cancelado else 0),
                "Situação": t.situacao(hoje),
                "Quitado em": t.data_baixa.strftime("%d/%m/%Y") if t.data_baixa else "",
            }
            for t in lista
        ]
        historico = [
            {
                "baixa_id": b.id,
                "Data": b.data.strftime("%d/%m/%Y"),
                "Documento": f"{t.documento.numero}/{t.documento.serie}",
                quem: t.parceiro.nome,
                "Principal": float(b.principal),
                "Juros": float(b.juros),
                "Multa": float(b.multa),
                "Desconto": float(b.desconto),
                "Caixa": float(b.valor_caixa),
                "Situação": "estornada" if b.estornada else "",
            }
            for t in lista
            for b in t.baixas
        ]
    if msg := st.session_state.pop(f"msg_baixa_{tipo}", None):
        st.success(msg)
    if not linhas:
        st.info("Nenhum título.")
        return
    df = pd.DataFrame(linhas)
    abertos = df[df["Situação"].isin(["a vencer", "vencido", "parcial"])]
    c1, c2, c3 = st.columns(3)
    c1.metric("Saldo em aberto", f"R$ {brl(abertos['Saldo'].sum())}")
    c2.metric("Vencido", f"R$ {brl(abertos[abertos['Situação'] == 'vencido']['Saldo'].sum())}")
    em_7 = abertos[(abertos["Vencimento"] >= hoje) & (abertos["Vencimento"] <= hoje + timedelta(days=7))]
    c3.metric("Vence em 7 dias", f"R$ {brl(em_7['Saldo'].sum())}")

    mostrar = df.drop(columns="id").assign(Vencimento=df["Vencimento"].map(lambda d: d.strftime("%d/%m/%Y")))
    dinheiro = {c: st.column_config.NumberColumn(format="%.2f") for c in ("Valor", "Baixado", "Saldo")}
    st.dataframe(mostrar, hide_index=True, use_container_width=True, column_config=dinheiro)
    st.download_button("Baixar CSV", _csv(mostrar), f"contas_a_{tipo}.csv", "text/csv", key=f"csv_tit_{tipo}")

    if auth.pode(u, "lancar") and not abertos.empty:
        _form_baixa(tipo, u, abertos, bancos, quem)
    if historico:
        _historico_baixas(tipo, u, historico)


def _form_baixa(tipo: str, u, abertos: pd.DataFrame, bancos: list, quem: str) -> None:
    pagar = tipo == "pagar"
    st.subheader("Registrar pagamento" if pagar else "Registrar recebimento")
    rotulos = {
        f"{r['Documento']} · {r[quem]} · saldo R$ {brl(r['Saldo'])}": (r["id"], r["Saldo"])
        for _, r in abertos.iterrows()
    }
    alvo = st.selectbox("Título", list(rotulos), key=f"baixa_tit_{tipo}")
    tid, saldo_tit = rotulos[alvo]
    c1, c2 = st.columns(2)
    data_b = c1.date_input("Data", date.today(), format="DD/MM/YYYY", key=f"baixa_data_{tipo}")
    padrao = next((i for i, c in enumerate(bancos) if c.codigo == fiscal.CONTAS["banco"]), 0)
    banco = c2.selectbox("Conta", bancos, index=padrao, format_func=_rotulo_conta, key=f"baixa_banco_{tipo}")
    c3, c4, c5, c6 = st.columns(4)
    principal = c3.number_input("Valor quitado", 0.0, float(saldo_tit), float(saldo_tit), 0.01, format="%.2f",
                                key=f"baixa_princ_{tipo}_{tid}_{saldo_tit}",
                                help="Quanto do título fica quitado. Menor que o saldo = baixa parcial.")
    juros = c4.number_input("Juros", 0.0, value=0.0, step=0.01, format="%.2f", key=f"baixa_juros_{tipo}_{tid}_{saldo_tit}")
    multa = c5.number_input("Multa", 0.0, value=0.0, step=0.01, format="%.2f", key=f"baixa_multa_{tipo}_{tid}_{saldo_tit}")
    desconto = c6.number_input("Desconto", 0.0, value=0.0, step=0.01, format="%.2f", key=f"baixa_desc_{tipo}_{tid}_{saldo_tit}")
    caixa = Decimal(str(principal)) + Decimal(str(juros)) + Decimal(str(multa)) - Decimal(str(desconto))
    restante = Decimal(str(saldo_tit)) - Decimal(str(principal))
    st.caption(
        f"{'Sai do' if pagar else 'Entra no'} caixa: **R$ {brl(caixa)}**"
        + (f" · fica em aberto: R$ {brl(restante)}" if restante > 0 else " · quita o título")
    )
    if st.button("Pagar" if pagar else "Receber", type="primary", key=f"baixa_ok_{tipo}"):
        try:
            with db() as s:
                fiscal.baixar_titulo(s, tid, data_b, banco.id, u.id, principal, juros, multa, desconto)
            st.session_state[f"msg_baixa_{tipo}"] = f"Baixa de R$ {brl(caixa)} registrada e contabilizada ({alvo.split(' · ')[0]})."
            st.rerun()
        except ValueError as e:
            st.error(str(e))


def _historico_baixas(tipo: str, u, historico: list[dict]) -> None:
    st.subheader("Baixas registradas")
    h = pd.DataFrame(historico)
    dinheiro = {c: st.column_config.NumberColumn(format="%.2f") for c in ("Principal", "Juros", "Multa", "Desconto", "Caixa")}
    st.dataframe(h.drop(columns="baixa_id"), hide_index=True, use_container_width=True, column_config=dinheiro)
    validas = h[h["Situação"] != "estornada"]
    if not auth.pode(u, "estornar") or validas.empty:
        return
    with st.expander("Estornar uma baixa"):
        opcoes = {f"{r['Data']} · {r['Documento']} · R$ {brl(r['Caixa'])}": r["baixa_id"] for _, r in validas.iterrows()}
        with st.form(f"estorno_baixa_{tipo}", clear_on_submit=True):
            alvo = st.selectbox("Baixa", list(opcoes))
            data_e = st.date_input("Data do estorno", date.today(), format="DD/MM/YYYY")
            motivo = st.text_input("Motivo")
            ok = st.form_submit_button("Estornar baixa")
        if ok:
            try:
                with db() as s:
                    fiscal.estornar_baixa(s, opcoes[alvo], data_e, motivo, u.id)
                st.session_state[f"msg_baixa_{tipo}"] = "Baixa estornada: o valor voltou para o saldo do título."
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
