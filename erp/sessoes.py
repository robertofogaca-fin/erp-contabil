"""Sessões de login persistentes (para o login sobreviver ao F5).

O navegador guarda um token aleatório num cookie; o banco guarda só o hash SHA-256 dele.
Quem copiar o banco não consegue montar um cookie válido, e o logout revoga a sessão
no servidor, então um cookie antigo deixa de valer mesmo que continue no navegador.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from erp.models import Sessao, Usuario

NOME_COOKIE = "erp_sessao"
DURACAO = timedelta(hours=12)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _utc(dt: datetime) -> datetime:
    # SQLite devolve datas sem fuso; o app grava sempre em UTC.
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def criar(s: Session, usuario_id: int, duracao: timedelta = DURACAO) -> str:
    """Cria a sessão e devolve o token em texto (só ele vai para o cookie)."""
    token = secrets.token_urlsafe(32)
    s.add(Sessao(token_hash=_hash(token), usuario_id=usuario_id, expira_em=_agora() + duracao))
    s.flush()
    return token


def validar(s: Session, token: str | None) -> Usuario | None:
    if not token:
        return None
    sessao = s.scalar(select(Sessao).where(Sessao.token_hash == _hash(token)))
    if sessao is None or sessao.revogada or _utc(sessao.expira_em) <= _agora():
        return None
    usuario = s.get(Usuario, sessao.usuario_id)
    if usuario is None or not usuario.ativo:
        return None
    return usuario


def revogar(s: Session, token: str | None) -> None:
    if token:
        s.execute(update(Sessao).where(Sessao.token_hash == _hash(token)).values(revogada=True))


def revogar_do_usuario(s: Session, usuario_id: int, exceto_token: str | None = None) -> None:
    """Derruba as sessões do usuário (ex.: troca de senha), menos a atual."""
    q = update(Sessao).where(Sessao.usuario_id == usuario_id, Sessao.revogada.is_(False))
    if exceto_token:
        q = q.where(Sessao.token_hash != _hash(exceto_token))
    s.execute(q.values(revogada=True))
