"""Módulo fiscal didático: notas de serviço recebidas (contas a pagar) e faturamento
(contas a receber) de uma empresa do Lucro Real.

Fins didáticos: não emite nota com validade jurídica nem se comunica com prefeitura,
Receita Federal ou Comitê Gestor. As alíquotas abaixo são padrões editáveis em cada nota;
a regra aplicável a cada caso concreto deve ser conferida na legislação.

Padrões usados
- Faturamento (Lucro Real, regime não cumulativo): PIS 1,65% e COFINS 7,6%.
- ISS: alíquota do município, entre 2% e 5% (padrão 5%).
- Retenções sobre serviços tomados de pessoa jurídica:
  IRRF 1,5% (serviços profissionais); PIS 0,65% + COFINS 3% + CSLL 1% (4,65%);
  INSS 11% (cessão de mão de obra/empreitada); ISS quando o município exigir.
  IRRF e PIS/COFINS/CSLL de até R$ 10,00 não são retidos (dispensa de DARF de valor pequeno).
- Reforma Tributária, 2026: CBS 0,9% e IBS 0,1% destacados na nota. Neste ano o valor é
  compensável com PIS/COFINS e o recolhimento é dispensado para quem cumpre as obrigações
  acessórias, por isso aqui o destaque é só informativo e NÃO gera lançamento contábil.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from erp.auditoria import registrar
from erp.lancamentos import ItemPartida, criar_lancamento, estornar
from erp.models import Baixa, Conta, DocumentoFiscal, Parceiro, Titulo

CENTAVO = Decimal("0.01")
LIMITE_DISPENSA = Decimal("10.00")

# Papel contábil -> código da conta no plano padrão.
CONTAS = {
    "clientes": "1.8.1.00.00",
    "irrf_compensar": "1.8.6.10.00",
    "csrf_compensar": "1.8.6.20.00",
    "inss_compensar": "1.8.6.30.00",
    "fornecedores": "4.9.5.00.00",
    "irrf_recolher": "4.9.6.10.00",
    "csrf_recolher": "4.9.6.20.00",
    "iss_retido_recolher": "4.9.6.30.00",
    "inss_recolher": "4.9.6.40.00",
    "pis_recolher": "4.9.7.10.00",
    "cofins_recolher": "4.9.7.20.00",
    "iss_recolher": "4.9.7.30.00",
    "despesa_pis": "8.1.5.10.00",
    "despesa_cofins": "8.1.5.20.00",
    "despesa_iss": "8.1.5.30.00",
    "receita_servicos": "7.1.7.00.00",
    "banco": "1.1.2.00.00",
    # v0.3: encargos e descontos nas baixas
    "juros_recebidos": "7.1.8.10.00",
    "descontos_obtidos": "7.1.8.20.00",
    "juros_pagos": "8.1.4.10.00",
    "descontos_concedidos": "8.1.4.20.00",
}


@dataclass
class Aliquotas:
    """Percentuais (ex.: Decimal('1.65') = 1,65%)."""

    pis: Decimal = Decimal("1.65")
    cofins: Decimal = Decimal("7.6")
    iss: Decimal = Decimal("5")
    irrf: Decimal = Decimal("1.5")
    pis_retido: Decimal = Decimal("0.65")
    cofins_retido: Decimal = Decimal("3")
    csll_retido: Decimal = Decimal("1")
    inss: Decimal = Decimal("11")
    cbs: Decimal = Decimal("0.9")
    ibs: Decimal = Decimal("0.1")


@dataclass
class Retencoes:
    """Quais retenções se aplicam à nota."""

    irrf: bool = False
    csrf: bool = False  # PIS/COFINS/CSLL
    iss: bool = False
    inss: bool = False


@dataclass
class Calculo:
    valor_bruto: Decimal
    pis: Decimal = Decimal("0")
    cofins: Decimal = Decimal("0")
    iss: Decimal = Decimal("0")
    irrf: Decimal = Decimal("0")
    pis_retido: Decimal = Decimal("0")
    cofins_retido: Decimal = Decimal("0")
    csll_retido: Decimal = Decimal("0")
    iss_retido: Decimal = Decimal("0")
    inss_retido: Decimal = Decimal("0")
    base_cbs_ibs: Decimal = Decimal("0")
    cbs: Decimal = Decimal("0")
    ibs: Decimal = Decimal("0")
    avisos: list[str] = field(default_factory=list)

    @property
    def total_retido(self) -> Decimal:
        return (
            self.irrf + self.pis_retido + self.cofins_retido + self.csll_retido
            + self.iss_retido + self.inss_retido
        )

    @property
    def valor_liquido(self) -> Decimal:
        return self.valor_bruto - self.total_retido


def _pct(valor: Decimal, aliquota) -> Decimal:
    return (valor * Decimal(str(aliquota)) / 100).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def calcular(
    tipo: str,
    valor_bruto,
    retencoes: Retencoes,
    aliquotas: Aliquotas | None = None,
    base_cbs_ibs=None,
) -> Calculo:
    """Calcula tributos e retenções de uma nota de serviço.

    tipo: "entrada" (serviço tomado) ou "saida" (serviço prestado/faturado).
    Na saída calcula também PIS, COFINS e ISS próprios do Lucro Real.
    """
    if tipo not in ("entrada", "saida"):
        raise ValueError("Tipo deve ser 'entrada' ou 'saida'.")
    a = aliquotas or Aliquotas()
    bruto = Decimal(str(valor_bruto)).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    if bruto <= 0:
        raise ValueError("O valor do serviço deve ser maior que zero.")
    c = Calculo(valor_bruto=bruto)

    if tipo == "saida":
        c.pis = _pct(bruto, a.pis)
        c.cofins = _pct(bruto, a.cofins)
        c.iss = _pct(bruto, a.iss)

    if retencoes.irrf:
        irrf = _pct(bruto, a.irrf)
        if irrf <= LIMITE_DISPENSA:
            c.avisos.append(f"IRRF de R$ {irrf} não retido: até R$ 10,00 é dispensado.")
        else:
            c.irrf = irrf
    if retencoes.csrf:
        pis, cof, csll = _pct(bruto, a.pis_retido), _pct(bruto, a.cofins_retido), _pct(bruto, a.csll_retido)
        if pis + cof + csll <= LIMITE_DISPENSA:
            c.avisos.append(f"PIS/COFINS/CSLL de R$ {pis + cof + csll} não retidos: até R$ 10,00 é dispensado.")
        else:
            c.pis_retido, c.cofins_retido, c.csll_retido = pis, cof, csll
    if retencoes.iss:
        c.iss_retido = _pct(bruto, a.iss)
    if retencoes.inss:
        c.inss_retido = _pct(bruto, a.inss)

    c.base_cbs_ibs = bruto if base_cbs_ibs is None else Decimal(str(base_cbs_ibs)).quantize(CENTAVO)
    c.cbs = _pct(c.base_cbs_ibs, a.cbs)
    c.ibs = _pct(c.base_cbs_ibs, a.ibs)

    if c.valor_liquido <= 0:
        raise ValueError("As retenções não podem consumir todo o valor da nota.")
    return c


# --------------------------------------------------------------------------- apoio
def _contas(s: Session, papeis: list[str] | None = None) -> dict[str, int]:
    papeis = papeis or list(CONTAS)
    codigos = [CONTAS[p] for p in papeis]
    achadas = {c.codigo: c for c in s.scalars(select(Conta).where(Conta.codigo.in_(codigos)))}
    faltando = [cod for cod in codigos if cod not in achadas]
    if faltando:
        raise ValueError(
            "Faltam contas do módulo fiscal no plano de contas ("
            + ", ".join(faltando)
            + "). Use 'Atualizar plano padrão' em Plano de contas."
        )
    return {p: achadas[CONTAS[p]].id for p in papeis}


PAPEIS_ENTRADA = ["fornecedores", "irrf_recolher", "csrf_recolher", "iss_retido_recolher", "inss_recolher"]
PAPEIS_SAIDA = [
    "clientes", "irrf_compensar", "csrf_compensar", "inss_compensar", "receita_servicos",
    "despesa_pis", "despesa_cofins", "despesa_iss", "pis_recolher", "cofins_recolher", "iss_recolher",
]


def _item(conta_id: int, debito=Decimal("0"), credito=Decimal("0")) -> ItemPartida | None:
    if debito == 0 and credito == 0:
        return None
    return ItemPartida(conta_id, debito=debito, credito=credito)


def _validar_conta_resultado(s: Session, conta_id: int, grupo_inicial: str, nome: str) -> Conta:
    conta = s.get(Conta, conta_id)
    if conta is None or not conta.analitica or not conta.codigo.startswith(grupo_inicial):
        raise ValueError(f"Escolha uma conta analítica de {nome}.")
    return conta


def _validar_datas(emissao: date, vencimento: date) -> None:
    if vencimento < emissao:
        raise ValueError("O vencimento não pode ser anterior à emissão.")


# --------------------------------------------------------------------------- entrada
def registrar_entrada(
    s: Session,
    parceiro_id: int,
    numero: str,
    serie: str,
    emissao: date,
    vencimento: date,
    descricao: str,
    conta_despesa_id: int,
    calculo: Calculo,
    usuario_id: int,
    codigo_servico: str = "",
) -> DocumentoFiscal:
    """Registra a NF recebida, contabiliza e gera o título a pagar pelo valor líquido.

    D Despesa (bruto)
      C Fornecedores (líquido)
      C IRRF / PIS-COFINS-CSLL / ISS / INSS retidos a recolher
    """
    parceiro = s.get(Parceiro, parceiro_id)
    if parceiro is None or not parceiro.fornecedor:
        raise ValueError("Escolha um fornecedor cadastrado.")
    numero = (numero or "").strip()
    if not numero:
        raise ValueError("Informe o número da nota.")
    serie = (serie or "1").strip()
    _validar_datas(emissao, vencimento)
    _validar_conta_resultado(s, conta_despesa_id, "8", "despesa (grupo 8)")
    if s.scalar(
        select(DocumentoFiscal.id).where(
            DocumentoFiscal.tipo == "entrada",
            DocumentoFiscal.parceiro_id == parceiro_id,
            DocumentoFiscal.serie == serie,
            DocumentoFiscal.numero == numero,
        )
    ):
        raise ValueError(f"A NF {numero}/{serie} desse fornecedor já foi registrada.")

    c = _contas(s, PAPEIS_ENTRADA)
    k = calculo
    itens = [
        _item(conta_despesa_id, debito=k.valor_bruto),
        _item(c["fornecedores"], credito=k.valor_liquido),
        _item(c["irrf_recolher"], credito=k.irrf),
        _item(c["csrf_recolher"], credito=k.pis_retido + k.cofins_retido + k.csll_retido),
        _item(c["iss_retido_recolher"], credito=k.iss_retido),
        _item(c["inss_recolher"], credito=k.inss_retido),
    ]
    lanc = criar_lancamento(
        s, emissao, f"NF {numero}/{serie} {parceiro.nome}: {descricao}".strip(),
        [i for i in itens if i], usuario_id,
    )
    doc = _gravar_documento(
        s, "entrada", parceiro, numero, serie, emissao, vencimento, descricao,
        codigo_servico, conta_despesa_id, k, lanc.id, usuario_id,
    )
    s.add(Titulo(tipo="pagar", documento_id=doc.id, parceiro_id=parceiro.id, vencimento=vencimento, valor=k.valor_liquido))
    s.flush()
    registrar(s, usuario_id, "nf_entrada", f"NF {numero}/{serie} {parceiro.nome} {k.valor_bruto}")
    return doc


# --------------------------------------------------------------------------- saída
def proximo_numero(s: Session, serie: str = "1") -> str:
    numeros = s.scalars(
        select(DocumentoFiscal.numero).where(DocumentoFiscal.tipo == "saida", DocumentoFiscal.serie == serie)
    )
    return str(max((int(n) for n in numeros if n.isdigit()), default=0) + 1)


def emitir_fatura(
    s: Session,
    parceiro_id: int,
    emissao: date,
    vencimento: date,
    descricao: str,
    calculo: Calculo,
    usuario_id: int,
    serie: str = "1",
    conta_receita_id: int | None = None,
    codigo_servico: str = "",
) -> DocumentoFiscal:
    """Gera a fatura (NF de serviço interna, numeração sequencial), contabiliza e cria o título a receber.

    D Clientes (líquido)
    D IRRF / PIS-COFINS-CSLL / INSS retidos pelo cliente, a compensar
      C Receita de serviços (bruto)
    D Despesas tributárias: PIS, COFINS, ISS
      C PIS a recolher, COFINS a recolher
      C ISS a recolher (ISS devido menos o ISS retido pelo cliente)
    """
    parceiro = s.get(Parceiro, parceiro_id)
    if parceiro is None or not parceiro.cliente:
        raise ValueError("Escolha um cliente cadastrado.")
    if not (descricao or "").strip():
        raise ValueError("Descreva o serviço prestado.")
    _validar_datas(emissao, vencimento)
    c = _contas(s, PAPEIS_SAIDA)
    conta_receita_id = conta_receita_id or c["receita_servicos"]
    _validar_conta_resultado(s, conta_receita_id, "7", "receita (grupo 7)")

    serie = (serie or "1").strip()
    numero = proximo_numero(s, serie)
    k = calculo
    iss_a_recolher = k.iss - k.iss_retido
    if iss_a_recolher < 0:
        raise ValueError("O ISS retido não pode ser maior que o ISS devido.")
    itens = [
        _item(c["clientes"], debito=k.valor_liquido),
        _item(c["irrf_compensar"], debito=k.irrf),
        _item(c["csrf_compensar"], debito=k.pis_retido + k.cofins_retido + k.csll_retido),
        _item(c["inss_compensar"], debito=k.inss_retido),
        _item(conta_receita_id, credito=k.valor_bruto),
        _item(c["despesa_pis"], debito=k.pis),
        _item(c["despesa_cofins"], debito=k.cofins),
        _item(c["despesa_iss"], debito=k.iss),
        _item(c["pis_recolher"], credito=k.pis),
        _item(c["cofins_recolher"], credito=k.cofins),
        _item(c["iss_recolher"], credito=iss_a_recolher),
    ]
    lanc = criar_lancamento(
        s, emissao, f"Fatura {numero}/{serie} {parceiro.nome}: {descricao}".strip(),
        [i for i in itens if i], usuario_id,
    )
    doc = _gravar_documento(
        s, "saida", parceiro, numero, serie, emissao, vencimento, descricao,
        codigo_servico, conta_receita_id, k, lanc.id, usuario_id,
    )
    s.add(Titulo(tipo="receber", documento_id=doc.id, parceiro_id=parceiro.id, vencimento=vencimento, valor=k.valor_liquido))
    s.flush()
    registrar(s, usuario_id, "fatura_emitida", f"Fatura {numero}/{serie} {parceiro.nome} {k.valor_bruto}")
    return doc


def _gravar_documento(
    s, tipo, parceiro, numero, serie, emissao, vencimento, descricao, codigo_servico, conta_id, k, lanc_id, usuario_id
) -> DocumentoFiscal:
    doc = DocumentoFiscal(
        tipo=tipo, parceiro_id=parceiro.id, numero=numero, serie=serie, emissao=emissao,
        vencimento=vencimento, descricao=(descricao or "").strip(), codigo_servico=(codigo_servico or "").strip(),
        conta_resultado_id=conta_id, valor_bruto=k.valor_bruto, pis=k.pis, cofins=k.cofins, iss=k.iss,
        irrf=k.irrf, pis_retido=k.pis_retido, cofins_retido=k.cofins_retido, csll_retido=k.csll_retido,
        iss_retido=k.iss_retido, inss_retido=k.inss_retido, base_cbs_ibs=k.base_cbs_ibs, cbs=k.cbs, ibs=k.ibs,
        valor_liquido=k.valor_liquido, lancamento_id=lanc_id, criado_por=usuario_id,
    )
    s.add(doc)
    s.flush()
    return doc


# --------------------------------------------------------------------------- baixa e cancelamento
def _dinheiro(v) -> Decimal:
    d = Decimal(str(v or 0)).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    if d < 0:
        raise ValueError("Valores não podem ser negativos.")
    return d


def baixar_titulo(
    s: Session,
    titulo_id: int,
    data: date,
    conta_banco_id: int,
    usuario_id: int,
    principal=None,
    juros=0,
    multa=0,
    desconto=0,
) -> Baixa:
    """Baixa total ou parcial de um título, com juros, multa e desconto.

    `principal` é quanto do título fica quitado (padrão: o saldo inteiro). O desconto
    quita principal sem sair do caixa; juros e multa saem (ou entram) além do principal.

    A pagar:   D Fornecedores (principal) + D Juros e multas pagos
                 C Banco (valor do caixa) + C Descontos obtidos
    A receber: D Banco (valor do caixa) + D Descontos concedidos
                 C Clientes (principal) + C Juros e multas recebidos
    """
    t = s.get(Titulo, titulo_id)
    if t is None:
        raise ValueError("Título não encontrado.")
    if t.cancelado:
        raise ValueError("Título cancelado.")
    if t.saldo <= 0:
        raise ValueError("Título já baixado.")
    if data < t.documento.emissao:
        raise ValueError("A baixa não pode ser anterior à emissão da nota.")
    banco = s.get(Conta, conta_banco_id)
    if banco is None or not banco.analitica or not banco.codigo.startswith("1.1"):
        raise ValueError("Escolha uma conta analítica de disponibilidades (1.1).")

    principal = t.saldo if principal in (None, "") else _dinheiro(principal)
    juros, multa, desconto = _dinheiro(juros), _dinheiro(multa), _dinheiro(desconto)
    if principal <= 0:
        raise ValueError("Informe quanto do título está sendo quitado.")
    if principal > t.saldo:
        raise ValueError(f"O valor quitado ({principal}) é maior que o saldo do título ({t.saldo}).")
    if desconto >= principal:
        raise ValueError("O desconto precisa ser menor que o valor quitado.")
    caixa = principal + juros + multa - desconto
    encargos = juros + multa

    doc = t.documento
    if t.tipo == "pagar":
        c = _contas(s, ["fornecedores"] + (["juros_pagos"] if encargos else []) + (["descontos_obtidos"] if desconto else []))
        itens = [
            _item(c["fornecedores"], debito=principal),
            _item(c.get("juros_pagos", 0), debito=encargos),
            _item(banco.id, credito=caixa),
            _item(c.get("descontos_obtidos", 0), credito=desconto),
        ]
        hist = f"Pagamento NF {doc.numero}/{doc.serie} {t.parceiro.nome}"
    else:
        c = _contas(s, ["clientes"] + (["juros_recebidos"] if encargos else []) + (["descontos_concedidos"] if desconto else []))
        itens = [
            _item(banco.id, debito=caixa),
            _item(c.get("descontos_concedidos", 0), debito=desconto),
            _item(c["clientes"], credito=principal),
            _item(c.get("juros_recebidos", 0), credito=encargos),
        ]
        hist = f"Recebimento fatura {doc.numero}/{doc.serie} {t.parceiro.nome}"
    if principal < t.saldo:
        hist += " (parcial)"
    lanc = criar_lancamento(s, data, hist, [i for i in itens if i], usuario_id)

    baixa = Baixa(
        titulo_id=t.id, data=data, principal=principal, juros=juros, multa=multa, desconto=desconto,
        valor_caixa=caixa, conta_id=banco.id, lancamento_id=lanc.id, criado_por=usuario_id,
    )
    s.add(baixa)
    s.flush()
    s.refresh(t, ["baixas"])
    if t.saldo == 0:
        t.data_baixa = data
    registrar(
        s, usuario_id, "titulo_baixado",
        f"#{t.id} {t.tipo} principal {principal} juros {juros} multa {multa} desconto {desconto}",
    )
    return baixa


def estornar_baixa(s: Session, baixa_id: int, data: date, motivo: str, usuario_id: int) -> Baixa:
    """Desfaz uma baixa: estorna o lançamento e devolve o valor ao saldo do título."""
    b = s.get(Baixa, baixa_id)
    if b is None:
        raise ValueError("Baixa não encontrada.")
    if b.estornada:
        raise ValueError("Essa baixa já foi estornada.")
    estornar(s, b.lancamento_id, data, usuario_id, f"estorno de baixa: {motivo}")
    b.estornada = True
    b.titulo.data_baixa = None
    s.flush()
    registrar(s, usuario_id, "baixa_estornada", f"baixa #{b.id} do título #{b.titulo_id}: {motivo}")
    return b


def cancelar_documento(s: Session, documento_id: int, data: date, motivo: str, usuario_id: int) -> DocumentoFiscal:
    """Cancela a nota: estorna a contabilização e cancela o título (só se não houver baixa)."""
    doc = s.get(DocumentoFiscal, documento_id)
    if doc is None:
        raise ValueError("Documento não encontrado.")
    if doc.cancelado:
        raise ValueError("Documento já cancelado.")
    titulo = s.scalar(select(Titulo).where(Titulo.documento_id == doc.id))
    if titulo and titulo.valor_baixado > 0:
        raise ValueError("O título tem baixa. Estorne as baixas antes de cancelar a nota.")
    estornar(s, doc.lancamento_id, data, usuario_id, f"cancelamento da nota {doc.numero}/{doc.serie}: {motivo}")
    doc.cancelado = True
    if titulo:
        titulo.cancelado = True
    registrar(s, usuario_id, "documento_cancelado", f"{doc.tipo} {doc.numero}/{doc.serie}: {motivo}")
    return doc


# --------------------------------------------------------------------------- consultas
def documentos(s: Session, tipo: str, inicio: date, fim: date) -> list[DocumentoFiscal]:
    return list(
        s.scalars(
            select(DocumentoFiscal)
            .where(DocumentoFiscal.tipo == tipo, DocumentoFiscal.emissao >= inicio, DocumentoFiscal.emissao <= fim)
            .order_by(DocumentoFiscal.emissao.desc(), DocumentoFiscal.id.desc())
        )
    )


def titulos(s: Session, tipo: str, so_abertos: bool = False) -> list[Titulo]:
    q = (
        select(Titulo)
        .options(selectinload(Titulo.baixas), selectinload(Titulo.parceiro), selectinload(Titulo.documento))
        .where(Titulo.tipo == tipo)
        .order_by(Titulo.vencimento, Titulo.id)
    )
    if so_abertos:
        q = q.where(Titulo.data_baixa.is_(None), Titulo.cancelado.is_(False))
    return list(s.scalars(q))


def apuracao(s: Session, inicio: date, fim: date) -> dict[str, Decimal]:
    """Resumo dos tributos das notas não canceladas emitidas no período."""
    ent = [d for d in documentos(s, "entrada", inicio, fim) if not d.cancelado]
    sai = [d for d in documentos(s, "saida", inicio, fim) if not d.cancelado]

    def soma(docs, attr):
        return sum((getattr(d, attr) for d in docs), Decimal("0"))

    return {
        # Retidos de fornecedores: a empresa recolhe em nome deles
        "irrf_recolher": soma(ent, "irrf"),
        "csrf_recolher": soma(ent, "pis_retido") + soma(ent, "cofins_retido") + soma(ent, "csll_retido"),
        "iss_retido_recolher": soma(ent, "iss_retido"),
        "inss_recolher": soma(ent, "inss_retido"),
        # Próprios sobre o faturamento
        "faturamento_bruto": soma(sai, "valor_bruto"),
        "pis": soma(sai, "pis"),
        "cofins": soma(sai, "cofins"),
        "iss": soma(sai, "iss"),
        "iss_retido_clientes": soma(sai, "iss_retido"),
        # Retidos pelos clientes: antecipação a compensar
        "irrf_compensar": soma(sai, "irrf"),
        "csrf_compensar": soma(sai, "pis_retido") + soma(sai, "cofins_retido") + soma(sai, "csll_retido"),
        "inss_compensar": soma(sai, "inss_retido"),
        # Reforma Tributária (teste 2026)
        "cbs_saidas": soma(sai, "cbs"),
        "ibs_saidas": soma(sai, "ibs"),
        "cbs_entradas": soma(ent, "cbs"),
        "ibs_entradas": soma(ent, "ibs"),
    }
