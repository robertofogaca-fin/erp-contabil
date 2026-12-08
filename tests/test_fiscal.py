from datetime import date
from decimal import Decimal

import pytest

from erp import fiscal, parceiros
from erp import relatorios as R
from erp.fiscal import Retencoes
from erp.models import Lancamento

D = Decimal
CNPJ_FORNECEDOR = "11.222.333/0001-81"  # CNPJ de exemplo com dígitos válidos
CNPJ_CLIENTE = "11.444.777/0001-61"


@pytest.fixture
def fornecedor(s, plano, admin):
    return parceiros.criar_parceiro(s, CNPJ_FORNECEDOR, "Consultoria Exemplo Ltda", True, False, admin.id)


@pytest.fixture
def cliente(s, plano, admin):
    return parceiros.criar_parceiro(s, CNPJ_CLIENTE, "Cliente Exemplo S.A.", False, True, admin.id)


def saldo(s, plano, codigo, ate=date(2026, 12, 31)):
    bal = R.balancete(s, date(1900, 1, 1), ate).set_index("codigo")
    return bal.loc[codigo, "saldo_atual"] if codigo in bal.index else D("0")


# ----------------------------------------------------------------- parceiros
def test_validacao_cnpj_cpf():
    assert parceiros.cnpj_valido(CNPJ_FORNECEDOR)
    assert not parceiros.cnpj_valido("11.222.333/0001-80")
    assert not parceiros.cnpj_valido("11111111111111")
    assert parceiros.cpf_valido("529.982.247-25")
    assert not parceiros.cpf_valido("529.982.247-26")
    # CNPJ alfanumérico (exemplo divulgado pela Receita Federal)
    assert parceiros.cnpj_valido("12.ABC.345/01DE-35")
    assert parceiros.cnpj_valido("12abc34501de35")
    assert not parceiros.cnpj_valido("12.ABC.345/01DE-36")
    assert parceiros.formatar_documento("12ABC34501DE35") == "12.ABC.345/01DE-35"


def test_parceiro_duplicado_e_invalido(s, fornecedor, admin):
    with pytest.raises(ValueError, match="Já existe"):
        parceiros.criar_parceiro(s, CNPJ_FORNECEDOR, "Outro", True, False)
    with pytest.raises(ValueError, match="inválido"):
        parceiros.criar_parceiro(s, "12.345.678/0001-00", "X", True, False)
    with pytest.raises(ValueError, match="Marque"):
        parceiros.criar_parceiro(s, "529.982.247-25", "Pessoa", False, False)


# ----------------------------------------------------------------- cálculo
def test_calculo_entrada_com_todas_as_retencoes():
    c = fiscal.calcular("entrada", 10_000, Retencoes(irrf=True, csrf=True, iss=True, inss=True))
    assert c.irrf == D("150.00")
    assert (c.pis_retido, c.cofins_retido, c.csll_retido) == (D("65.00"), D("300.00"), D("100.00"))
    assert c.iss_retido == D("500.00")
    assert c.inss_retido == D("1100.00")
    assert c.valor_liquido == D("10000.00") - D("2215.00")
    assert c.pis == c.cofins == c.iss == 0  # tributos próprios só na saída
    assert (c.cbs, c.ibs) == (D("90.00"), D("10.00"))


def test_calculo_saida_lucro_real():
    c = fiscal.calcular("saida", 20_000, Retencoes())
    assert (c.pis, c.cofins, c.iss) == (D("330.00"), D("1520.00"), D("1000.00"))
    assert c.valor_liquido == D("20000.00")
    assert (c.cbs, c.ibs) == (D("180.00"), D("20.00"))


def test_dispensa_de_retencao_ate_dez_reais():
    c = fiscal.calcular("entrada", 500, Retencoes(irrf=True, csrf=True))
    # IRRF 7,50 e CSRF 23,25: só o primeiro fica dispensado
    assert c.irrf == 0
    assert c.pis_retido + c.cofins_retido + c.csll_retido == D("23.25")
    assert any("IRRF" in a for a in c.avisos)


def test_aliquota_iss_editavel():
    c = fiscal.calcular("saida", 1_000, Retencoes(), fiscal.Aliquotas(iss=D("2")))
    assert c.iss == D("20.00")


# ----------------------------------------------------------------- entrada -> contas a pagar
def test_entrada_contabiliza_e_gera_titulo(s, plano, admin, fornecedor):
    calc = fiscal.calcular("entrada", 10_000, Retencoes(irrf=True, csrf=True, iss=True))
    doc = fiscal.registrar_entrada(
        s, fornecedor.id, "1234", "1", date(2026, 3, 2), date(2026, 3, 20),
        "Consultoria tributária", plano["8.1.7.20.00"].id, calc, admin.id,
    )
    assert doc.valor_liquido == D("8885.00")
    assert saldo(s, plano, "8.1.7.20.00") == D("10000.00")
    assert saldo(s, plano, "4.9.5.00.00") == D("-8885.00")
    assert saldo(s, plano, "4.9.6.10.00") == D("-150.00")
    assert saldo(s, plano, "4.9.6.20.00") == D("-465.00")
    assert saldo(s, plano, "4.9.6.30.00") == D("-500.00")

    [tit] = fiscal.titulos(s, "pagar")
    assert (tit.valor, tit.situacao(date(2026, 3, 10))) == (D("8885.00"), "a vencer")
    assert tit.situacao(date(2026, 3, 21)) == "vencido"

    fiscal.baixar_titulo(s, tit.id, date(2026, 3, 20), plano["1.1.2.00.00"].id, admin.id)
    assert tit.situacao(date(2026, 4, 1)) == "pago"
    assert saldo(s, plano, "4.9.5.00.00") == 0
    assert saldo(s, plano, "1.1.2.00.00") == D("-8885.00")
    with pytest.raises(ValueError, match="já baixado"):
        fiscal.baixar_titulo(s, tit.id, date(2026, 3, 21), plano["1.1.2.00.00"].id, admin.id)


def test_entrada_duplicada_e_conta_errada(s, plano, admin, fornecedor):
    calc = fiscal.calcular("entrada", 1_000, Retencoes())
    args = (fornecedor.id, "77", "1", date(2026, 3, 2), date(2026, 3, 20), "x")
    with pytest.raises(ValueError, match="despesa"):
        fiscal.registrar_entrada(s, *args, plano["1.1.2.00.00"].id, calc, admin.id)
    fiscal.registrar_entrada(s, *args, plano["8.1.9.00.00"].id, calc, admin.id)
    with pytest.raises(ValueError, match="já foi registrada"):
        fiscal.registrar_entrada(s, *args, plano["8.1.9.00.00"].id, calc, admin.id)


def test_cliente_nao_serve_como_fornecedor(s, plano, admin, cliente):
    calc = fiscal.calcular("entrada", 1_000, Retencoes())
    with pytest.raises(ValueError, match="fornecedor"):
        fiscal.registrar_entrada(
            s, cliente.id, "1", "1", date(2026, 3, 2), date(2026, 3, 2), "x", plano["8.1.9.00.00"].id, calc, admin.id
        )


# ----------------------------------------------------------------- faturamento -> contas a receber
def test_faturamento_numera_contabiliza_e_recebe(s, plano, admin, cliente):
    calc = fiscal.calcular("saida", 20_000, Retencoes(irrf=True, csrf=True, iss=True))
    f1 = fiscal.emitir_fatura(s, cliente.id, date(2026, 4, 1), date(2026, 4, 30), "Assessoria contábil", calc, admin.id)
    f2 = fiscal.emitir_fatura(s, cliente.id, date(2026, 4, 2), date(2026, 5, 2), "Assessoria contábil", calc, admin.id)
    assert (f1.numero, f2.numero) == ("1", "2")

    # 20.000 - IRRF 300 - CSRF 930 - ISS 1.000 = 17.770
    assert f1.valor_liquido == D("17770.00")
    assert saldo(s, plano, "7.1.7.00.00") == D("-40000.00")
    assert saldo(s, plano, "1.8.1.00.00") == D("35540.00")
    assert saldo(s, plano, "1.8.6.10.00") == D("600.00")
    assert saldo(s, plano, "1.8.6.20.00") == D("1860.00")
    assert saldo(s, plano, "4.9.7.10.00") == D("-660.00")
    assert saldo(s, plano, "4.9.7.20.00") == D("-3040.00")
    # ISS retido pelo cliente: nada a recolher pela empresa
    assert saldo(s, plano, "4.9.7.30.00") == 0
    assert saldo(s, plano, "8.1.5.30.00") == D("2000.00")

    t1 = [t for t in fiscal.titulos(s, "receber") if t.documento_id == f1.id][0]
    fiscal.baixar_titulo(s, t1.id, date(2026, 4, 30), plano["1.1.2.00.00"].id, admin.id)
    assert t1.situacao(date(2026, 5, 1)) == "recebido"
    assert saldo(s, plano, "1.1.2.00.00") == D("17770.00")

    # o balanço continua fechando
    assert R.balanco(s, date(2026, 12, 31))["diferenca"] == 0


def test_series_tem_numeracao_propria(s, plano, admin, cliente):
    calc = fiscal.calcular("saida", 1_000, Retencoes())
    a = fiscal.emitir_fatura(s, cliente.id, date(2026, 4, 1), date(2026, 4, 1), "x", calc, admin.id, serie="1")
    b = fiscal.emitir_fatura(s, cliente.id, date(2026, 4, 1), date(2026, 4, 1), "x", calc, admin.id, serie="A")
    assert (a.numero, b.numero) == ("1", "1")


def test_cancelamento_estorna_e_bloqueia_se_baixado(s, plano, admin, cliente):
    calc = fiscal.calcular("saida", 5_000, Retencoes())
    f = fiscal.emitir_fatura(s, cliente.id, date(2026, 4, 1), date(2026, 4, 30), "x", calc, admin.id)
    fiscal.cancelar_documento(s, f.id, date(2026, 4, 2), "emitida em duplicidade", admin.id)
    assert f.cancelado
    assert saldo(s, plano, "1.8.1.00.00") == 0
    assert saldo(s, plano, "7.1.7.00.00") == 0
    assert s.query(Lancamento).filter(Lancamento.estorno_de == f.lancamento_id).count() == 1
    [t] = fiscal.titulos(s, "receber")
    assert t.situacao(date(2026, 4, 3)) == "cancelado"
    with pytest.raises(ValueError, match="cancelado"):
        fiscal.baixar_titulo(s, t.id, date(2026, 4, 5), plano["1.1.2.00.00"].id, admin.id)

    g = fiscal.emitir_fatura(s, cliente.id, date(2026, 4, 1), date(2026, 4, 30), "y", calc, admin.id)
    tg = [t for t in fiscal.titulos(s, "receber") if t.documento_id == g.id][0]
    fiscal.baixar_titulo(s, tg.id, date(2026, 4, 10), plano["1.1.2.00.00"].id, admin.id)
    with pytest.raises(ValueError, match="tem baixa"):
        fiscal.cancelar_documento(s, g.id, date(2026, 4, 11), "x", admin.id)


def test_apuracao(s, plano, admin, fornecedor, cliente):
    fiscal.registrar_entrada(
        s, fornecedor.id, "9", "1", date(2026, 5, 3), date(2026, 5, 20), "serviço",
        plano["8.1.9.00.00"].id, fiscal.calcular("entrada", 10_000, Retencoes(irrf=True, csrf=True)), admin.id,
    )
    fiscal.emitir_fatura(
        s, cliente.id, date(2026, 5, 4), date(2026, 5, 30), "serviço",
        fiscal.calcular("saida", 30_000, Retencoes()), admin.id,
    )
    a = fiscal.apuracao(s, date(2026, 5, 1), date(2026, 5, 31))
    assert a["irrf_recolher"] == D("150.00")
    assert a["csrf_recolher"] == D("465.00")
    assert (a["pis"], a["cofins"], a["iss"]) == (D("495.00"), D("2280.00"), D("1500.00"))
    assert (a["cbs_saidas"], a["ibs_saidas"]) == (D("270.00"), D("30.00"))
    assert (a["cbs_entradas"], a["ibs_entradas"]) == (D("90.00"), D("10.00"))


def test_sem_contas_fiscais_avisa(s, admin):
    from erp import contas

    contas.criar_conta(s, "8.0.0.00.00", "DESPESAS", "D", False)
    contas.criar_conta(s, "8.1.0.00.00", "Despesa", "D", True)
    f = parceiros.criar_parceiro(s, CNPJ_FORNECEDOR, "F", True, False)
    conta = s.query(contas.Conta).filter_by(codigo="8.1.0.00.00").one()
    with pytest.raises(ValueError, match="Atualizar plano padrão"):
        fiscal.registrar_entrada(
            s, f.id, "1", "1", date(2026, 1, 1), date(2026, 1, 1), "x", conta.id,
            fiscal.calcular("entrada", 100, Retencoes()), admin.id,
        )


# ----------------------------------------------------------------- baixas parciais, encargos e descontos (v0.3)
@pytest.fixture
def titulo_pagar(s, plano, admin, fornecedor):
    fiscal.registrar_entrada(
        s, fornecedor.id, "500", "1", date(2026, 6, 1), date(2026, 6, 30), "serviço",
        plano["8.1.9.00.00"].id, fiscal.calcular("entrada", 1_000, Retencoes()), admin.id,
    )
    return fiscal.titulos(s, "pagar")[0]


@pytest.fixture
def titulo_receber(s, plano, admin, cliente):
    fiscal.emitir_fatura(
        s, cliente.id, date(2026, 6, 1), date(2026, 6, 30), "serviço",
        fiscal.calcular("saida", 1_000, Retencoes()), admin.id,
    )
    return fiscal.titulos(s, "receber")[0]


def test_baixa_parcial_e_quitacao(s, plano, admin, titulo_pagar):
    banco = plano["1.1.2.00.00"].id
    fiscal.baixar_titulo(s, titulo_pagar.id, date(2026, 6, 10), banco, admin.id, principal=400)
    assert titulo_pagar.saldo == D("600.00")
    assert titulo_pagar.situacao(date(2026, 6, 15)) == "parcial"
    assert titulo_pagar.situacao(date(2026, 7, 1)) == "vencido"
    assert titulo_pagar.data_baixa is None
    assert fiscal.titulos(s, "pagar", so_abertos=True)  # continua em aberto

    with pytest.raises(ValueError, match="maior que o saldo"):
        fiscal.baixar_titulo(s, titulo_pagar.id, date(2026, 6, 20), banco, admin.id, principal=601)
    fiscal.baixar_titulo(s, titulo_pagar.id, date(2026, 6, 20), banco, admin.id)  # padrão: saldo
    assert titulo_pagar.saldo == 0
    assert titulo_pagar.data_baixa == date(2026, 6, 20)
    assert titulo_pagar.situacao(date(2026, 7, 1)) == "pago"
    assert saldo(s, plano, "4.9.5.00.00") == 0
    assert saldo(s, plano, "1.1.2.00.00") == D("-1000.00")


def test_pagamento_com_juros_multa_e_atraso(s, plano, admin, titulo_pagar):
    b = fiscal.baixar_titulo(
        s, titulo_pagar.id, date(2026, 7, 10), plano["1.1.2.00.00"].id, admin.id, juros="3.30", multa=20
    )
    assert b.valor_caixa == D("1023.30")
    assert saldo(s, plano, "8.1.4.10.00") == D("23.30")
    assert saldo(s, plano, "1.1.2.00.00") == D("-1023.30")
    assert saldo(s, plano, "4.9.5.00.00") == 0


def test_pagamento_com_desconto(s, plano, admin, titulo_pagar):
    b = fiscal.baixar_titulo(s, titulo_pagar.id, date(2026, 6, 5), plano["1.1.2.00.00"].id, admin.id, desconto=50)
    assert b.valor_caixa == D("950.00")
    assert saldo(s, plano, "7.1.8.20.00") == D("-50.00")  # receita de desconto obtido
    assert titulo_pagar.saldo == 0


def test_recebimento_com_juros_e_desconto(s, plano, admin, titulo_receber):
    banco = plano["1.1.2.00.00"].id
    fiscal.baixar_titulo(s, titulo_receber.id, date(2026, 6, 5), banco, admin.id, principal=500, desconto=25)
    fiscal.baixar_titulo(s, titulo_receber.id, date(2026, 7, 5), banco, admin.id, juros=10, multa=10)
    # caixa: (500 - 25) + (500 + 10 + 10) = 995
    assert saldo(s, plano, "1.1.2.00.00") == D("995.00")
    assert saldo(s, plano, "8.1.4.20.00") == D("25.00")
    assert saldo(s, plano, "7.1.8.10.00") == D("-20.00")
    assert saldo(s, plano, "1.8.1.00.00") == 0
    assert titulo_receber.situacao(date(2026, 8, 1)) == "recebido"


def test_validacoes_da_baixa(s, plano, admin, titulo_pagar):
    banco = plano["1.1.2.00.00"].id
    with pytest.raises(ValueError, match="desconto"):
        fiscal.baixar_titulo(s, titulo_pagar.id, date(2026, 6, 5), banco, admin.id, principal=100, desconto=100)
    with pytest.raises(ValueError, match="negativos"):
        fiscal.baixar_titulo(s, titulo_pagar.id, date(2026, 6, 5), banco, admin.id, juros=-1)
    with pytest.raises(ValueError, match="disponibilidades"):
        fiscal.baixar_titulo(s, titulo_pagar.id, date(2026, 6, 5), plano["8.1.9.00.00"].id, admin.id)


def test_estorno_de_baixa_reabre_o_titulo(s, plano, admin, titulo_pagar):
    banco = plano["1.1.2.00.00"].id
    b = fiscal.baixar_titulo(s, titulo_pagar.id, date(2026, 6, 10), banco, admin.id)
    assert titulo_pagar.situacao(date(2026, 6, 11)) == "pago"
    fiscal.estornar_baixa(s, b.id, date(2026, 6, 11), "pagamento devolvido", admin.id)
    s.refresh(titulo_pagar)
    assert titulo_pagar.saldo == D("1000.00")
    assert titulo_pagar.data_baixa is None
    assert saldo(s, plano, "1.1.2.00.00") == 0
    with pytest.raises(ValueError, match="já foi estornada"):
        fiscal.estornar_baixa(s, b.id, date(2026, 6, 12), "de novo", admin.id)
    # sem baixa válida, a nota pode ser cancelada
    fiscal.cancelar_documento(s, titulo_pagar.documento_id, date(2026, 6, 12), "erro", admin.id)


def test_titulo_quitado_na_v02_continua_quitado(s, plano, admin, titulo_pagar):
    # simula um banco da v0.2: data_baixa preenchida e nenhuma linha em "baixas"
    titulo_pagar.data_baixa = date(2026, 6, 10)
    s.flush()
    assert titulo_pagar.saldo == 0
    assert titulo_pagar.situacao(date(2026, 7, 1)) == "pago"
