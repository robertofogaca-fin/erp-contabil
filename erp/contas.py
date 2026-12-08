"""Plano de contas: hierarquia pelo código, cadastro e importação de CSV.

A hierarquia vem do próprio código. "1.1.0.00.00" vira a chave "1.1" (zeros à direita
são descartados); "1.1.1.00.00" vira "1.1.1" e, por isso, é filha de "1.1".
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from erp.auditoria import registrar
from erp.models import Conta

PLANO_PADRAO = Path(__file__).parent / "dados" / "plano_contas_padrao.csv"

# Primeiro dígito do código -> grupo contábil (estrutura do COSIF).
GRUPOS = {
    "1": "Ativo",  # Circulante e realizável a longo prazo
    "2": "Ativo",  # Permanente
    "3": "Compensação",
    "4": "Passivo",  # Circulante e exigível a longo prazo
    "5": "Passivo",  # Resultados de exercícios futuros
    "6": "Patrimônio Líquido",
    "7": "Receita",
    "8": "Despesa",
    "9": "Compensação",
}


def chave(codigo: str) -> str:
    """Chave hierárquica do código: segmentos finais zerados são removidos."""
    partes = codigo.strip().split("-")[0].split(".")
    while len(partes) > 1 and set(partes[-1]) == {"0"}:
        partes.pop()
    return ".".join(partes)


def nivel(codigo: str) -> int:
    return len(chave(codigo).split("."))


def eh_descendente(codigo: str, codigo_pai: str) -> bool:
    """True se `codigo` é o próprio `codigo_pai` ou está abaixo dele."""
    k, kp = chave(codigo), chave(codigo_pai)
    return k == kp or k.startswith(kp + ".")


def grupo(codigo: str) -> str:
    return GRUPOS.get(codigo.strip()[:1], "Outros")


def criar_conta(
    s: Session,
    codigo: str,
    nome: str,
    natureza: str,
    analitica: bool,
    usuario_id: int | None = None,
) -> Conta:
    codigo, nome, natureza = codigo.strip(), nome.strip(), natureza.strip().upper()
    if not codigo or not nome:
        raise ValueError("Código e nome são obrigatórios.")
    if natureza not in ("D", "C"):
        raise ValueError("Natureza deve ser D (devedora) ou C (credora).")
    if not all(p.isdigit() for p in codigo.split("-")[0].split(".")):
        raise ValueError("O código deve ter só números separados por ponto (ex.: 1.1.1.00.00).")
    if s.scalar(select(Conta).where(Conta.codigo == codigo)):
        raise ValueError(f"Já existe a conta {codigo}.")
    for outra in s.scalars(select(Conta)):
        if outra.analitica and eh_descendente(codigo, outra.codigo):
            raise ValueError(
                f"{codigo} ficaria abaixo de {outra.codigo}, que é analítica. "
                "Só contas sintéticas podem ter subcontas."
            )
        if analitica and eh_descendente(outra.codigo, codigo):
            raise ValueError(
                f"{codigo} já tem subconta ({outra.codigo}); cadastre-a como sintética."
            )
    c = Conta(codigo=codigo, nome=nome, natureza=natureza, analitica=analitica)
    s.add(c)
    s.flush()
    registrar(s, usuario_id, "conta_criada", f"{codigo} {nome}")
    return c


def listar(s: Session, so_analiticas: bool = False, so_ativas: bool = True) -> list[Conta]:
    q = select(Conta).order_by(Conta.codigo)
    if so_analiticas:
        q = q.where(Conta.analitica.is_(True))
    if so_ativas:
        q = q.where(Conta.ativa.is_(True))
    return list(s.scalars(q))


def importar_csv(s: Session, conteudo: str, usuario_id: int | None = None) -> tuple[int, list[str]]:
    """Importa contas de um CSV com colunas codigo;nome;natureza;analitica (S/N).

    Contas já existentes são ignoradas. Retorna (quantidade criada, mensagens de erro).
    """
    amostra = conteudo[:2000]
    sep = ";" if amostra.count(";") >= amostra.count(",") else ","
    leitor = csv.DictReader(io.StringIO(conteudo), delimiter=sep)
    obrigatorias = {"codigo", "nome", "natureza", "analitica"}
    if not leitor.fieldnames or not obrigatorias <= {c.strip().lower() for c in leitor.fieldnames}:
        raise ValueError("O CSV precisa das colunas: codigo, nome, natureza, analitica.")

    existentes = {c for c in s.scalars(select(Conta.codigo))}
    criadas, erros = 0, []
    for i, linha in enumerate(leitor, start=2):
        linha = {k.strip().lower(): (v or "").strip() for k, v in linha.items() if k}
        if linha["codigo"] in existentes:
            continue
        try:
            criar_conta(
                s,
                linha["codigo"],
                linha["nome"],
                linha["natureza"],
                linha["analitica"].upper() in ("S", "SIM", "1", "TRUE"),
                usuario_id,
            )
            existentes.add(linha["codigo"])
            criadas += 1
        except ValueError as e:
            erros.append(f"Linha {i}: {e}")
    return criadas, erros


def carregar_plano_padrao(s: Session, usuario_id: int | None = None) -> int:
    criadas, erros = importar_csv(s, PLANO_PADRAO.read_text(encoding="utf-8"), usuario_id)
    if erros:
        raise ValueError("Erro no plano padrão: " + "; ".join(erros))
    return criadas
