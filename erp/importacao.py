"""Importação de lançamentos em lote a partir de CSV.

Cada linha é uma partida. As linhas com o mesmo identificador de lote formam um lançamento.
Os valores podem vir em duas colunas (débito e crédito) ou numa coluna de valor com outra
de natureza (D/C). Separador ; ou , e números em 1.234,56 ou 1234.56 são aceitos.

A validação é feita inteira antes de gravar. A gravação usa inserção em massa, para que
bases grandes (centenas de milhares de linhas) entrem em poucos minutos, e acontece numa
única transação: ou entra tudo o que foi aprovado, ou nada.
"""

from __future__ import annotations

import io
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Callable

import pandas as pd
from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from erp.auditoria import registrar
from erp.contas import chave
from erp.lancamentos import data_fechada_ate
from erp.models import Conta, Lancamento, Partida

CAMPOS = {
    "lote": "Identificador do lançamento (linhas com o mesmo lote formam um lançamento)",
    "data": "Data do lançamento",
    "historico": "Histórico (opcional)",
    "conta": "Código da conta analítica",
    "debito": "Valor a débito",
    "credito": "Valor a crédito",
    "valor": "Valor (quando há uma coluna de natureza D/C)",
    "natureza": "Natureza D ou C (quando há uma coluna única de valor)",
}

# Nomes de coluna reconhecidos automaticamente (sem acento, minúsculas).
APELIDOS = {
    "lote": ["lote", "lancamento", "id_lancamento", "id_lanc", "num_lancamento", "numero_lancamento",
             "documento", "doc", "partida_dobrada", "id"],
    "data": ["data", "data_lancamento", "dt", "dt_lancamento", "data_contabil"],
    "historico": ["historico", "hist", "descricao", "complemento"],
    "conta": ["conta", "codigo", "codigo_conta", "conta_contabil", "conta_cosif", "cosif"],
    "debito": ["debito", "valor_debito", "vl_debito"],
    "credito": ["credito", "valor_credito", "vl_credito"],
    "valor": ["valor", "vl", "montante", "valor_lancamento"],
    "natureza": ["natureza", "dc", "d_c", "tipo", "ind_dc", "sinal"],
}

MODELO_CSV = (
    "lote;data;historico;conta;debito;credito\n"
    "1;02/01/2026;Integralização de capital;1.1.2.00.00;100000,00;\n"
    "1;02/01/2026;Integralização de capital;6.1.1.00.00;;100000,00\n"
    "2;10/01/2026;Tarifas do mês;1.1.2.00.00;30000,00;\n"
    "2;10/01/2026;Tarifas do mês;7.1.7.00.00;;30000,00\n"
)

MAX_ERROS = 200


def _sem_acento(txt: str) -> str:
    n = unicodedata.normalize("NFKD", str(txt))
    return "".join(c for c in n if not unicodedata.combining(c)).strip().lower().replace(" ", "_")


def ler_csv(conteudo: bytes | str) -> pd.DataFrame:
    """Lê o arquivo como texto (tudo string), detectando o separador."""
    if isinstance(conteudo, bytes):
        try:
            conteudo = conteudo.decode("utf-8-sig")
        except UnicodeDecodeError:
            conteudo = conteudo.decode("latin-1")
    primeira = conteudo.split("\n", 1)[0]
    sep = ";" if primeira.count(";") >= primeira.count(",") else ","
    df = pd.read_csv(io.StringIO(conteudo), sep=sep, dtype=str, keep_default_na=False)
    if df.empty:
        raise ValueError("O arquivo não tem linhas de dados.")
    return df


def sugerir_mapeamento(colunas: list[str]) -> dict[str, str | None]:
    """Associa cada campo esperado a uma coluna do arquivo, pelo nome."""
    normal = {_sem_acento(c): c for c in colunas}
    return {campo: next((normal[a] for a in apelidos if a in normal), None) for campo, apelidos in APELIDOS.items()}


def _centavos(serie: pd.Series) -> pd.Series:
    """Converte textos como '1.234,56', '1234.56', '-10' ou '' em centavos (Int64; NA = inválido)."""
    txt = serie.astype(str).str.strip().str.replace(r"[R$\s]", "", regex=True)
    com_virgula = txt.str.contains(",", regex=False)
    txt = txt.where(~com_virgula, txt.str.replace(".", "", regex=False).str.replace(",", ".", regex=False))
    txt = txt.replace("", "0")
    num = pd.to_numeric(txt, errors="coerce")
    return (num * 100).round().astype("Int64")


def _datas(serie: pd.Series) -> pd.Series:
    txt = serie.astype(str).str.strip()
    iso = pd.to_datetime(txt, format="%Y-%m-%d", errors="coerce")
    br = pd.to_datetime(txt, format="%d/%m/%Y", errors="coerce")
    return iso.fillna(br).dt.date


@dataclass
class Validacao:
    lancamentos: pd.DataFrame  # lote, data, historico
    partidas: pd.DataFrame  # lote, conta_id, debito_c, credito_c (centavos)
    erros: list[str] = field(default_factory=list)
    total_erros: int = 0
    lotes_com_erro: int = 0
    linhas: int = 0

    @property
    def ok(self) -> bool:
        return self.total_erros == 0

    @property
    def total_centavos(self) -> int:
        return int(self.partidas["debito_c"].sum()) if not self.partidas.empty else 0


def validar(s: Session, df: pd.DataFrame, mapa: dict[str, str | None]) -> Validacao:
    """Confere tudo e separa os lançamentos válidos dos com erro (nada é gravado aqui)."""
    for obrig in ("lote", "data", "conta"):
        if not mapa.get(obrig):
            raise ValueError(f"Indique a coluna do campo '{obrig}'.")
    duas_colunas = bool(mapa.get("debito") and mapa.get("credito"))
    valor_natureza = bool(mapa.get("valor") and mapa.get("natureza"))
    if not (duas_colunas or valor_natureza):
        raise ValueError("Indique as colunas de débito e crédito, ou as de valor e natureza (D/C).")

    n = len(df)
    base = pd.DataFrame({"linha": range(2, n + 2)})  # linha 1 = cabeçalho
    base["lote"] = df[mapa["lote"]].astype(str).str.strip().values
    base["data"] = _datas(df[mapa["data"]]).values
    base["historico"] = (
        df[mapa["historico"]].astype(str).str.strip().str.slice(0, 300).values if mapa.get("historico") else ""
    )
    base["codigo"] = df[mapa["conta"]].astype(str).str.strip().values
    if duas_colunas:
        base["debito_c"] = _centavos(df[mapa["debito"]]).values
        base["credito_c"] = _centavos(df[mapa["credito"]]).values
    else:
        valor = _centavos(df[mapa["valor"]]).values
        nat = df[mapa["natureza"]].astype(str).str.strip().str.upper().str[:1].values
        base["natureza"] = nat
        base["debito_c"] = pd.array([v if x == "D" else 0 for v, x in zip(valor, nat)], dtype="Int64")
        base["credito_c"] = pd.array([v if x == "C" else 0 for v, x in zip(valor, nat)], dtype="Int64")

    # Contas: casa pelo código exato e, se não achar, pela chave (ignora dígito verificador).
    contas = list(s.scalars(select(Conta)))
    por_codigo = {c.codigo: c for c in contas}
    por_chave = {chave(c.codigo): c for c in contas}
    cache: dict[str, Conta | None] = {}
    for cod in base["codigo"].unique():
        cache[cod] = por_codigo.get(cod) or por_chave.get(chave(cod)) if cod else None
    base["conta_id"] = base["codigo"].map(lambda c: cache[c].id if cache[c] else None)

    # Erros: conta-se tudo, mas só as primeiras mensagens são guardadas (bases grandes).
    mensagens: list[tuple[int, str, str]] = []
    lotes_ruins: set[str] = set()
    total = 0

    def marcar(mask, msg_fn: Callable[[pd.Series], str], quadro: pd.DataFrame | None = None) -> None:
        nonlocal total
        q = base if quadro is None else quadro
        sel = q[mask]
        if sel.empty:
            return
        total += len(sel)
        lotes_ruins.update(sel["lote"].tolist())
        for _, r in sel.head(MAX_ERROS).iterrows():
            mensagens.append((int(r["linha"]), r["lote"], msg_fn(r)))

    marcar(base["lote"] == "", lambda r: "lote vazio")
    marcar(base["data"].isna(), lambda r: "data inválida (use DD/MM/AAAA ou AAAA-MM-DD)")
    marcar(base["conta_id"].isna(), lambda r: f"conta '{r['codigo']}' não existe no plano")
    sinteticas = {cod for cod, c in cache.items() if c and not c.analitica}
    inativas = {cod for cod, c in cache.items() if c and not c.ativa}
    marcar(base["codigo"].isin(sinteticas), lambda r: f"conta {r['codigo']} é sintética")
    marcar(base["codigo"].isin(inativas), lambda r: f"conta {r['codigo']} está inativa")
    marcar(base["debito_c"].isna() | base["credito_c"].isna(), lambda r: "valor inválido")
    if valor_natureza:
        marcar(~base["natureza"].isin(["D", "C"]), lambda r: f"natureza '{r['natureza']}' (use D ou C)")
    d, c = base["debito_c"].fillna(0), base["credito_c"].fillna(0)
    marcar((d < 0) | (c < 0), lambda r: "valor negativo")
    marcar((d > 0) & (c > 0), lambda r: "débito e crédito na mesma linha")
    marcar((d == 0) & (c == 0) & base["debito_c"].notna() & base["credito_c"].notna(), lambda r: "linha sem valor")

    limite = data_fechada_ate(s)
    if limite:
        dentro = base["data"].map(lambda x: x is not None and not pd.isna(x) and x <= limite)
        marcar(dentro, lambda r: f"data dentro do período fechado (até {limite:%d/%m/%Y})")

    # Regras por lançamento (vetorizadas)
    resumo = (
        base.assign(d=d, c=c)
        .groupby("lote", sort=False)
        .agg(qtd=("linha", "size"), d=("d", "sum"), c=("c", "sum"), datas=("data", "nunique"), linha=("linha", "min"))
        .reset_index()
    )
    marcar(resumo["qtd"] < 2, lambda r: "lançamento com uma só partida", resumo)
    marcar(resumo["d"] != resumo["c"],
           lambda r: f"desbalanceado: D {r['d'] / 100:,.2f} x C {r['c'] / 100:,.2f}", resumo)
    marcar(resumo["datas"] > 1, lambda r: "linhas do mesmo lote com datas diferentes", resumo)

    mensagens.sort()
    validos = base[~base["lote"].isin(lotes_ruins)]
    lancs = validos.groupby("lote", sort=False).agg(data=("data", "first"), historico=("historico", "first")).reset_index()
    lancs["historico"] = lancs["historico"].where(lancs["historico"] != "", "Importação de lançamentos")
    partidas = validos[["lote", "conta_id", "debito_c", "credito_c"]].copy()
    partidas["debito_c"] = partidas["debito_c"].fillna(0)
    partidas["credito_c"] = partidas["credito_c"].fillna(0)

    return Validacao(
        lancamentos=lancs,
        partidas=partidas,
        erros=[f"Linha {ln} (lote {lote}): {msg}" for ln, lote, msg in mensagens[:MAX_ERROS]],
        total_erros=total,
        lotes_com_erro=len(lotes_ruins),
        linhas=n,
    )


def gravar(
    s: Session,
    v: Validacao,
    usuario_id: int,
    nome_arquivo: str = "",
    progresso: Callable[[float], None] | None = None,
    bloco: int = 5000,
) -> int:
    """Grava os lançamentos válidos em massa. Retorna quantos foram criados."""
    if v.lancamentos.empty:
        raise ValueError("Não há lançamentos válidos para importar.")
    lotes = list(v.lancamentos["lote"])
    registros = [
        {"data": dt, "historico": h, "criado_por": usuario_id}
        for dt, h in zip(v.lancamentos["data"], v.lancamentos["historico"])
    ]
    ids: list[int] = []
    total_passos = len(registros) + len(v.partidas)
    for i in range(0, len(registros), bloco):
        res = s.execute(
            insert(Lancamento).returning(Lancamento.id, sort_by_parameter_order=True),
            registros[i : i + bloco],
        )
        ids.extend(res.scalars().all())
        if progresso:
            progresso(min(len(ids), total_passos) / total_passos)
    id_do_lote = dict(zip(lotes, ids))

    cem = Decimal(100)
    linhas = [
        {
            "lancamento_id": id_do_lote[lote],
            "conta_id": int(conta),
            "debito": Decimal(int(dc)) / cem,
            "credito": Decimal(int(cc)) / cem,
        }
        for lote, conta, dc, cc in zip(v.partidas["lote"], v.partidas["conta_id"], v.partidas["debito_c"], v.partidas["credito_c"])
    ]
    for i in range(0, len(linhas), bloco):
        s.execute(insert(Partida), linhas[i : i + bloco])
        if progresso:
            progresso(min(len(ids) + i + bloco, total_passos) / total_passos)

    registrar(
        s, usuario_id, "importacao_lancamentos",
        f"{nome_arquivo}: {len(ids)} lançamentos, {len(linhas)} partidas, "
        f"total {v.total_centavos / 100:.2f}; {v.lotes_com_erro} lotes ignorados por erro",
    )
    return len(ids)


def periodo(v: Validacao) -> tuple[date, date] | None:
    if v.lancamentos.empty:
        return None
    return min(v.lancamentos["data"]), max(v.lancamentos["data"])
