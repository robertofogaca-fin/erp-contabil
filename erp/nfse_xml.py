"""Leitura do XML da NFS-e de padrão nacional (nota recebida).

Lê só o que o ERP usa e ignora o resto. As tags são procuradas pelo nome local, sem depender
do prefixo de namespace, e cada valor ausente vira zero, para que notas de prefeituras e
versões diferentes do leiaute também possam ser lidas. O resultado só preenche o formulário:
o usuário revisa antes de gravar.

Caminhos usados (leiaute nacional):
  infNFSe/nNFSe                               número da NFS-e
  infNFSe/emit/CNPJ|CPF, xNome                prestador (quem emitiu)
  infNFSe/DPS/infDPS/dhEmi                    data de emissão
  infNFSe/DPS/infDPS/toma/CNPJ|CPF, xNome     tomador
  infNFSe/DPS/infDPS/serv/cServ/cTribNac      código de tributação nacional (item LC 116)
  infNFSe/DPS/infDPS/serv/cServ/xDescServ     descrição do serviço
  infNFSe/DPS/infDPS/valores/vServPrest/vServ valor do serviço
  .../valores/trib/tribMun/tpRetISSQN, pAliq  ISS: 1 = não retido; 2 ou 3 = retido
  .../valores/trib/tribFed/vRetIRRF           IRRF retido
  .../valores/trib/tribFed/vRetCSLL           PIS + COFINS + CSLL retidos (soma das três)
  .../valores/trib/tribFed/vRetCP             INSS retido
  infNFSe/valores/vISSQN, vLiq                ISS calculado e valor líquido
  infNFSe/IBSCBS/totCIBS/gCBS/vCBS            CBS
  infNFSe/IBSCBS/totCIBS/gIBS/vIBSTot         IBS (UF + município)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as ET  # protege contra XML malicioso

from erp.fiscal import Calculo

CENTAVO = Decimal("0.01")
# Proporção padrão das retenções federais (0,65% + 3% + 1% = 4,65%) para separar o vRetCSLL.
PROPORCAO_CSRF = {"pis": Decimal("0.65"), "cofins": Decimal("3"), "csll": Decimal("1")}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _filho(el: Element | None, nome: str) -> Element | None:
    if el is None:
        return None
    return next((c for c in el if _local(c.tag) == nome), None)


def _caminho(el: Element | None, *nomes: str) -> Element | None:
    for n in nomes:
        el = _filho(el, n)
    return el


def _texto(el: Element | None, *nomes: str) -> str:
    alvo = _caminho(el, *nomes)
    return (alvo.text or "").strip() if alvo is not None else ""


def _valor(el: Element | None, *nomes: str) -> Decimal:
    txt = _texto(el, *nomes)
    if not txt:
        return Decimal("0")
    try:
        return Decimal(txt).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise ValueError(f"Valor inválido em {'/'.join(nomes)}: {txt!r}")


def _documento(el: Element | None) -> str:
    return _texto(el, "CNPJ") or _texto(el, "CPF")


@dataclass
class NotaXML:
    numero: str
    emissao: date
    prestador_documento: str
    prestador_nome: str
    tomador_documento: str
    tomador_nome: str
    descricao: str
    codigo_servico: str
    valor_servico: Decimal
    aliquota_iss: Decimal
    iss_calculado: Decimal
    iss_retido: bool
    irrf: Decimal
    csrf_total: Decimal
    inss: Decimal
    valor_liquido_xml: Decimal
    cbs: Decimal
    ibs: Decimal
    avisos: list[str] = field(default_factory=list)

    def calculo(self) -> Calculo:
        """Monta o cálculo com os valores da própria nota (não recalcula alíquotas)."""
        c = Calculo(valor_bruto=self.valor_servico)
        c.irrf = self.irrf
        c.inss_retido = self.inss
        c.iss_retido = self.iss_calculado if self.iss_retido else Decimal("0")
        if self.csrf_total:
            soma = sum(PROPORCAO_CSRF.values())
            c.pis_retido = (self.csrf_total * PROPORCAO_CSRF["pis"] / soma).quantize(CENTAVO, ROUND_HALF_UP)
            c.cofins_retido = (self.csrf_total * PROPORCAO_CSRF["cofins"] / soma).quantize(CENTAVO, ROUND_HALF_UP)
            c.csll_retido = self.csrf_total - c.pis_retido - c.cofins_retido
        c.base_cbs_ibs = self.valor_servico
        c.cbs, c.ibs = self.cbs, self.ibs
        if c.valor_liquido <= 0:
            raise ValueError("As retenções da nota consomem todo o valor do serviço.")
        return c


def ler(conteudo: bytes | str) -> NotaXML:
    if isinstance(conteudo, str):
        conteudo = conteudo.encode("utf-8")
    try:
        raiz = ET.fromstring(conteudo)
    except Exception as e:  # XML malformado ou bloqueado pelo defusedxml
        raise ValueError(f"Arquivo não é um XML válido: {e}") from e

    inf = raiz if _local(raiz.tag) == "infNFSe" else next(
        (e for e in raiz.iter() if _local(e.tag) == "infNFSe"), None
    )
    if inf is None:
        raise ValueError("Não encontrei o grupo infNFSe: o arquivo não parece uma NFS-e de padrão nacional.")
    dps = _caminho(inf, "DPS", "infDPS")
    if dps is None:
        raise ValueError("A NFS-e não traz a DPS (grupo DPS/infDPS).")

    numero = _texto(inf, "nNFSe")
    if not numero:
        raise ValueError("A NFS-e não tem número (nNFSe).")
    dh = _texto(dps, "dhEmi") or _texto(inf, "dhProc")
    try:
        emissao = date.fromisoformat(dh[:10])
    except ValueError:
        raise ValueError(f"Data de emissão inválida: {dh!r}")

    emit = _filho(inf, "emit")
    prest = _filho(dps, "prest")
    toma = _filho(dps, "toma")
    serv = _caminho(dps, "serv", "cServ")
    vals_dps = _filho(dps, "valores")
    trib_mun = _caminho(vals_dps, "trib", "tribMun")
    trib_fed = _caminho(vals_dps, "trib", "tribFed")
    vals_nfse = _filho(inf, "valores")
    tot = _caminho(inf, "IBSCBS", "totCIBS")

    ctrib = _texto(serv, "cTribNac")
    nota = NotaXML(
        numero=numero.lstrip("0") or "0",
        emissao=emissao,
        prestador_documento=_documento(emit) or _documento(prest),
        prestador_nome=_texto(emit, "xNome") or _texto(prest, "xNome"),
        tomador_documento=_documento(toma),
        tomador_nome=_texto(toma, "xNome"),
        descricao=_texto(serv, "xDescServ")[:300],
        codigo_servico=f"{ctrib[:2]}.{ctrib[2:4]}" if len(ctrib) >= 4 else ctrib,
        valor_servico=_valor(vals_dps, "vServPrest", "vServ"),
        aliquota_iss=_valor(trib_mun, "pAliq") or _valor(vals_nfse, "pAliqAplic"),
        iss_calculado=_valor(vals_nfse, "vISSQN"),
        iss_retido=_texto(trib_mun, "tpRetISSQN") in ("2", "3"),
        irrf=_valor(trib_fed, "vRetIRRF"),
        csrf_total=_valor(trib_fed, "vRetCSLL"),
        inss=_valor(trib_fed, "vRetCP"),
        valor_liquido_xml=_valor(vals_nfse, "vLiq"),
        cbs=_valor(tot, "gCBS", "vCBS"),
        ibs=_valor(tot, "gIBS", "vIBSTot"),
    )
    if nota.valor_servico <= 0:
        raise ValueError("A NFS-e não tem valor do serviço (vServ).")
    if not nota.prestador_documento:
        raise ValueError("A NFS-e não identifica o CNPJ/CPF do prestador.")
    if nota.iss_retido and nota.iss_calculado == 0:
        nota.iss_calculado = (nota.valor_servico * nota.aliquota_iss / 100).quantize(CENTAVO, ROUND_HALF_UP)
        nota.avisos.append("ISS retido sem vISSQN na nota: calculado pela alíquota informada.")
    if nota.valor_liquido_xml:
        liquido = nota.calculo().valor_liquido
        if liquido != nota.valor_liquido_xml:
            nota.avisos.append(
                f"O líquido calculado ({liquido}) difere do vLiq da nota ({nota.valor_liquido_xml}). "
                "Pode haver desconto ou dedução na nota: confira antes de gravar."
            )
    return nota
