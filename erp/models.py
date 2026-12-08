"""Modelos de dados (SQLAlchemy 2.x)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

DINHEIRO = Numeric(18, 2)


def agora() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Usuario(Base):
    __tablename__ = "usuarios"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    login: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    nome: Mapped[str] = mapped_column(String(120))
    senha_hash: Mapped[str] = mapped_column(String(100))
    perfil: Mapped[str] = mapped_column(String(20))  # admin | contador | leitor
    ativo: Mapped[bool] = mapped_column(Boolean, default=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)

    __table_args__ = (
        CheckConstraint("perfil in ('admin','contador','leitor')", name="ck_usuario_perfil"),
    )


class Conta(Base):
    __tablename__ = "contas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    nome: Mapped[str] = mapped_column(String(200))
    natureza: Mapped[str] = mapped_column(String(1))  # D | C
    analitica: Mapped[bool] = mapped_column(Boolean)  # True aceita lançamentos
    ativa: Mapped[bool] = mapped_column(Boolean, default=True)

    __table_args__ = (CheckConstraint("natureza in ('D','C')", name="ck_conta_natureza"),)


class Lancamento(Base):
    __tablename__ = "lancamentos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    data: Mapped[date] = mapped_column(Date, index=True)
    historico: Mapped[str] = mapped_column(String(300))
    criado_por: Mapped[int] = mapped_column(ForeignKey("usuarios.id"))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)
    estorno_de: Mapped[int | None] = mapped_column(ForeignKey("lancamentos.id"), nullable=True)

    partidas: Mapped[list["Partida"]] = relationship(
        back_populates="lancamento", cascade="all, delete-orphan"
    )
    autor: Mapped[Usuario] = relationship()


class Partida(Base):
    __tablename__ = "partidas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lancamento_id: Mapped[int] = mapped_column(ForeignKey("lancamentos.id"), index=True)
    conta_id: Mapped[int] = mapped_column(ForeignKey("contas.id"), index=True)
    debito: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    credito: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))

    lancamento: Mapped[Lancamento] = relationship(back_populates="partidas")
    conta: Mapped[Conta] = relationship()

    __table_args__ = (
        CheckConstraint("debito >= 0 and credito >= 0", name="ck_partida_positiva"),
        CheckConstraint(
            "(debito > 0 and credito = 0) or (credito > 0 and debito = 0)",
            name="ck_partida_um_lado",
        ),
    )


class Fechamento(Base):
    """Último dia fechado. Lançamentos com data até esse dia são bloqueados."""

    __tablename__ = "fechamentos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fechado_ate: Mapped[date] = mapped_column(Date)
    fechado_por: Mapped[int] = mapped_column(ForeignKey("usuarios.id"))
    fechado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)


class Auditoria(Base):
    """Trilha de auditoria: quem fez o quê e quando."""

    __tablename__ = "auditoria"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"), nullable=True)
    acao: Mapped[str] = mapped_column(String(40))
    detalhe: Mapped[str] = mapped_column(String(500))
    em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)


# --------------------------------------------------------------------------- módulo fiscal (v0.2)
class Parceiro(Base):
    """Fornecedor e/ou cliente."""

    __tablename__ = "parceiros"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    documento: Mapped[str] = mapped_column(String(14), unique=True, index=True)  # CNPJ ou CPF, só dígitos
    nome: Mapped[str] = mapped_column(String(200))
    fornecedor: Mapped[bool] = mapped_column(Boolean, default=False)
    cliente: Mapped[bool] = mapped_column(Boolean, default=False)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True)


class DocumentoFiscal(Base):
    """Nota fiscal de serviço: recebida (entrada) ou emitida/faturada (saída).

    Valores de tributos ficam gravados no documento (e não recalculados depois),
    como numa nota de verdade: se a alíquota mudar amanhã, a nota de ontem não muda.
    """

    __tablename__ = "documentos_fiscais"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tipo: Mapped[str] = mapped_column(String(7))  # entrada | saida
    parceiro_id: Mapped[int] = mapped_column(ForeignKey("parceiros.id"), index=True)
    numero: Mapped[str] = mapped_column(String(20))
    serie: Mapped[str] = mapped_column(String(5), default="1")
    emissao: Mapped[date] = mapped_column(Date, index=True)
    vencimento: Mapped[date] = mapped_column(Date)
    descricao: Mapped[str] = mapped_column(String(300))
    codigo_servico: Mapped[str] = mapped_column(String(10), default="")  # item da LC 116/2003
    conta_resultado_id: Mapped[int] = mapped_column(ForeignKey("contas.id"))

    valor_bruto: Mapped[Decimal] = mapped_column(DINHEIRO)
    # Tributos próprios sobre o faturamento (só saída)
    pis: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    cofins: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    iss: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    # Retenções na fonte
    irrf: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    pis_retido: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    cofins_retido: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    csll_retido: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    iss_retido: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    inss_retido: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    # Reforma Tributária: destaque de teste em 2026 (informativo)
    base_cbs_ibs: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    cbs: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    ibs: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))

    valor_liquido: Mapped[Decimal] = mapped_column(DINHEIRO)
    lancamento_id: Mapped[int] = mapped_column(ForeignKey("lancamentos.id"))
    cancelado: Mapped[bool] = mapped_column(Boolean, default=False)
    criado_por: Mapped[int] = mapped_column(ForeignKey("usuarios.id"))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)

    parceiro: Mapped[Parceiro] = relationship()
    conta_resultado: Mapped["Conta"] = relationship()

    __table_args__ = (
        CheckConstraint("tipo in ('entrada','saida')", name="ck_doc_tipo"),
        UniqueConstraint("tipo", "parceiro_id", "serie", "numero", name="uq_doc_numero"),
    )

    @property
    def total_retido(self) -> Decimal:
        return (
            self.irrf + self.pis_retido + self.cofins_retido + self.csll_retido
            + self.iss_retido + self.inss_retido
        )


class Titulo(Base):
    """Título de contas a pagar (entrada) ou a receber (saída).

    Pode ter várias baixas parciais. `data_baixa` guarda a data em que o título foi quitado.
    """

    __tablename__ = "titulos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tipo: Mapped[str] = mapped_column(String(7))  # pagar | receber
    documento_id: Mapped[int] = mapped_column(ForeignKey("documentos_fiscais.id"), unique=True)
    parceiro_id: Mapped[int] = mapped_column(ForeignKey("parceiros.id"), index=True)
    vencimento: Mapped[date] = mapped_column(Date, index=True)
    valor: Mapped[Decimal] = mapped_column(DINHEIRO)
    data_baixa: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Colunas da v0.2 (baixa integral única), mantidas para bancos já existentes.
    conta_baixa_id: Mapped[int | None] = mapped_column(ForeignKey("contas.id"), nullable=True)
    lancamento_baixa_id: Mapped[int | None] = mapped_column(ForeignKey("lancamentos.id"), nullable=True)
    cancelado: Mapped[bool] = mapped_column(Boolean, default=False)

    documento: Mapped[DocumentoFiscal] = relationship()
    parceiro: Mapped[Parceiro] = relationship()
    baixas: Mapped[list["Baixa"]] = relationship(back_populates="titulo", order_by="Baixa.id")

    __table_args__ = (CheckConstraint("tipo in ('pagar','receber')", name="ck_titulo_tipo"),)

    @property
    def baixas_validas(self) -> list["Baixa"]:
        return [b for b in self.baixas if not b.estornada]

    @property
    def valor_baixado(self) -> Decimal:
        """Principal já quitado (pago/recebido, mais o desconto)."""
        if self.data_baixa and not self.baixas:  # baixa integral feita na v0.2
            return self.valor
        return sum((b.principal for b in self.baixas_validas), Decimal("0"))

    @property
    def saldo(self) -> Decimal:
        return self.valor - self.valor_baixado

    def situacao(self, hoje: date) -> str:
        if self.cancelado:
            return "cancelado"
        if self.saldo <= 0:
            return "pago" if self.tipo == "pagar" else "recebido"
        if self.vencimento < hoje:
            return "vencido"
        return "parcial" if self.valor_baixado > 0 else "a vencer"


class Baixa(Base):
    """Pagamento ou recebimento (total ou parcial) de um título."""

    __tablename__ = "baixas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    titulo_id: Mapped[int] = mapped_column(ForeignKey("titulos.id"), index=True)
    data: Mapped[date] = mapped_column(Date)
    principal: Mapped[Decimal] = mapped_column(DINHEIRO)  # quanto do título foi quitado
    juros: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    multa: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    desconto: Mapped[Decimal] = mapped_column(DINHEIRO, default=Decimal("0"))
    valor_caixa: Mapped[Decimal] = mapped_column(DINHEIRO)  # principal + juros + multa - desconto
    conta_id: Mapped[int] = mapped_column(ForeignKey("contas.id"))
    lancamento_id: Mapped[int] = mapped_column(ForeignKey("lancamentos.id"))
    estornada: Mapped[bool] = mapped_column(Boolean, default=False)
    criado_por: Mapped[int] = mapped_column(ForeignKey("usuarios.id"))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)

    titulo: Mapped[Titulo] = relationship(back_populates="baixas")
    conta: Mapped["Conta"] = relationship()


class Sessao(Base):
    """Sessão de login persistente. Só o hash do token fica no banco."""

    __tablename__ = "sessoes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id"), index=True)
    criada_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora)
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revogada: Mapped[bool] = mapped_column(Boolean, default=False)
