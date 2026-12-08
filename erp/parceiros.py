"""Cadastro de fornecedores e clientes, com validação de CNPJ/CPF."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from erp.auditoria import registrar
from erp.models import Parceiro


def so_digitos(doc: str) -> str:
    """Tira a pontuação e mantém letras e números (o CNPJ pode ser alfanumérico desde 2026)."""
    return re.sub(r"[^0-9A-Za-z]", "", doc or "").upper()


def _dv(caracteres: str, pesos: list[int]) -> int:
    # No CNPJ alfanumérico, cada caractere vale o código ASCII menos 48 (dígitos continuam 0 a 9).
    resto = sum((ord(ch) - 48) * p for ch, p in zip(caracteres, pesos)) % 11
    return 0 if resto < 2 else 11 - resto


def cnpj_valido(cnpj: str) -> bool:
    c = so_digitos(cnpj)
    if len(c) != 14 or len(set(c)) == 1:
        return False
    if not re.fullmatch(r"[0-9A-Z]{12}[0-9]{2}", c):
        return False
    p1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    d1 = _dv(c[:12], p1)
    d2 = _dv(c[:12] + str(d1), [6] + p1)
    return c[-2:] == f"{d1}{d2}"


def cpf_valido(cpf: str) -> bool:
    c = so_digitos(cpf)
    if len(c) != 11 or not c.isdigit() or len(set(c)) == 1:
        return False
    d1 = _dv(c[:9], list(range(10, 1, -1)))
    d2 = _dv(c[:9] + str(d1), list(range(11, 1, -1)))
    return c[-2:] == f"{d1}{d2}"


def formatar_documento(doc: str) -> str:
    c = so_digitos(doc)
    if len(c) == 14:
        return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"
    if len(c) == 11:
        return f"{c[:3]}.{c[3:6]}.{c[6:9]}-{c[9:]}"
    return c


def criar_parceiro(
    s: Session, documento: str, nome: str, fornecedor: bool, cliente: bool, usuario_id: int | None = None
) -> Parceiro:
    doc = so_digitos(documento)
    nome = (nome or "").strip()
    if not nome:
        raise ValueError("O nome é obrigatório.")
    if not (fornecedor or cliente):
        raise ValueError("Marque fornecedor, cliente ou os dois.")
    if not (cnpj_valido(doc) or cpf_valido(doc)):
        raise ValueError("CNPJ/CPF inválido (confira os dígitos verificadores).")
    if s.scalar(select(Parceiro).where(Parceiro.documento == doc)):
        raise ValueError(f"Já existe parceiro com o documento {formatar_documento(doc)}.")
    p = Parceiro(documento=doc, nome=nome, fornecedor=fornecedor, cliente=cliente)
    s.add(p)
    s.flush()
    registrar(s, usuario_id, "parceiro_criado", f"{formatar_documento(doc)} {nome}")
    return p


def listar(s: Session, fornecedores: bool | None = None, clientes: bool | None = None) -> list[Parceiro]:
    q = select(Parceiro).where(Parceiro.ativo.is_(True)).order_by(Parceiro.nome)
    if fornecedores:
        q = q.where(Parceiro.fornecedor.is_(True))
    if clientes:
        q = q.where(Parceiro.cliente.is_(True))
    return list(s.scalars(q))


def garantir(
    s: Session, documento: str, nome: str, fornecedor: bool = False, cliente: bool = False,
    usuario_id: int | None = None,
) -> tuple[Parceiro, bool]:
    """Devolve o parceiro do documento, criando-o (ou marcando o papel) se preciso.

    Retorna (parceiro, criado_agora).
    """
    p = s.scalar(select(Parceiro).where(Parceiro.documento == so_digitos(documento)))
    if p is None:
        return criar_parceiro(s, documento, nome or "Sem nome", fornecedor, cliente, usuario_id), True
    if fornecedor and not p.fornecedor:
        p.fornecedor = True
        registrar(s, usuario_id, "parceiro_alterado", f"{p.nome} marcado como fornecedor")
    if cliente and not p.cliente:
        p.cliente = True
        registrar(s, usuario_id, "parceiro_alterado", f"{p.nome} marcado como cliente")
    return p, False
