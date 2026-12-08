"""Cadastro de fornecedores e clientes, com validação de CNPJ/CPF."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from erp.auditoria import registrar
from erp.models import Parceiro


def so_digitos(doc: str) -> str:
    return re.sub(r"\D", "", doc or "")


def _dv(numeros: str, pesos: list[int]) -> int:
    resto = sum(int(n) * p for n, p in zip(numeros, pesos)) % 11
    return 0 if resto < 2 else 11 - resto


def cnpj_valido(cnpj: str) -> bool:
    c = so_digitos(cnpj)
    if len(c) != 14 or len(set(c)) == 1:
        return False
    p1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    d1 = _dv(c[:12], p1)
    d2 = _dv(c[:12] + str(d1), [6] + p1)
    return c[-2:] == f"{d1}{d2}"


def cpf_valido(cpf: str) -> bool:
    c = so_digitos(cpf)
    if len(c) != 11 or len(set(c)) == 1:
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
