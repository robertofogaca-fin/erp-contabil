"""Registro na trilha de auditoria."""

from __future__ import annotations

from sqlalchemy.orm import Session

from erp.models import Auditoria


def registrar(s: Session, usuario_id: int | None, acao: str, detalhe: str) -> None:
    s.add(Auditoria(usuario_id=usuario_id, acao=acao, detalhe=detalhe[:500]))
