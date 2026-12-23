import datetime as dt

import config
from src import analytics as a, database as db, migration as m
from tests.conftest import make_xlsx

D = dt.datetime
ROWS = [
    (D(2025, 5, 2), None, "alimentação", "despesa", 4.64),
    (D(2025, 5, 6), None, "salário", "receita", 1077.85),
    (D(2025, 6, 7), "doce", "transporte ", "despesa", 11.90),        # espaço sobrando na categoria
    (D(2025, 6, 13), None, "aplicação", "despesa", 344.49),
    (D(2025, 6, 13), "rendimento", "aplicação", "receita", 3.75),
    (D(2025, 6, 14), None, "pix", "despesa", 5.00),
    (D(2025, 6, 15), None, "pix", "receita", 7.00),
]


# 15. Migração do Excel
def test_preview_reports_structure_without_writing(conn):
    pv = m.preview_migration(conn, make_xlsx(ROWS), "g.xlsx")
    assert len(pv.rows) == 7 and pv.initial_balances == {"Planilha1": 10000} and pv.spending_limit_cents == 15000
    assert pv.n_review == 2 and "Pix" in pv.categories_to_create
    codes = {i.code for i in pv.issues}
    assert {"CATEGORY_NORMALIZED", "SPENDING_LIMIT_FOUND", "LEGACY_REVIEW", "BLANK_ROWS"} <= codes
    assert "EXCEL_BALANCE_MISMATCH" not in codes
    assert conn.execute("SELECT COUNT(*) FROM legacy_transactions").fetchone()[0] == 0


def test_commit_preserves_values_dates_categories_descriptions(conn, dirs):
    m.commit_migration(conn, m.preview_migration(conn, make_xlsx(ROWS), "g.xlsx"), dirs)
    rows = [dict(r) for r in conn.execute("SELECT l.*, c.name AS cat FROM legacy_transactions l LEFT JOIN categories c ON c.id=l.category_id ORDER BY seq")]
    assert [r["tx_date"] for r in rows][:2] == ["2025-05-02", "2025-05-06"]
    assert [r["valor_cents"] for r in rows] == [-464, 107785, -1190, -34449, 375, -500, 700]   # sinal vem do tipo
    assert rows[2]["cat"] == "Transporte" and rows[2]["custom_description"] == "doce" and rows[2]["categoria_excel"] == "transporte "
    assert rows[1]["saldo_excel_cents"] == 10000 - 464 + 107785
    assert (dirs / "g.xlsx").exists()
    assert db.get_setting(conn, "spending_limit_cents") == "15000"


def test_aplicacao_expense_suggested_as_transfer_and_review(conn, dirs):
    m.commit_migration(conn, m.preview_migration(conn, make_xlsx(ROWS), "g.xlsx"), dirs)
    r = {x["tipo_excel"] + str(x["valor_cents"]): dict(x) for x in conn.execute("SELECT * FROM legacy_transactions")}
    out, rec = r["despesa-34449"], r["receita375"]
    assert (out["tx_type"], out["status"]) == (config.TRANSFERENCIA, config.REVIEW) and "Transferência" in out["note"]
    assert (rec["tx_type"], rec["status"]) == (config.RECEITA, config.REVIEW)       # ambígua: não presume
    assert r["despesa-464"]["status"] == config.CONFIRMED                            # categorias normais: o que o Excel dizia


def test_categories_created_and_widened_additively(conn, dirs):
    res = m.commit_migration(conn, m.preview_migration(conn, make_xlsx(ROWS), "g.xlsx"), dirs)
    assert "Pix" in res["categories_created"]
    assert any(w.startswith("Aplicação") for w in res["categories_widened"])         # Aplicação já existia (só Transferência)
    types = db.category_type_map(conn)[db.get_category_id(conn, "Pix")]
    assert types == {config.DESPESA, config.RECEITA}
    assert db.get_category_id(conn, "Alimentação") is not None
    assert len(db.list_categories(conn)) == len(config.SEED_CATEGORIES) + 1      # só 'Pix' é nova neste conjunto


def test_remigration_is_blocked_and_nothing_is_duplicated(conn, dirs):
    data = make_xlsx(ROWS)
    m.commit_migration(conn, m.preview_migration(conn, data, "g.xlsx"), dirs)
    pv = m.preview_migration(conn, data, "g.xlsx")
    assert pv.already_migrated
    try:
        m.commit_migration(conn, pv, dirs)
        assert False
    except ValueError:
        pass
    assert conn.execute("SELECT COUNT(*) FROM legacy_transactions").fetchone()[0] == 7


def test_legacy_stays_separate_from_bank_and_toggles_in_analytics(conn, dirs):
    from src import processor as p
    from tests.conftest import make_csv
    p.commit_import(conn, p.preview_import(conn, make_csv(), "e.csv"), dirs)
    m.commit_migration(conn, m.preview_migration(conn, make_xlsx(ROWS), "g.xlsx"), dirs)
    assert conn.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0] == 7      # nada foi associado/mesclado
    df = a.build_dataframe(db.fetch_transactions(conn))
    assert len(a.filter_df(df)) == 7 and len(a.filter_df(df, include_legacy=True)) == 14
    assert a.balance_series(a.filter_df(df, include_legacy=True))["saldo_cents"].iloc[-1] == 229900   # Excel fora da curva de saldo


def test_bad_rows_are_skipped_and_reported(conn):
    rows = ROWS + [(D(2025, 7, 1), None, "x", "estorno", 1.0), (D(2025, 7, 2), None, "x", "despesa", None)]
    pv = m.preview_migration(conn, make_xlsx(rows), "g.xlsx")
    assert len(pv.rows) == 7 and len(pv.skipped) == 2
    assert any("tipo não reconhecido" in s[2] for s in pv.skipped) and any(i.code == "ROWS_SKIPPED" for i in pv.issues)


def test_balance_mismatch_is_reported_not_corrected(conn, dirs):
    import io, openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(make_xlsx(ROWS)))
    wb.active["G5"] = 999.99                       # saldo adulterado
    buf = io.BytesIO(); wb.save(buf)
    pv = m.preview_migration(conn, buf.getvalue(), "g.xlsx")
    assert any(i.code == "EXCEL_BALANCE_MISMATCH" for i in pv.issues)
    m.commit_migration(conn, pv, dirs)
    assert 99999 in [r[0] for r in conn.execute("SELECT saldo_excel_cents FROM legacy_transactions")]
