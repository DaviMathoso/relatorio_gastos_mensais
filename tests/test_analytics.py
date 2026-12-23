import datetime as dt

import pandas as pd
import pytest

import config
from src import analytics as a, database as db, processor as p
from tests.conftest import make_csv


def frame(rows):
    """rows: (data, valor_reais_em_centavos, tipo, categoria, saldo|None, status)"""
    return a.build_dataframe([dict(id=i, origem="banco", tx_date=d, seq=i, historico="h", descricao_original=f"d{i}",
                                   custom_description=None, valor_cents=v, saldo_cents=s, tx_type=t, category_id=None,
                                   categoria=c, status=st, note=None) for i, (d, v, t, c, s, st) in enumerate(rows)])


# 13. Cálculos financeiros — exemplo do enunciado
def test_spec_example_numbers():
    df = frame([("2026-01-05", 300000, "receita", "Salário", None, "confirmed"),
                ("2026-01-06", -30000, "despesa", "Alimentação", None, "confirmed"),
                ("2026-01-07", -50000, "transferencia", "Aplicação", None, "confirmed"),
                ("2026-01-08", 20000, "transferencia", "Aplicação", None, "confirmed")])
    k = a.compute_kpis(df)
    assert k.receitas == 300000 and k.despesas == 30000
    assert k.transf_bruto == 70000 and (k.transf_entradas, k.transf_saidas, k.transf_liquido) == (20000, 50000, -30000)
    assert k.resultado_operacional == 270000
    assert k.variacao_saldo == 240000                    # reconcilia com o saldo real: 3000−300−500+200


def test_transfers_never_count_as_spending_or_income():
    df = frame([("2026-01-05", -50000, "transferencia", "Aplicação", None, "confirmed"),
                ("2026-01-06", -1000, "despesa", "Lazer", None, "confirmed")])
    s = a.spending_series(df)
    assert s["acumulado_cents"].iloc[-1] == 1000
    assert a.compute_kpis(df).despesas == 1000


def test_refund_reduces_expense_and_no_float_drift():
    df = frame([("2026-01-05", -1010, "despesa", "X", None, "confirmed"), ("2026-01-05", -2020, "despesa", "X", None, "confirmed"),
                ("2026-01-06", 500, "despesa", "X", None, "confirmed")])
    assert a.compute_kpis(df).despesas == 2530 and isinstance(a.compute_kpis(df).despesas, int)


def test_variacao_reconciles_with_bank_balance(conn, dirs):
    p.commit_import(conn, p.preview_import(conn, make_csv(), "e.csv"), dirs)
    df = a.build_dataframe(db.fetch_transactions(conn))
    assert a.compute_kpis(df).variacao_saldo == 229900 - 10000
    assert a.opening_balance(df) == 10000


def test_reclassifying_changes_kpis_but_not_bank_balance(conn, dirs):
    p.commit_import(conn, p.preview_import(conn, make_csv(), "e.csv"), dirs)
    tx = conn.execute("SELECT id FROM bank_transactions WHERE descricao_original LIKE 'Maria%' AND valor_cents<0").fetchone()["id"]
    db.set_classification(conn, tx, tx_type=config.TRANSFERENCIA, category_id=db.get_category_id(conn, "Aplicação"))
    df = a.build_dataframe(db.fetch_transactions(conn))
    k = a.compute_kpis(df)
    assert k.transf_saidas == 50000 and k.variacao_saldo == 219900


# 14. Dados dos gráficos
def test_spending_series_is_cumulative_and_continuous_over_days():
    df = frame([("2026-01-01", -1000, "despesa", "A", None, "confirmed"), ("2026-01-04", -500, "despesa", "A", None, "confirmed"),
                ("2026-01-04", -250, "despesa", "B", None, "confirmed")])
    s = a.spending_series(df)
    assert s["data"].dt.day.tolist() == [1, 2, 3, 4]
    assert s["diario_cents"].tolist() == [1000, 0, 0, 750] and s["acumulado_cents"].tolist() == [1000, 1000, 1000, 1750]
    assert s["n"].tolist() == [1, 0, 0, 2]


def test_balance_series_uses_bank_balance_end_of_day_and_allows_negative(conn, dirs):
    rows = [("01/01/2026", "Compra", "A", "-150,00", "-50,00"), ("01/01/2026", "Pix recebido", "B", "60,00", "10,00"),
            ("03/01/2026", "Compra", "C", "-5,00", "5,00")]
    p.commit_import(conn, p.preview_import(conn, make_csv(rows, header_balance="5,00"), "n.csv"), dirs)
    df = a.build_dataframe(db.fetch_transactions(conn))
    b = a.balance_series(df)
    assert b["saldo_cents"].tolist() == [1000, 1000, 500]            # dia 2 sem movimento: saldo mantido
    assert b["liquido_dia_cents"].tolist() == [-9000, 0, -500]
    assert df["saldo_cents"].min() == -5000                          # saldos negativos existem (o gráfico não os corta)


def test_balance_series_matches_every_bank_balance(conn, csv_bytes, dirs):
    p.commit_import(conn, p.preview_import(conn, csv_bytes, "e.csv"), dirs)
    df = a.build_dataframe(db.fetch_transactions(conn))
    b = a.balance_series(df).set_index("data")["saldo_cents"]
    assert b[pd.Timestamp("2026-01-02")] == 280000 and b[pd.Timestamp("2026-02-10")] == 229900


def test_period_filter_month_and_range():
    df = frame([("2026-01-31", -1, "despesa", "A", None, "confirmed"), ("2026-02-01", -2, "despesa", "A", None, "confirmed")])
    assert a.month_options(df) == ["2026-01", "2026-02"]
    s, e = a.month_bounds("2026-02")
    assert (s, e) == (dt.date(2026, 2, 1), dt.date(2026, 2, 28))
    assert len(a.filter_df(df, s, e)) == 1 and len(a.filter_df(df, None, dt.date(2026, 1, 31))) == 1


def test_category_distribution_value_vs_frequency():
    df = frame([("2026-01-01", -1000, "despesa", "Alimentação", None, "confirmed"), ("2026-01-02", -1000, "despesa", "Alimentação", None, "confirmed"),
                ("2026-01-03", -9000, "despesa", "Compras", None, "confirmed"), ("2026-01-03", -100, "despesa", None, None, "review"),
                ("2026-01-04", 5000, "receita", "Salário", None, "confirmed")])
    v = a.category_distribution(df, config.DESPESA, "valor").set_index("rotulo")["valor"]
    assert v.to_dict() == {"Compras": 9000, "Alimentação": 2000, config.UNCATEGORIZED_LABEL: 100}
    f = a.category_distribution(df, config.DESPESA, "frequencia").set_index("rotulo")["valor"]
    assert f["Alimentação"] == 2 and f["Compras"] == 1                       # frequência (comportamento do script antigo)
    assert a.category_distribution(df, config.RECEITA).iloc[0]["rotulo"] == "Salário"


def test_pix_receita_and_despesa_stay_distinguishable():
    df = frame([("2026-01-01", -1000, "despesa", "Pix", None, "confirmed"), ("2026-01-02", 3000, "receita", "Pix", None, "confirmed")])
    d = a.category_distribution(df, None, "valor", split_by_type=True)
    assert set(d["rotulo"]) == {"Pix · Despesa", "Pix · Receita"}


def test_type_distribution_gross_transfers():
    df = frame([("2026-01-01", 1000, "receita", "A", None, "c"), ("2026-01-01", -400, "despesa", "A", None, "c"),
                ("2026-01-01", -500, "transferencia", "A", None, "c"), ("2026-01-01", 200, "transferencia", "A", None, "c")])
    d = a.type_distribution(df).set_index("tipo")["valor"]
    assert d.to_dict() == {"receita": 1000, "despesa": 400, "transferencia": 700}


def test_limit_usage_by_period():
    df = frame([("2026-01-01", -20000, "despesa", "A", None, "c"), ("2026-01-02", -5000, "despesa", "A", None, "c")])
    u = a.limit_usage(df, 15000, "day")
    assert u["excedeu"].tolist() == [True, False]
    assert a.limit_usage(df, 15000, "month")["gasto_cents"].tolist() == [25000]
    assert a.limit_usage(df, 15000, "none").empty


def test_review_queue_and_export(conn, dirs):
    p.commit_import(conn, p.preview_import(conn, make_csv(), "e.csv"), dirs)
    df = a.build_dataframe(db.fetch_transactions(conn))
    assert (a.review_queue(df)["status"] == config.REVIEW).all() and len(a.review_queue(df)) > 0
    out = a.export_dataframe(df)
    assert {"descricao_original", "descricao_personalizada", "tipo", "categoria", "valor"} <= set(out.columns)
    assert out["valor"].sum() == pytest.approx(2199.00)


def test_empty_dataframe_is_safe():
    df = a.build_dataframe([])
    assert a.compute_kpis(df).n == 0 and a.spending_series(df).empty and a.balance_series(df).empty
    assert a.category_distribution(df).empty and a.type_distribution(df).empty
