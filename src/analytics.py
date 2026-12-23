"""Cálculos financeiros e preparação dos dados dos gráficos (puro pandas; sem Streamlit/Plotly).

REGRAS FINANCEIRAS (valores em centavos, int):
  * Receitas        = Σ valor das movimentações do tipo Receita.
  * Despesas        = −Σ valor das movimentações do tipo Despesa (estornos positivos reduzem a despesa).
  * Transferências  = tratadas à parte, NUNCA somadas a receitas/despesas:
        entradas = Σ valores positivos; saídas = −Σ valores negativos; bruto = entradas + saídas;
        líquido = entradas − saídas.
  * Resultado operacional = Receitas − Despesas.
  * Variação do saldo = Σ valor de TODAS as movimentações (inclui transferências com seu sentido);
    reconcilia com o saldo do banco.
  * Evolução de gastos usa só Despesas. Saldo acumulado usa o saldo informado pelo banco
    (apenas origem 'banco'); o Excel antigo não entra na curva de saldo.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date

import pandas as pd

import config
from src.validators import collapse_spaces

COLUMNS = ["key", "id", "origem", "data", "seq", "historico", "descricao_original", "descricao_custom",
           "descricao", "valor_cents", "saldo_cents", "tipo", "categoria_id", "categoria", "status", "note"]


def build_dataframe(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame({c: pd.Series(dtype="object") for c in COLUMNS}).astype(
            {"valor_cents": "int64", "seq": "int64", "data": "datetime64[ns]"})
    df = pd.DataFrame(rows).rename(columns={"tx_date": "data", "custom_description": "descricao_custom",
                                            "tx_type": "tipo", "category_id": "categoria_id"})
    df["data"] = pd.to_datetime(df["data"])
    df["valor_cents"] = df["valor_cents"].astype("int64")
    df["saldo_cents"] = df["saldo_cents"].astype("Int64")
    df["seq"] = df["seq"].astype("int64")
    df["category_id_tmp"] = df["categoria_id"].astype("Int64")
    df["categoria_id"] = df.pop("category_id_tmp")
    shown = df["descricao_custom"].where(df["descricao_custom"].notna(), df["descricao_original"].map(collapse_spaces))
    df["descricao"] = shown
    df["key"] = df["origem"] + ":" + df["id"].astype(str)
    return df[COLUMNS]


def filter_df(df: pd.DataFrame, start: date | None = None, end: date | None = None,
              include_legacy: bool = False) -> pd.DataFrame:
    out = df
    if not include_legacy:
        out = out[out["origem"] == "banco"]
    if start is not None:
        out = out[out["data"] >= pd.Timestamp(start)]
    if end is not None:
        out = out[out["data"] <= pd.Timestamp(end)]
    return out


def month_options(df: pd.DataFrame) -> list[str]:
    return sorted(df["data"].dt.strftime("%Y-%m").unique().tolist()) if len(df) else []


def month_bounds(ym: str) -> tuple[date, date]:
    y, m = map(int, ym.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


# ───────────────────────────── indicadores ─────────────────────────────
@dataclass(frozen=True)
class Kpis:
    receitas: int
    despesas: int
    transf_entradas: int
    transf_saidas: int
    transf_bruto: int
    transf_liquido: int
    resultado_operacional: int
    variacao_saldo: int
    n: int
    n_revisar: int


def compute_kpis(df: pd.DataFrame) -> Kpis:
    v = df["valor_cents"]
    rec = int(v[df["tipo"] == config.RECEITA].sum())
    desp = -int(v[df["tipo"] == config.DESPESA].sum())
    tv = v[df["tipo"] == config.TRANSFERENCIA]
    ent, sai = int(tv[tv > 0].sum()), -int(tv[tv < 0].sum())
    return Kpis(rec, desp, ent, sai, ent + sai, ent - sai, rec - desp, int(v.sum()), len(df),
                int((df["status"] == config.REVIEW).sum()))


# ───────────────────────────── gráfico 1: evolução ─────────────────────────────
def _day_index(df, start, end):
    lo = pd.Timestamp(start) if start else df["data"].min()
    hi = pd.Timestamp(end) if end else df["data"].max()
    return pd.date_range(lo, hi, freq="D")


def spending_series(df: pd.DataFrame, start: date | None = None, end: date | None = None) -> pd.DataFrame:
    """Gastos (somente Despesas) por dia e acumulados. Colunas: data, diario_cents, acumulado_cents, n."""
    if df.empty:
        return pd.DataFrame(columns=["data", "diario_cents", "acumulado_cents", "n"])
    d = df[df["tipo"] == config.DESPESA]
    idx = _day_index(df, start, end)
    daily = (-d.groupby("data")["valor_cents"].sum()).reindex(idx, fill_value=0).astype("int64")
    n = d.groupby("data").size().reindex(idx, fill_value=0)
    return pd.DataFrame({"data": idx, "diario_cents": daily.values, "acumulado_cents": daily.cumsum().values, "n": n.values})


def balance_series(df: pd.DataFrame, start: date | None = None, end: date | None = None) -> pd.DataFrame:
    """Saldo ao fim de cada dia (saldo informado pelo banco). Só origem 'banco' com saldo.
    Colunas: data, saldo_cents, liquido_dia_cents (soma assinada do dia)."""
    b = df[(df["origem"] == "banco") & df["saldo_cents"].notna()].sort_values(["data", "seq"])
    if b.empty:
        return pd.DataFrame(columns=["data", "saldo_cents", "liquido_dia_cents"])
    idx = _day_index(b, start, end)
    last = b.groupby("data")["saldo_cents"].last().astype("int64")
    net = b.groupby("data")["valor_cents"].sum()
    out = pd.DataFrame({"saldo_cents": last.reindex(idx).ffill(), "liquido_dia_cents": net.reindex(idx, fill_value=0)})
    out = out.dropna(subset=["saldo_cents"])
    out["saldo_cents"] = out["saldo_cents"].astype("int64")
    out["liquido_dia_cents"] = out["liquido_dia_cents"].astype("int64")
    out.index.name = "data"
    return out.reset_index()


def opening_balance(df: pd.DataFrame) -> int | None:
    """Saldo anterior à primeira movimentação (bancária, com saldo) do conjunto."""
    b = df[(df["origem"] == "banco") & df["saldo_cents"].notna()].sort_values(["data", "seq"])
    return None if b.empty else int(b.iloc[0]["saldo_cents"]) - int(b.iloc[0]["valor_cents"])


# ───────────────────────────── gráfico 2: distribuição ─────────────────────────────
def _contribution(df: pd.DataFrame) -> pd.Series:
    v = df["valor_cents"]
    return v.where(df["tipo"] == config.RECEITA, (-v).where(df["tipo"] == config.DESPESA, v.abs()))


def category_distribution(df: pd.DataFrame, tx_type: str | None = config.DESPESA, metric: str = "valor",
                          split_by_type: bool = False) -> pd.DataFrame:
    """Distribuição por categoria. metric='valor' (soma em centavos) ou 'frequencia' (nº de movimentações).
    tx_type=None considera todos os tipos. split_by_type separa 'Pix · Despesa' de 'Pix · Receita'
    (preserva a distinção Pix receita/despesa do script antigo)."""
    d = df if tx_type is None else df[df["tipo"] == tx_type]
    if d.empty:
        return pd.DataFrame(columns=["rotulo", "valor", "n"])
    d = d.assign(_cat=d["categoria"].fillna(config.UNCATEGORIZED_LABEL), _val=_contribution(d))
    keys = ["_cat"]
    if split_by_type or tx_type is None:
        d = d.assign(_tipo=d["tipo"].map(config.TYPE_LABELS).fillna("Sem tipo"))
        keys.append("_tipo")
    g = d.groupby(keys, dropna=False).agg(valor=("_val", "sum"), n=("_val", "size")).reset_index()
    g["rotulo"] = g[keys].astype(str).agg(" · ".join, axis=1)
    g["valor"] = g["n"] if metric == "frequencia" else g["valor"]
    g = g[g["valor"] > 0].sort_values("valor", ascending=False)
    return g[["rotulo", "valor", "n"]].reset_index(drop=True)


def type_distribution(df: pd.DataFrame) -> pd.DataFrame:
    """Receitas, Despesas e Transferências (bruto, em módulo)."""
    rows = []
    for t in config.TX_TYPES:
        s = df[df["tipo"] == t]["valor_cents"]
        rows.append(dict(tipo=t, rotulo=config.TYPE_LABELS[t], valor=int(s.abs().sum()), n=len(s)))
    out = pd.DataFrame(rows)
    return out[out["valor"] > 0].reset_index(drop=True)


# ───────────────────────────── limite de gasto ─────────────────────────────
def limit_usage(df: pd.DataFrame, limit_cents: int, period: str) -> pd.DataFrame:
    """Gasto por período ('day'|'week'|'month') versus o limite. Colunas: periodo, gasto_cents, excedeu."""
    s = spending_series(df)
    if s.empty or period not in ("day", "week", "month"):
        return pd.DataFrame(columns=["periodo", "gasto_cents", "excedeu"])
    freq = {"day": "D", "week": "W-SUN", "month": "MS"}[period]
    g = s.set_index("data")["diario_cents"].resample(freq).sum().reset_index()
    g.columns = ["periodo", "gasto_cents"]
    g["excedeu"] = g["gasto_cents"] > limit_cents
    return g


# ───────────────────────────── revisão / exportação ─────────────────────────────
def review_queue(df: pd.DataFrame) -> pd.DataFrame:
    return df[df["status"] == config.REVIEW].sort_values(["data", "seq"], ascending=[False, False])


def export_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Tabela legível para exportação (valores em reais com ponto decimal)."""
    out = pd.DataFrame({
        "origem": df["origem"], "data": df["data"].dt.strftime("%Y-%m-%d"),
        "historico": df["historico"], "descricao_original": df["descricao_original"],
        "descricao_personalizada": df["descricao_custom"],
        "valor": (df["valor_cents"] / 100).round(2),
        "saldo_banco": (df["saldo_cents"].astype("float") / 100).round(2),
        "tipo": df["tipo"].map(config.TYPE_LABELS), "categoria": df["categoria"],
        "status": df["status"].map(config.STATUS_LABELS), "observacao": df["note"],
    })
    return out
