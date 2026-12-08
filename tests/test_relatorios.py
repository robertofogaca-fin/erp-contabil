from datetime import date
from decimal import Decimal

import pytest

from erp import relatorios as R
from erp.lancamentos import ItemPartida, criar_lancamento


@pytest.fixture
def movimento(s, plano, admin):
    def lanc(d, cod_d, cod_c, valor, hist):
        criar_lancamento(
            s, d, hist,
            [ItemPartida(plano[cod_d].id, debito=valor), ItemPartida(plano[cod_c].id, credito=valor)],
            admin.id,
        )

    lanc(date(2026, 1, 2), "1.1.2.00.00", "6.1.1.00.00", 100_000, "Integralização de capital")
    lanc(date(2026, 1, 10), "1.1.2.00.00", "7.1.7.00.00", 30_000, "Tarifas de serviços")
    lanc(date(2026, 1, 20), "8.1.7.10.00", "1.1.2.00.00", 12_000, "Folha de pagamento")
    lanc(date(2026, 1, 31), "8.9.4.00.00", "4.9.3.00.00", 6_000, "Provisão IRPJ/CSLL")
    lanc(date(2026, 2, 5), "1.1.2.00.00", "7.1.7.00.00", 5_000, "Tarifas de fevereiro")
    s.commit()
    return plano


def test_balancete_fecha_e_totaliza_sinteticas(s, movimento):
    bal = R.balancete(s, date(2026, 1, 1), date(2026, 1, 31))
    deb, cred = R.totais_balancete(bal)
    assert deb == cred == Decimal("148000.00")
    linha = bal.set_index("codigo")
    assert linha.loc["1.1.2.00.00", "saldo_atual"] == Decimal("118000.00")
    # sintética soma as analíticas
    assert linha.loc["1.1.0.00.00", "saldo_atual"] == Decimal("118000.00")
    assert linha.loc["1.0.0.00.00", "saldo_atual"] == Decimal("118000.00")
    # soma dos saldos das analíticas é zero (partidas dobradas)
    assert bal[bal["analitica"]]["saldo_atual"].sum() == 0


def test_balancete_saldo_anterior(s, movimento):
    bal = R.balancete(s, date(2026, 2, 1), date(2026, 2, 28)).set_index("codigo")
    assert bal.loc["1.1.2.00.00", "saldo_anterior"] == Decimal("118000.00")
    assert bal.loc["1.1.2.00.00", "debitos"] == Decimal("5000.00")
    assert bal.loc["1.1.2.00.00", "saldo_atual"] == Decimal("123000.00")


def test_razao_saldo_acumulado(s, movimento):
    ant, df = R.razao(s, movimento["1.1.2.00.00"].id, date(2026, 1, 5), date(2026, 1, 31))
    assert ant == Decimal("100000.00")
    assert list(df["saldo"]) == [Decimal("130000.00"), Decimal("118000.00")]


def test_dre(s, movimento):
    d = R.dre(s, date(2026, 1, 1), date(2026, 1, 31)).set_index("descricao")["valor"]
    assert d["Receitas operacionais"] == Decimal("30000.00")
    assert d["(-) Despesas operacionais"] == Decimal("-12000.00")
    assert d["Resultado antes de IRPJ e CSLL"] == Decimal("18000.00")
    assert d["Lucro/prejuízo líquido"] == Decimal("12000.00")


def test_balanco_fecha(s, movimento):
    b = R.balanco(s, date(2026, 1, 31))
    assert b["total_ativo"] == Decimal("118000.00")
    assert b["total_passivo"] == Decimal("6000.00")
    assert b["resultado_periodo"] == Decimal("12000.00")
    assert b["total_pl"] == Decimal("112000.00")
    assert b["diferenca"] == 0
