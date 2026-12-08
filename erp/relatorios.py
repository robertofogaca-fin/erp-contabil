"""Relatórios: balancete, razão, DRE e balanço patrimonial.

Convenção interna: saldo positivo = devedor; negativo = credor.
Nos relatórios para leitura o sinal é convertido conforme o grupo da conta.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from erp.contas import chave, eh_descendente, grupo, nivel
from erp.models import Conta, Lancamento, Partida

ZERO = Decimal("0")
COD_IR_CSLL = "8.9.4"  # chave das despesas de IRPJ/CSLL no plano padrão


def _movimentos(s: Session, inicio: date, fim: date) -> pd.DataFrame:
    """Saldo anterior, débitos e créditos do período por conta analítica."""
    antes = Lancamento.data < inicio
    no_periodo = Lancamento.data >= inicio
    q = (
        select(
            Partida.conta_id,
            func.sum(case((antes, Partida.debito - Partida.credito), else_=0)).label("saldo_anterior"),
            func.sum(case((no_periodo, Partida.debito), else_=0)).label("debitos"),
            func.sum(case((no_periodo, Partida.credito), else_=0)).label("creditos"),
        )
        .join(Lancamento, Lancamento.id == Partida.lancamento_id)
        .where(Lancamento.data <= fim)
        .group_by(Partida.conta_id)
    )
    linhas = s.execute(q).all()
    df = pd.DataFrame(linhas, columns=["conta_id", "saldo_anterior", "debitos", "creditos"])
    for col in ("saldo_anterior", "debitos", "creditos"):
        df[col] = df[col].map(lambda v: Decimal(str(v or 0)).quantize(Decimal("0.01")))
    return df.set_index("conta_id")


def balancete(s: Session, inicio: date, fim: date, incluir_zeradas: bool = False) -> pd.DataFrame:
    """Balancete com contas sintéticas totalizando suas analíticas."""
    contas = list(s.scalars(select(Conta).order_by(Conta.codigo)))
    mov = _movimentos(s, inicio, fim)

    analiticas = {}
    for c in contas:
        if c.analitica:
            if c.id in mov.index:
                r = mov.loc[c.id]
                analiticas[c.codigo] = (r.saldo_anterior, r.debitos, r.creditos)
            else:
                analiticas[c.codigo] = (ZERO, ZERO, ZERO)

    linhas = []
    for c in contas:
        if c.analitica:
            sa, d, cr = analiticas[c.codigo]
        else:
            filhos = [v for cod, v in analiticas.items() if eh_descendente(cod, c.codigo)]
            sa = sum((v[0] for v in filhos), ZERO)
            d = sum((v[1] for v in filhos), ZERO)
            cr = sum((v[2] for v in filhos), ZERO)
        sf = sa + d - cr
        if not incluir_zeradas and sa == 0 and d == 0 and cr == 0:
            continue
        linhas.append(
            {
                "codigo": c.codigo,
                "nome": c.nome,
                "nivel": nivel(c.codigo),
                "analitica": c.analitica,
                "grupo": grupo(c.codigo),
                "saldo_anterior": sa,
                "debitos": d,
                "creditos": cr,
                "saldo_atual": sf,
            }
        )
    return pd.DataFrame(
        linhas,
        columns=["codigo", "nome", "nivel", "analitica", "grupo", "saldo_anterior", "debitos", "creditos", "saldo_atual"],
    )


def totais_balancete(df: pd.DataFrame) -> tuple[Decimal, Decimal]:
    """Total de débitos e créditos do período (só analíticas, para não contar em dobro)."""
    a = df[df["analitica"]]
    return sum(a["debitos"], ZERO), sum(a["creditos"], ZERO)


def razao(s: Session, conta_id: int, inicio: date, fim: date) -> tuple[Decimal, pd.DataFrame]:
    """Razão de uma conta analítica: saldo anterior e movimentos com saldo acumulado."""
    saldo_ant = s.scalar(
        select(func.coalesce(func.sum(Partida.debito - Partida.credito), 0))
        .join(Lancamento, Lancamento.id == Partida.lancamento_id)
        .where(Partida.conta_id == conta_id, Lancamento.data < inicio)
    )
    saldo_ant = Decimal(str(saldo_ant or 0)).quantize(Decimal("0.01"))
    q = (
        select(Lancamento.id, Lancamento.data, Lancamento.historico, Partida.debito, Partida.credito)
        .join(Lancamento, Lancamento.id == Partida.lancamento_id)
        .where(Partida.conta_id == conta_id, Lancamento.data >= inicio, Lancamento.data <= fim)
        .order_by(Lancamento.data, Lancamento.id)
    )
    df = pd.DataFrame(s.execute(q).all(), columns=["lancamento", "data", "historico", "debito", "credito"])
    saldo = saldo_ant
    acumulado = []
    for d, c in zip(df["debito"], df["credito"]):
        saldo = saldo + Decimal(str(d)) - Decimal(str(c))
        acumulado.append(saldo)
    df["saldo"] = acumulado
    return saldo_ant, df


def _saldos_acumulados(s: Session, ate: date, inicio: date | None = None) -> dict[str, Decimal]:
    """Saldo (D-C) por código de conta analítica, no período [inicio, ate]."""
    q = (
        select(Conta.codigo, func.sum(Partida.debito - Partida.credito))
        .join(Partida, Partida.conta_id == Conta.id)
        .join(Lancamento, Lancamento.id == Partida.lancamento_id)
        .where(Lancamento.data <= ate)
        .group_by(Conta.codigo)
    )
    if inicio:
        q = q.where(Lancamento.data >= inicio)
    return {cod: Decimal(str(v or 0)).quantize(Decimal("0.01")) for cod, v in s.execute(q).all()}


def dre(s: Session, inicio: date, fim: date) -> pd.DataFrame:
    """DRE do período. Receitas e despesas aparecem com sinal de leitura (positivos)."""
    saldos = _saldos_acumulados(s, fim, inicio)
    nomes = {c.codigo: c.nome for c in s.scalars(select(Conta))}

    receitas = {c: -v for c, v in saldos.items() if grupo(c) == "Receita" and v != 0}
    despesas = {
        c: v for c, v in saldos.items()
        if grupo(c) == "Despesa" and v != 0 and not chave(c).startswith(COD_IR_CSLL)
    }
    tributos = {c: v for c, v in saldos.items() if chave(c).startswith(COD_IR_CSLL) and v != 0}

    total_rec = sum(receitas.values(), ZERO)
    total_desp = sum(despesas.values(), ZERO)
    antes_ir = total_rec - total_desp
    total_trib = sum(tributos.values(), ZERO)

    linhas = [("Receitas operacionais", total_rec, "total")]
    linhas += [(f"{c}  {nomes[c]}", v, "conta") for c, v in sorted(receitas.items())]
    linhas.append(("(-) Despesas operacionais", -total_desp, "total"))
    linhas += [(f"{c}  {nomes[c]}", -v, "conta") for c, v in sorted(despesas.items())]
    linhas.append(("Resultado antes de IRPJ e CSLL", antes_ir, "subtotal"))
    linhas.append(("(-) IRPJ e CSLL", -total_trib, "total"))
    linhas.append(("Lucro/prejuízo líquido", antes_ir - total_trib, "resultado"))
    return pd.DataFrame(linhas, columns=["descricao", "valor", "tipo"])


def balanco(s: Session, data_base: date) -> dict:
    """Balanço patrimonial na data-base.

    Como o MVP ainda não faz o encerramento do resultado, o saldo acumulado das contas
    de resultado (grupos 7 e 8) aparece no PL como "Resultado do período (não encerrado)".
    """
    bal = balancete(s, date(1900, 1, 1), data_base)
    bal["valor"] = bal["saldo_atual"]

    def bloco(grupos: tuple[str, ...], sinal: int) -> pd.DataFrame:
        b = bal[bal["grupo"].isin(grupos) & (bal["nivel"] <= 3)].copy()
        b["valor"] = b["valor"].map(lambda v: v * sinal)
        return b[["codigo", "nome", "nivel", "analitica", "valor"]]

    def total(grupos: tuple[str, ...], sinal: int) -> Decimal:
        a = bal[bal["grupo"].isin(grupos) & bal["analitica"]]
        return sum(a["saldo_atual"], ZERO) * sinal

    ativo = bloco(("Ativo",), 1)
    passivo = bloco(("Passivo",), -1)
    pl = bloco(("Patrimônio Líquido",), -1)
    resultado = total(("Receita", "Despesa"), -1)

    total_ativo = total(("Ativo",), 1)
    total_passivo = total(("Passivo",), -1)
    total_pl = total(("Patrimônio Líquido",), -1) + resultado
    return {
        "ativo": ativo,
        "passivo": passivo,
        "pl": pl,
        "resultado_periodo": resultado,
        "total_ativo": total_ativo,
        "total_passivo": total_passivo,
        "total_pl": total_pl,
        "diferenca": total_ativo - (total_passivo + total_pl),
    }
