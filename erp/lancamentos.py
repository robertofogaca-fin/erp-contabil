"""Lançamentos em partidas dobradas, estorno e fechamento de período.

Regras:
- todo lançamento tem ao menos duas partidas e total de débitos = total de créditos;
- cada partida é só débito ou só crédito, com valor positivo;
- só contas analíticas e ativas recebem lançamentos;
- lançamentos não são apagados nem editados: corrige-se por estorno;
- nada pode ser lançado (nem estornado) em data já fechada.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from erp.auditoria import registrar
from erp.models import Conta, Fechamento, Lancamento, Partida

CENTAVO = Decimal("0.01")


@dataclass
class ItemPartida:
    conta_id: int
    debito: Decimal | float | int | str = 0
    credito: Decimal | float | int | str = 0


def _valor(v) -> Decimal:
    if v is None or v == "":
        return Decimal("0")
    try:
        d = Decimal(str(v))
    except InvalidOperation as e:
        raise ValueError(f"Valor inválido: {v!r}") from e
    if d.is_nan():
        return Decimal("0")
    return d.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def data_fechada_ate(s: Session) -> date | None:
    return s.scalar(select(Fechamento.fechado_ate).order_by(Fechamento.fechado_ate.desc()).limit(1))


def _verificar_periodo(s: Session, data: date) -> None:
    limite = data_fechada_ate(s)
    if limite and data <= limite:
        raise ValueError(
            f"O período está fechado até {limite:%d/%m/%Y}. Lance em data posterior."
        )


def criar_lancamento(
    s: Session,
    data: date,
    historico: str,
    itens: list[ItemPartida],
    usuario_id: int,
    estorno_de: int | None = None,
) -> Lancamento:
    historico = (historico or "").strip()
    if not historico:
        raise ValueError("O histórico é obrigatório.")
    _verificar_periodo(s, data)

    partidas: list[Partida] = []
    for n, item in enumerate(itens, start=1):
        d, c = _valor(item.debito), _valor(item.credito)
        if d == 0 and c == 0:
            continue  # linha em branco do formulário
        if d < 0 or c < 0:
            raise ValueError(f"Partida {n}: valores não podem ser negativos.")
        if d > 0 and c > 0:
            raise ValueError(f"Partida {n}: informe débito OU crédito, não os dois.")
        conta = s.get(Conta, item.conta_id)
        if conta is None:
            raise ValueError(f"Partida {n}: conta não encontrada.")
        if not conta.analitica:
            raise ValueError(f"Partida {n}: {conta.codigo} é sintética e não aceita lançamentos.")
        if not conta.ativa:
            raise ValueError(f"Partida {n}: {conta.codigo} está inativa.")
        partidas.append(Partida(conta_id=conta.id, debito=d, credito=c))

    if len(partidas) < 2:
        raise ValueError("Um lançamento precisa de pelo menos duas partidas.")
    total_d = sum((p.debito for p in partidas), Decimal("0"))
    total_c = sum((p.credito for p in partidas), Decimal("0"))
    if total_d != total_c:
        raise ValueError(
            f"Lançamento desbalanceado: débitos {total_d:,.2f} x créditos {total_c:,.2f} "
            f"(diferença {total_d - total_c:,.2f})."
        )

    lanc = Lancamento(
        data=data,
        historico=historico,
        criado_por=usuario_id,
        estorno_de=estorno_de,
        partidas=partidas,
    )
    s.add(lanc)
    s.flush()
    registrar(s, usuario_id, "lancamento_criado", f"#{lanc.id} {data:%d/%m/%Y} {total_d:.2f} {historico}")
    return lanc


def estornar(s: Session, lancamento_id: int, data: date, usuario_id: int, motivo: str) -> Lancamento:
    original = s.get(Lancamento, lancamento_id)
    if original is None:
        raise ValueError("Lançamento não encontrado.")
    if original.estorno_de is not None:
        raise ValueError("Não é possível estornar um estorno.")
    if s.scalar(select(Lancamento.id).where(Lancamento.estorno_de == original.id)):
        raise ValueError(f"O lançamento #{original.id} já foi estornado.")
    if not (motivo or "").strip():
        raise ValueError("Informe o motivo do estorno.")
    if data < original.data:
        raise ValueError("O estorno não pode ter data anterior ao lançamento original.")

    itens = [ItemPartida(p.conta_id, debito=p.credito, credito=p.debito) for p in original.partidas]
    return criar_lancamento(
        s,
        data,
        f"Estorno do lançamento #{original.id}: {motivo.strip()}",
        itens,
        usuario_id,
        estorno_de=original.id,
    )


def contar(s: Session, inicio: date | None = None, fim: date | None = None) -> int:
    from sqlalchemy import func

    q = select(func.count(Lancamento.id))
    if inicio:
        q = q.where(Lancamento.data >= inicio)
    if fim:
        q = q.where(Lancamento.data <= fim)
    return s.scalar(q) or 0


def listar(
    s: Session, inicio: date | None = None, fim: date | None = None, limite: int | None = None
) -> list[Lancamento]:
    q = (
        select(Lancamento)
        .options(selectinload(Lancamento.partidas).selectinload(Partida.conta), selectinload(Lancamento.autor))
        .order_by(Lancamento.data.desc(), Lancamento.id.desc())
    )
    if inicio:
        q = q.where(Lancamento.data >= inicio)
    if fim:
        q = q.where(Lancamento.data <= fim)
    if limite:
        q = q.limit(limite)
    return list(s.scalars(q))


def ids_estornados(s: Session) -> set[int]:
    return {i for i in s.scalars(select(Lancamento.estorno_de).where(Lancamento.estorno_de.is_not(None)))}


def fechar_periodo(s: Session, ate: date, usuario_id: int) -> None:
    atual = data_fechada_ate(s)
    if atual and ate <= atual:
        raise ValueError(f"O período já está fechado até {atual:%d/%m/%Y}.")
    s.add(Fechamento(fechado_ate=ate, fechado_por=usuario_id))
    registrar(s, usuario_id, "periodo_fechado", f"até {ate:%d/%m/%Y}")
