import datetime as dt

import pytest

import config
from src import database as db, processor as p
from src.importer import parse_statement
from tests.conftest import CHRONO, make_csv


def ordered_from(data):
    parsed = parse_statement(data)
    raw, i1 = p.order_transactions(parsed.transactions)
    i2, summary = p.check_consistency(raw, parsed)
    return parsed, raw, i1 + i2, summary


# 6. Ordenação cronológica
def test_orders_by_real_date_not_by_text_and_keeps_fields_together():
    data = make_csv()
    parsed = parse_statement(data)
    # o arquivo do banco está na ordem do TEXTO da data (03/02 vem antes de 15/01)
    assert parsed.transactions[0].date > parsed.transactions[-1].date or parsed.transactions != sorted(parsed.transactions, key=lambda t: t.date)
    _, raw, issues, _ = ordered_from(data)
    assert [t.date for t in raw] == sorted(t.date for t in raw)
    assert any(i.code == "FILE_NOT_CHRONOLOGICAL" for i in issues)
    # cada movimentação mantém valor+saldo+descrição juntos
    got = [(t.date.strftime("%d/%m/%Y"), t.descricao, t.valor_cents, t.saldo_cents) for t in raw]
    exp = [(d, desc, int(v.replace(".", "").replace(",", "")), int(s.replace(".", "").replace(",", ""))) for d, _, desc, v, s in CHRONO]
    assert got == exp


def test_intraday_order_reconstructed_from_balance_chain():
    _, raw, issues, summary = ordered_from(make_csv())
    # no dia 02/01 o banco listou o supermercado primeiro; pela cadeia de saldos o salário veio antes
    assert [t.descricao for t in raw[:2]] == ["Empresa Exemplo Ltda", "Supermercado Bom Preco Centro"]
    assert summary["chain_breaks"] == 0
    assert any(i.code == "INTRADAY_REORDERED" for i in issues)
    assert all(a.saldo_cents == b.saldo_cents - b.valor_cents for a, b in zip(raw, raw[1:]))


def test_ambiguous_intraday_order_is_flagged():
    # +10 e -10 no mesmo dia com saldos que admitem as duas ordens (primeiro dia, circuito)
    rows = [("05/01/2026", "Pix recebido", "A", "10,00", "110,00"), ("05/01/2026", "Compra", "B", "-10,00", "100,00")]
    _, _, issues, _ = ordered_from(make_csv(rows, header_balance="100,00", order="file"))
    assert any(i.code == "INTRADAY_ORDER_AMBIGUOUS" for i in issues)


def test_chain_break_is_reported_not_corrected():
    rows = [CHRONO[0], ("03/02/2026", "Compra", "Faltou algo antes", "-10,00", "9.999,00")]
    _, raw, issues, summary = ordered_from(make_csv(rows, header_balance="9.999,00"))
    assert summary["chain_breaks"] == 1 and any(i.code == "BALANCE_CHAIN_BREAK" for i in issues)
    assert raw[1].saldo_cents == 999900         # nenhum valor foi alterado


# Consistência: período, saldo do cabeçalho
def test_header_balance_semantics_final_initial_unmatched():
    _, _, issues, s = ordered_from(make_csv(header_balance="2.299,00"))
    assert s["header_balance_meaning"] == "final" and s["opening_cents"] == 10000 and s["closing_cents"] == 229900
    assert any(i.code == "HEADER_BALANCE_IS_CLOSING" for i in issues)
    _, _, issues, s = ordered_from(make_csv(header_balance="100,00"))
    assert s["header_balance_meaning"] == "inicial"
    _, _, issues, s = ordered_from(make_csv(header_balance="1,23"))
    assert s["header_balance_meaning"] == "indeterminado" and any(i.code == "HEADER_BALANCE_UNMATCHED" for i in issues)


def test_period_and_multi_month_checks():
    _, _, issues, _ = ordered_from(make_csv(period="01/01/2026 a 28/02/2026"))
    codes = {i.code for i in issues}
    assert "PERIOD_DIFFERS_FROM_DATES" in codes and "MULTIPLE_MONTHS" in codes
    _, _, issues, _ = ordered_from(make_csv(period="01/01/2026 a 31/01/2026"))
    assert "DATES_OUTSIDE_PERIOD" in {i.code for i in issues}


# 7/8. Tipo inicial pelo sinal
def test_initial_type_from_sign():
    ordered = p.build_ordered(ordered_from(make_csv())[1], "12345")
    types = {t.raw.descricao: t.initial_type for t in ordered}
    assert types["Empresa Exemplo Ltda"] == config.RECEITA
    assert types["Supermercado Bom Preco Centro"] == config.DESPESA
    from src.categorizer import default_type
    assert default_type(0) is None


# 11. Identificação: ocorrências idênticas no mesmo dia continuam distintas
def test_identical_same_day_rows_get_distinct_keys():
    ordered = p.build_ordered(ordered_from(make_csv())[1], "12345")
    pad = [t for t in ordered if t.raw.descricao.startswith("Padaria")]
    assert len(pad) == 2 and pad[0].base_key == pad[1].base_key and pad[0].dedup_key != pad[1].dedup_key


# Fluxo de importação (usa o banco)
def test_preview_does_not_write_and_commit_is_atomic_and_saves_original(conn, csv_bytes, dirs):
    pv = p.preview_import(conn, csv_bytes, "ext.csv")
    assert conn.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0] == 0
    assert (len(pv.plan.new), len(pv.plan.existing), len(pv.plan.ambiguous)) == (7, 0, 0)
    r = p.commit_import(conn, pv, dirs)
    assert (r.rows_new, r.rows_existing) == (7, 0)
    assert (dirs / "ext.csv").read_bytes() == csv_bytes                    # original intacto
    assert conn.execute("SELECT COUNT(*) FROM classifications").fetchone()[0] == 7


def test_unreadable_file_is_blocked(conn):
    pv = p.preview_import(conn, make_csv([]), "vazio.csv")
    assert pv.blocking
    with pytest.raises(ValueError):
        p.commit_import(conn, pv)


# 10/11. Reimportação: não duplica e preserva classificações/descrições
def test_reimport_preserves_classifications_and_does_not_duplicate(conn, csv_bytes, dirs):
    p.commit_import(conn, p.preview_import(conn, csv_bytes, "ext.csv"), dirs)
    tx = conn.execute("SELECT id FROM bank_transactions WHERE descricao_original LIKE 'Auto Posto%'").fetchone()["id"]
    lazer = db.get_category_id(conn, "Lazer")
    db.set_classification(conn, tx, tx_type=config.DESPESA, category_id=lazer, custom_description="Gasolina da viagem")
    before = [tuple(r) for r in conn.execute("SELECT * FROM classifications ORDER BY transaction_id")]

    pv = p.preview_import(conn, csv_bytes, "ext_de_novo.csv")
    assert pv.already_imported_file
    assert (len(pv.plan.new), len(pv.plan.existing), len(pv.plan.ambiguous)) == (0, 7, 0)
    r = p.commit_import(conn, pv, dirs)
    assert (r.rows_new, r.rows_existing) == (0, 7)
    assert conn.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0] == 7
    after = [tuple(r) for r in conn.execute("SELECT * FROM classifications ORDER BY transaction_id")]
    assert before == after
    row = conn.execute("SELECT * FROM classifications WHERE transaction_id=?", (tx,)).fetchone()
    assert (row["status"], row["category_id"], row["custom_description"]) == ("confirmed", lazer, "Gasolina da viagem")


def test_overlapping_statement_imports_only_new_rows(conn, dirs):
    p.commit_import(conn, p.preview_import(conn, make_csv(CHRONO[:5]), "a.csv"), dirs)
    pv = p.preview_import(conn, make_csv(CHRONO[3:]), "b.csv")      # sobrepõe 2 linhas
    assert (len(pv.plan.new), len(pv.plan.existing)) == (2, 2)


def test_same_values_different_balance_is_ambiguous_and_resolvable(conn, dirs):
    p.commit_import(conn, p.preview_import(conn, make_csv(CHRONO[:5]), "a.csv"), dirs)
    changed = list(CHRONO[:5])
    d, h, desc, v, _ = changed[4]
    changed[4] = (d, h, desc, v, "2.351,00")                         # mesmo dado, saldo diferente
    pv = p.preview_import(conn, make_csv(changed, header_balance="2.351,00"), "c.csv")
    assert len(pv.plan.ambiguous) == 1 and len(pv.plan.new) == 0
    r = p.commit_import(conn, pv, dirs)
    assert r.rows_ambiguous == 1 and conn.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0] == 5
    cand = db.list_pending_candidates(conn)
    assert len(cand) == 1 and len(cand[0]["matches"]) == 1
    # reimportar de novo não duplica o candidato pendente
    p.commit_import(conn, p.preview_import(conn, make_csv(changed, header_balance="2.351,00"), "c2.csv"), dirs)
    assert len(db.list_pending_candidates(conn)) == 1
    # decisão: duplicata → não insere e não volta a ser sinalizada
    p.resolve_candidate(conn, cand[0]["id"], "duplicate")
    pv = p.preview_import(conn, make_csv(changed, header_balance="2.351,00"), "c3.csv")
    assert (len(pv.plan.ambiguous), len(pv.plan.new)) == (0, 0)
    assert conn.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0] == 5


def test_resolving_candidate_as_new_inserts_with_suggestion(conn, dirs):
    p.commit_import(conn, p.preview_import(conn, make_csv(CHRONO[:5]), "a.csv"), dirs)
    changed = list(CHRONO[:5])
    d, h, desc, v, _ = changed[1]
    changed[1] = (d, h, desc, v, "2.801,00")
    p.commit_import(conn, p.preview_import(conn, make_csv(changed), "c.csv"), dirs)
    cid = db.list_pending_candidates(conn)[0]["id"]
    new_id = p.resolve_candidate(conn, cid, "new")
    assert new_id and conn.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0] == 6
    assert conn.execute("SELECT category_id FROM classifications WHERE transaction_id=?", (new_id,)).fetchone()[0] is not None  # supermercado
    assert p.resolve_candidate(conn, cid, "new") is None        # já resolvido: idempotente


def test_header_without_saldo_column_still_dedups(conn, dirs):
    text = "Data;Histórico;Descrição;Valor\n05/01/2026;Compra;Loja;-10,00\n05/01/2026;Compra;Loja;-10,00\n"
    data = text.encode("latin-1")
    pv = p.preview_import(conn, data, "s.csv")
    assert any(i.code == "SALDO_COLUMN_MISSING" for i in pv.issues)
    p.commit_import(conn, pv, dirs)
    again = p.preview_import(conn, data, "s2.csv")
    assert (len(again.plan.new), len(again.plan.existing)) == (0, 2)
