import pytest

from erp import auth


def test_senha_guardada_com_hash(s, admin):
    assert admin.senha_hash != "senha-forte-123"
    assert auth.confere_senha("senha-forte-123", admin.senha_hash)


def test_autentica_e_rejeita_senha_errada(s, admin):
    assert auth.autenticar(s, "ADMIN ", "senha-forte-123").id == admin.id
    with pytest.raises(auth.ErroAutenticacao):
        auth.autenticar(s, "admin", "errada")
    with pytest.raises(auth.ErroAutenticacao):
        auth.autenticar(s, "nao-existe", "qualquer")


def test_usuario_inativo_nao_entra(s, admin):
    u = auth.criar_usuario(s, "ana", "Ana", "senha-forte-456", "contador", admin.id)
    auth.definir_ativo(s, u.id, False, admin.id)
    with pytest.raises(auth.ErroAutenticacao):
        auth.autenticar(s, "ana", "senha-forte-456")


def test_regras_de_cadastro(s, admin):
    with pytest.raises(ValueError, match="pelo menos"):
        auth.criar_usuario(s, "bia", "Bia", "curta", "leitor")
    with pytest.raises(ValueError, match="Já existe"):
        auth.criar_usuario(s, "admin", "Outro", "senha-forte-789", "leitor")
    with pytest.raises(ValueError, match="Perfil"):
        auth.criar_usuario(s, "cid", "Cid", "senha-forte-789", "dono")


def test_permissoes_por_perfil(s, admin):
    leitor = auth.criar_usuario(s, "leo", "Leo", "senha-forte-000", "leitor")
    assert auth.pode(admin, "usuarios")
    assert auth.pode(leitor, "ver")
    assert not auth.pode(leitor, "lancar")


def test_nao_desativa_a_si_mesmo(s, admin):
    with pytest.raises(ValueError):
        auth.definir_ativo(s, admin.id, False, admin.id)


def test_url_do_banco_usa_psycopg():
    from erp.db import _normalizar

    assert _normalizar("postgres://u:s@h:5432/db") == "postgresql+psycopg://u:s@h:5432/db"
    assert _normalizar("postgresql://u:s@h/db") == "postgresql+psycopg://u:s@h/db"
    assert _normalizar("sqlite:///erp.db") == "sqlite:///erp.db"
