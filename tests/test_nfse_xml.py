from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from erp import fiscal, nfse_xml, parceiros

D = Decimal
EXEMPLO = (Path(__file__).resolve().parents[1] / "exemplos" / "nfse_exemplo.xml").read_bytes()


def test_le_o_exemplo():
    n = nfse_xml.ler(EXEMPLO)
    assert (n.numero, n.emissao) == ("4521", date(2026, 12, 1))
    assert n.prestador_documento == "11222333000181"
    assert n.codigo_servico == "17.19"
    c = n.calculo()
    assert c.valor_bruto == D("12000.00")
    assert (c.irrf, c.iss_retido, c.inss_retido) == (D("180.00"), D("600.00"), D("0.00"))
    # vRetCSLL = 558 separado em PIS 0,65 / COFINS 3 / CSLL 1
    assert (c.pis_retido, c.cofins_retido, c.csll_retido) == (D("78.00"), D("360.00"), D("120.00"))
    assert c.valor_liquido == n.valor_liquido_xml == D("10662.00")
    assert (c.cbs, c.ibs) == (D("108.00"), D("12.00"))
    assert n.avisos == []


def test_importa_e_gera_contas_a_pagar(s, plano, admin):
    n = nfse_xml.ler(EXEMPLO)
    forn, criado = parceiros.garantir(s, n.prestador_documento, n.prestador_nome, fornecedor=True, usuario_id=admin.id)
    assert criado
    doc = fiscal.registrar_entrada(
        s, forn.id, n.numero, "1", n.emissao, date(2026, 12, 15), n.descricao,
        plano["8.1.7.20.00"].id, n.calculo(), admin.id, n.codigo_servico,
    )
    assert doc.valor_liquido == D("10662.00")
    assert fiscal.titulos(s, "pagar")[0].valor == D("10662.00")
    # a mesma nota não entra duas vezes
    with pytest.raises(ValueError, match="já foi registrada"):
        fiscal.registrar_entrada(
            s, forn.id, n.numero, "1", n.emissao, date(2026, 12, 15), n.descricao,
            plano["8.1.7.20.00"].id, n.calculo(), admin.id,
        )


def test_cliente_existente_vira_tambem_fornecedor(s, plano, admin):
    p = parceiros.criar_parceiro(s, "11.222.333/0001-81", "Já cadastrado", False, True, admin.id)
    q, criado = parceiros.garantir(s, "11222333000181", "Outro nome", fornecedor=True)
    assert q.id == p.id and not criado and q.fornecedor and q.cliente


def test_prefixo_de_namespace_e_sem_ibscbs():
    xml = EXEMPLO.decode().replace("<NFSe xmlns=", "<n:NFSe xmlns:n=").replace("</NFSe>", "</n:NFSe>")
    xml = xml.replace("<IBSCBS>", "<!--").replace("</IBSCBS>", "-->")
    # elementos sem prefixo ficam fora do namespace: a leitura por nome local continua funcionando
    n = nfse_xml.ler(xml)
    assert n.valor_servico == D("12000.00") and n.cbs == 0


def test_iss_nao_retido_e_aviso_de_liquido():
    xml = EXEMPLO.decode().replace("<tpRetISSQN>2</tpRetISSQN>", "<tpRetISSQN>1</tpRetISSQN>")
    n = nfse_xml.ler(xml)
    assert not n.iss_retido and n.calculo().iss_retido == 0
    assert any("difere do vLiq" in a for a in n.avisos)


@pytest.mark.parametrize(
    "xml, msg",
    [
        (b"isso nao e xml", "XML válido"),
        (b"<nota><numero>1</numero></nota>", "infNFSe"),
        (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><x>&b;</x>', "XML válido"),
    ],
)
def test_arquivos_invalidos(xml, msg):
    with pytest.raises(ValueError, match=msg):
        nfse_xml.ler(xml)
