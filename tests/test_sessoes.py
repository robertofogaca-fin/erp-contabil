from datetime import timedelta

from erp import auth, sessoes
from erp.models import Sessao


def test_sessao_valida_e_guarda_so_o_hash(s, admin):
    token = sessoes.criar(s, admin.id)
    assert sessoes.validar(s, token).id == admin.id
    guardado = s.query(Sessao).one()
    assert guardado.token_hash != token and len(guardado.token_hash) == 64


def test_token_invalido_ou_vazio(s, admin):
    sessoes.criar(s, admin.id)
    assert sessoes.validar(s, "token-inventado") is None
    assert sessoes.validar(s, None) is None


def test_logout_revoga(s, admin):
    token = sessoes.criar(s, admin.id)
    sessoes.revogar(s, token)
    assert sessoes.validar(s, token) is None


def test_sessao_expira(s, admin):
    token = sessoes.criar(s, admin.id, duracao=timedelta(seconds=-1))
    assert sessoes.validar(s, token) is None


def test_troca_de_senha_derruba_as_outras_sessoes(s, admin):
    atual = sessoes.criar(s, admin.id)
    outra = sessoes.criar(s, admin.id)
    sessoes.revogar_do_usuario(s, admin.id, exceto_token=atual)
    assert sessoes.validar(s, atual) is not None
    assert sessoes.validar(s, outra) is None


def test_usuario_desativado_perde_a_sessao(s, admin):
    u = auth.criar_usuario(s, "ana", "Ana", "senha-forte-456", "contador", admin.id)
    token = sessoes.criar(s, u.id)
    auth.definir_ativo(s, u.id, False, admin.id)
    assert sessoes.validar(s, token) is None
