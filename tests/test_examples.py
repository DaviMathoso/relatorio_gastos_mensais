"""Garante que os arquivos de `examples/` continuam válidos (são a porta de entrada de quem baixa o projeto)."""
import config
from src import analytics as a, database as db, migration as m, processor as p

CSV = config.ROOT / "examples" / "extrato_exemplo.csv"
XLSX = config.ROOT / "examples" / "planilha_exemplo.xlsx"


def test_example_statement_imports_cleanly_and_reimport_is_idempotent(conn, dirs):
    data = CSV.read_bytes()
    pv = p.preview_import(conn, data, CSV.name)
    assert not pv.blocking and len(pv.ordered) == 25 and not pv.parsed.invalid_rows
    assert pv.summary["chain_breaks"] == 0 and pv.summary["header_balance_meaning"] == "final"
    assert (pv.summary["opening_cents"], pv.summary["closing_cents"]) == (50000, 349183)
    p.commit_import(conn, pv, dirs)
    again = p.preview_import(conn, data, CSV.name)
    assert (len(again.plan.new), len(again.plan.existing), len(again.plan.ambiguous)) == (0, 25, 0)


def test_example_statement_shows_classification_features(conn, dirs):
    p.commit_import(conn, p.preview_import(conn, CSV.read_bytes(), CSV.name), dirs)
    df = a.build_dataframe(db.fetch_transactions(conn))
    k = a.compute_kpis(df)
    assert k.variacao_saldo == 349183 - 50000                       # reconcilia com o saldo do banco
    own = df[df["descricao_original"] == config.OWN_NAMES[0]]
    assert (own["tipo"] == config.TRANSFERENCIA).all() and (own["status"] == config.REVIEW).all()
    assert k.transf_bruto == 100000 + 30000 + 80000                 # Pix para/do titular (exemplo)
    fatura = df[df["descricao_original"].str.contains("Fatura")].iloc[0]
    assert fatura["tipo"] != config.TRANSFERENCIA                   # fatura do titular não vira transferência


def test_example_workbook_migrates(conn, dirs):
    pv = m.preview_migration(conn, XLSX.read_bytes(), XLSX.name)
    assert len(pv.rows) == 8 and pv.n_review == 2 and pv.spending_limit_cents == 15000
    assert not any(i.code == "EXCEL_BALANCE_MISMATCH" for i in pv.issues)
    m.commit_migration(conn, pv, dirs)
    assert conn.execute("SELECT COUNT(*) FROM legacy_transactions").fetchone()[0] == 8
