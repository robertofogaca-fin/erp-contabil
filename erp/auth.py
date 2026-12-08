"""Usuários, senhas (bcrypt) e perfis de acesso."""

from __future__ import annotations

import bcrypt
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from erp.auditoria import registrar
from erp.models import Usuario

PERFIS = ("admin", "contador", "leitor")
SENHA_MINIMA = 8

# O que cada perfil pode fazer.
PERMISSOES = {
    "admin": {"ver", "lancar", "estornar", "plano", "fechar", "usuarios"},
    "contador": {"ver", "lancar", "estornar"},
    "leitor": {"ver"},
}


class ErroAutenticacao(ValueError):
    pass


def gerar_hash(senha: str) -> str:
    return bcrypt.hashpw(senha.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def confere_senha(senha: str, senha_hash: str) -> bool:
    try:
        return bcrypt.checkpw(senha.encode("utf-8"), senha_hash.encode("utf-8"))
    except ValueError:
        return False


def pode(usuario: Usuario, permissao: str) -> bool:
    return permissao in PERMISSOES.get(usuario.perfil, set())


def existe_usuario(s: Session) -> bool:
    return (s.scalar(select(func.count(Usuario.id))) or 0) > 0


def criar_usuario(
    s: Session,
    login: str,
    nome: str,
    senha: str,
    perfil: str,
    criado_por: int | None = None,
) -> Usuario:
    login = login.strip().lower()
    if not login or not nome.strip():
        raise ValueError("Login e nome são obrigatórios.")
    if perfil not in PERFIS:
        raise ValueError(f"Perfil inválido: {perfil}.")
    if len(senha) < SENHA_MINIMA:
        raise ValueError(f"A senha precisa ter pelo menos {SENHA_MINIMA} caracteres.")
    if s.scalar(select(Usuario).where(Usuario.login == login)):
        raise ValueError(f"Já existe um usuário com o login '{login}'.")
    u = Usuario(login=login, nome=nome.strip(), senha_hash=gerar_hash(senha), perfil=perfil)
    s.add(u)
    s.flush()
    registrar(s, criado_por, "usuario_criado", f"{login} ({perfil})")
    return u


def autenticar(s: Session, login: str, senha: str) -> Usuario:
    u = s.scalar(select(Usuario).where(Usuario.login == login.strip().lower()))
    # Mesma mensagem para login inexistente e senha errada: não revela quais logins existem.
    if u is None or not u.ativo or not confere_senha(senha, u.senha_hash):
        registrar(s, u.id if u else None, "login_falhou", login.strip().lower())
        raise ErroAutenticacao("Login ou senha inválidos.")
    registrar(s, u.id, "login", u.login)
    return u


def trocar_senha(s: Session, usuario: Usuario, senha_atual: str, nova: str) -> None:
    if not confere_senha(senha_atual, usuario.senha_hash):
        raise ErroAutenticacao("Senha atual incorreta.")
    if len(nova) < SENHA_MINIMA:
        raise ValueError(f"A senha precisa ter pelo menos {SENHA_MINIMA} caracteres.")
    u = s.get(Usuario, usuario.id)
    u.senha_hash = gerar_hash(nova)
    registrar(s, u.id, "senha_trocada", u.login)


def definir_ativo(s: Session, usuario_id: int, ativo: bool, por: int) -> None:
    u = s.get(Usuario, usuario_id)
    if u is None:
        raise ValueError("Usuário não encontrado.")
    if u.id == por and not ativo:
        raise ValueError("Você não pode desativar o seu próprio usuário.")
    u.ativo = ativo
    if not ativo:
        from erp.sessoes import revogar_do_usuario

        revogar_do_usuario(s, u.id)
    registrar(s, por, "usuario_ativado" if ativo else "usuario_desativado", u.login)
