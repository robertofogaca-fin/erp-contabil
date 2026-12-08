from datetime import date
from decimal import Decimal

import pytest

from erp import lancamentos as L
from erp.lancamentos import ItemPartida


def lanc(s, plano, admin, d, cod_d, cod_c, valor, hist="teste"):
    return L.criar_lancamento(
        s, d, hist,
        [ItemPartida(plano[cod_d].id, debito=valor), ItemPartida(plano[cod_c].id, credito=valor)],
        admin.id,
    )


def test_lancamento_balanceado(s, plano, admin):
    l1 = lanc(s, plano, admin, date(2026, 1, 5), "1.1.2.00.00", "6.1.1.00.00", "1000")
    assert len(l1.partidas) == 2
    assert sum(p.debito for p in l1.partidas) == Decimal("1000.00")


def test_rejeita_desbalanceado(s, plano, admin):
    with pytest.raises(ValueError, match="desbalanceado"):
        L.criar_lancamento(
            s, date(2026, 1, 5), "x",
            [ItemPartida(plano["1.1.2.00.00"].id, debito=100), ItemPartida(plano["6.1.1.00.00"].id, credito=99.99)],
            admin.id,
        )


def test_arredonda_centavos_antes_de_comparar(s, plano, admin):
    l1 = L.criar_lancamento(
        s, date(2026, 1, 5), "três partidas",
        [
            ItemPartida(plano["8.1.7.20.00"].id, debito="0.1"),
            ItemPartida(plano["8.1.9.00.00"].id, debito="0.2"),
            ItemPartida(plano["1.1.2.00.00"].id, credito="0.3"),
        ],
        admin.id,
    )
    assert len(l1.partidas) == 3


def test_rejeita_conta_sintetica(s, plano, admin):
    with pytest.raises(ValueError, match="sintética"):
        lanc(s, plano, admin, date(2026, 1, 5), "1.1.0.00.00", "6.1.1.00.00", 10)


def test_rejeita_debito_e_credito_na_mesma_partida(s, plano, admin):
    with pytest.raises(ValueError, match="OU"):
        L.criar_lancamento(
            s, date(2026, 1, 5), "x",
            [ItemPartida(plano["1.1.2.00.00"].id, debito=10, credito=10), ItemPartida(plano["6.1.1.00.00"].id, credito=0)],
            admin.id,
        )


def test_ignora_linhas_em_branco_e_exige_duas_partidas(s, plano, admin):
    with pytest.raises(ValueError, match="duas partidas"):
        L.criar_lancamento(
            s, date(2026, 1, 5), "x",
            [ItemPartida(plano["1.1.2.00.00"].id, debito=0), ItemPartida(plano["6.1.1.00.00"].id, credito="")],
            admin.id,
        )


def test_estorno_inverte_partidas_e_nao_repete(s, plano, admin):
    l1 = lanc(s, plano, admin, date(2026, 1, 5), "1.1.2.00.00", "6.1.1.00.00", 500)
    est = L.estornar(s, l1.id, date(2026, 1, 6), admin.id, "valor errado")
    assert est.estorno_de == l1.id
    por_conta = {p.conta_id: (p.debito, p.credito) for p in est.partidas}
    assert por_conta[plano["1.1.2.00.00"].id] == (Decimal("0.00"), Decimal("500.00"))
    with pytest.raises(ValueError, match="já foi estornado"):
        L.estornar(s, l1.id, date(2026, 1, 7), admin.id, "de novo")
    with pytest.raises(ValueError, match="estorno"):
        L.estornar(s, est.id, date(2026, 1, 7), admin.id, "estorno do estorno")


def test_periodo_fechado_bloqueia(s, plano, admin):
    lanc(s, plano, admin, date(2026, 1, 5), "1.1.2.00.00", "6.1.1.00.00", 100)
    L.fechar_periodo(s, date(2026, 1, 31), admin.id)
    with pytest.raises(ValueError, match="fechado"):
        lanc(s, plano, admin, date(2026, 1, 31), "1.1.2.00.00", "6.1.1.00.00", 100)
    lanc(s, plano, admin, date(2026, 2, 1), "1.1.2.00.00", "6.1.1.00.00", 100)
    with pytest.raises(ValueError, match="já está fechado"):
        L.fechar_periodo(s, date(2026, 1, 15), admin.id)
