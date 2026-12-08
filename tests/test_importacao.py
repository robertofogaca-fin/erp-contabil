import time
from datetime import date
from decimal import Decimal

import pytest

from erp import importacao as I
from erp import relatorios as R
from erp.lancamentos import fechar_periodo
from erp.models import Auditoria, Lancamento, Partida


def importar(s, admin, texto):
    df = I.ler_csv(texto.encode("utf-8"))
    v = I.validar(s, df, I.sugerir_mapeamento(list(df.columns)))
    return v


def test_modelo_importa_e_balancete_fecha(s, plano, admin):
    v = importar(s, admin, I.MODELO_CSV)
    assert v.ok and len(v.lancamentos) == 2 and len(v.partidas) == 4
    assert v.total_centavos == 13_000_000
    assert I.gravar(s, v, admin.id, "modelo.csv") == 2
    bal = R.balancete(s, date(2026, 1, 1), date(2026, 1, 31)).set_index("codigo")
    assert bal.loc["1.1.2.00.00", "saldo_atual"] == Decimal("130000.00")
    assert s.query(Auditoria).filter_by(acao="importacao_lancamentos").count() == 1


def test_layout_valor_e_natureza_com_virgula(s, plano, admin):
    texto = (
        "id_lancamento,data_lancamento,conta_cosif,valor,dc,descricao\n"
        "A,2026-03-01,1.1.2.00.00,1234.56,D,Venda\n"
        "A,2026-03-01,7.1.9.00.00,1234.56,C,Venda\n"
    )
    v = importar(s, admin, texto)
    assert v.ok, v.erros
    I.gravar(s, v, admin.id)
    p = s.query(Partida).all()
    assert sorted((x.debito, x.credito) for x in p) == [
        (Decimal("0.00"), Decimal("1234.56")), (Decimal("1234.56"), Decimal("0.00"))
    ]
    assert s.query(Lancamento).one().historico == "Venda"


def test_conta_com_digito_verificador_do_cosif(s, plano, admin):
    texto = "lote;data;conta;debito;credito\n1;05/02/2026;1.1.2.00.00-2;10,00;\n1;05/02/2026;6.1.1.00.00-1;;10,00\n"
    v = importar(s, admin, texto)
    assert v.ok, v.erros


def test_erros_sao_apontados_por_linha(s, plano, admin):
    texto = (
        "lote;data;conta;debito;credito\n"
        "1;05/02/2026;1.1.2.00.00;100,00;\n"
        "1;05/02/2026;6.1.1.00.00;;99,00\n"          # desbalanceado
        "2;31/02/2026;1.1.2.00.00;10,00;\n"          # data inválida
        "2;31/02/2026;9.9.9.00.00;;10,00\n"          # conta inexistente
        "3;05/02/2026;1.1.0.00.00;10,00;\n"          # sintética
        "3;05/02/2026;6.1.1.00.00;;10,00\n"
        "4;05/02/2026;1.1.2.00.00;5,00;5,00\n"       # débito e crédito
        "4;05/02/2026;6.1.1.00.00;;0\n"
        "5;05/02/2026;1.1.2.00.00;50,00;\n"          # válido
        "5;05/02/2026;6.1.1.00.00;;50,00\n"
    )
    v = importar(s, admin, texto)
    assert not v.ok
    assert v.lotes_com_erro == 4
    texto_erros = " | ".join(v.erros)
    for trecho in ("desbalanceado", "data inválida", "9.9.9.00.00", "sintética", "mesma linha"):
        assert trecho in texto_erros
    # só o lote 5 é aproveitável
    assert list(v.lancamentos["lote"]) == ["5"]
    I.gravar(s, v, admin.id)
    assert s.query(Lancamento).count() == 1


def test_periodo_fechado(s, plano, admin):
    fechar_periodo(s, date(2026, 1, 31), admin.id)
    v = importar(s, admin, I.MODELO_CSV)
    assert v.lotes_com_erro == 2 and "período fechado" in v.erros[0]


def test_colunas_obrigatorias(s, plano, admin):
    df = I.ler_csv(b"x;y\n1;2\n")
    with pytest.raises(ValueError, match="lote"):
        I.validar(s, df, I.sugerir_mapeamento(list(df.columns)))


def test_volume_100_mil_partidas(s, plano, admin):
    linhas = ["lote;data;historico;conta;debito;credito"]
    for i in range(50_000):
        dia = 1 + i % 28
        linhas.append(f"{i};{dia:02d}/04/2026;Lote {i};1.1.2.00.00;{i % 997 + 1},25;")
        linhas.append(f"{i};{dia:02d}/04/2026;Lote {i};7.1.7.00.00;;{i % 997 + 1},25")
    inicio = time.perf_counter()
    v = importar(s, admin, "\n".join(linhas))
    assert v.ok
    I.gravar(s, v, admin.id)
    s.commit()
    duracao = time.perf_counter() - inicio
    assert s.query(Partida).count() == 100_000
    deb, cred = R.totais_balancete(R.balancete(s, date(2026, 4, 1), date(2026, 4, 30)))
    assert deb == cred
    assert duracao < 120, f"importação lenta: {duracao:.1f}s"
