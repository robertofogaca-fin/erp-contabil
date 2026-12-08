import pytest

from erp import contas


@pytest.mark.parametrize(
    "codigo, esperado",
    [
        ("1.0.0.00.00", "1"),
        ("1.1.0.00.00", "1.1"),
        ("1.1.1.00.00", "1.1.1"),
        ("8.1.7.10.00", "8.1.7.10"),
        ("1.1.1.00.00-9", "1.1.1"),  # dígito verificador do COSIF é ignorado
    ],
)
def test_chave_hierarquica(codigo, esperado):
    assert contas.chave(codigo) == esperado


def test_descendencia():
    assert contas.eh_descendente("1.1.1.00.00", "1.0.0.00.00")
    assert contas.eh_descendente("1.1.1.00.00", "1.1.1.00.00")
    assert not contas.eh_descendente("1.1.1.00.00", "1.2.0.00.00")
    # "1.1.10" não é filha de "1.1.1"
    assert not contas.eh_descendente("1.1.10.00.00", "1.1.1.00.00")


def test_plano_padrao_carrega(plano):
    assert "1.1.1.00.00" in plano
    assert plano["1.1.0.00.00"].analitica is False
    assert plano["1.1.1.00.00"].analitica is True


def test_nao_cria_subconta_de_analitica(s, plano):
    with pytest.raises(ValueError, match="analítica"):
        contas.criar_conta(s, "1.1.1.10.00", "Caixa filial", "D", True)


def test_nao_cria_analitica_com_filhos(s, plano):
    with pytest.raises(ValueError, match="sintética"):
        contas.criar_conta(s, "8.1.7.00.00-1", "Duplicada", "D", True)


def test_importa_csv_ignorando_existentes(s, plano):
    csv = "codigo;nome;natureza;analitica\n1.1.1.00.00;Caixa;D;S\n1.8.9.90.00;Teste;D;S\n"
    criadas, erros = contas.importar_csv(s, csv)
    # 1.8.9.00.00 é analítica no plano padrão, então a subconta é recusada
    assert criadas == 0
    assert len(erros) == 1


def test_importa_csv_com_virgula(s, admin):
    csv = "codigo,nome,natureza,analitica\n1.0.0.00.00,ATIVO,D,N\n1.1.0.00.00,Caixa,D,S\n"
    criadas, erros = contas.importar_csv(s, csv)
    assert (criadas, erros) == (2, [])
