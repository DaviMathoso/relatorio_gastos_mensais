import sqlite3

import pytest

import config
from src import categorizer as cz, database as db, processor as p
from tests.conftest import make_csv


# 12. Persistência
def test_data_persists_after_reopening_file(tmp_path):
    path = tmp_path / "x.db"
    c = db.connect(path)
    p.commit_import(c, p.preview_import(c, make_csv(), "e.csv"), tmp_path / "imp")
    tx = c.execute("SELECT id FROM bank_transactions LIMIT 1").fetchone()["id"]
    db.set_description(c, tx, "Minha descrição")
    cid = db.create_category(c, "Viagens", [config.DESPESA])
    c.close()
    c2 = db.connect(path)
    assert c2.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0] == 7
    assert c2.execute("SELECT custom_description FROM classifications WHERE transaction_id=?", (tx,)).fetchone()[0] == "Minha descrição"
    assert db.get_category_id(c2, "viagens") == cid
    assert len(db.load_rules(c2)) == len(config.SEED_RULES)        # semente não é duplicada ao reabrir


# Dados originais são protegidos
def test_original_bank_data_is_immutable(conn, dirs):
    p.commit_import(conn, p.preview_import(conn, make_csv(), "e.csv"), dirs)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE bank_transactions SET descricao_original='x'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM bank_transactions")


def test_editing_never_changes_original_description(conn, dirs):
    p.commit_import(conn, p.preview_import(conn, make_csv(), "e.csv"), dirs)
    row = conn.execute("SELECT id, descricao_original, historico FROM bank_transactions LIMIT 1").fetchone()
    db.set_description(conn, row["id"], "Outra coisa")
    after = conn.execute("SELECT descricao_original, historico FROM bank_transactions WHERE id=?", (row["id"],)).fetchone()
    assert (after["descricao_original"], after["historico"]) == (row["descricao_original"], row["historico"])


# Categorias
def test_category_crud_and_integrity(conn, dirs):
    cid = db.create_category(conn, "Pets", [config.DESPESA])
    with pytest.raises(db.DatabaseError):
        db.create_category(conn, "pets", [config.DESPESA])                  # duplicada (sem caixa)
    with pytest.raises(db.DatabaseError):
        db.create_category(conn, "Alimentacao", [config.DESPESA])           # duplicada (sem acento)
    with pytest.raises(db.DatabaseError):
        db.create_category(conn, "Sem tipo", [])
    db.update_category(conn, cid, name="Animais", types=[config.DESPESA, config.RECEITA])
    assert db.get_category_id(conn, "Animais") == cid

    p.commit_import(conn, p.preview_import(conn, make_csv(), "e.csv"), dirs)
    tx = conn.execute("SELECT id FROM bank_transactions WHERE valor_cents<0 LIMIT 1").fetchone()["id"]
    db.set_classification(conn, tx, tx_type=config.DESPESA, category_id=cid)
    with pytest.raises(db.DatabaseError, match="usada por 1"):
        db.delete_category(conn, cid)
    with pytest.raises(db.DatabaseError):                                   # remover tipo em uso
        db.update_category(conn, cid, types=[config.RECEITA])
    db.set_classification(conn, tx, tx_type=config.DESPESA, category_id=db.get_category_id(conn, "Lazer"))
    db.delete_category(conn, cid)
    assert db.get_category_id(conn, "Animais") is None


def test_category_used_by_rule_cannot_be_deleted(conn):
    with pytest.raises(db.DatabaseError):
        db.delete_category(conn, db.get_category_id(conn, "Alimentação"))


def test_classification_validates_category_type_association(conn, dirs):
    p.commit_import(conn, p.preview_import(conn, make_csv(), "e.csv"), dirs)
    tx = conn.execute("SELECT id FROM bank_transactions LIMIT 1").fetchone()["id"]
    with pytest.raises(db.DatabaseError, match="não está associada"):
        db.set_classification(conn, tx, tx_type=config.DESPESA, category_id=db.get_category_id(conn, "Salário"))
    # "Aplicação" pode ser usada em Transferência
    db.set_classification(conn, tx, tx_type=config.TRANSFERENCIA, category_id=db.get_category_id(conn, "Aplicação"))
    assert conn.execute("SELECT status FROM classifications WHERE transaction_id=?", (tx,)).fetchone()[0] == "confirmed"


def test_rule_validation(conn):
    with pytest.raises(db.DatabaseError):
        db.save_rule(conn, cz.Rule(None, "vazia", None, None, "contains", "any", None, None, False, None, 1))
    with pytest.raises(db.DatabaseError):
        db.save_rule(conn, cz.Rule(None, "re", None, "([", "regex", "any", None, None, False, None, 1))
    rid = db.save_rule(conn, cz.Rule(None, "ok", None, "abc", "contains", "any", None, None, True, "n", 5))
    db.delete_rule(conn, rid)
    assert all(r.id != rid for r in db.load_rules(conn))


# Backup
def test_backup_is_a_valid_copy(conn, dirs, tmp_path):
    p.commit_import(conn, p.preview_import(conn, make_csv(), "e.csv"), dirs)
    path = db.backup_database(conn, tmp_path / "bk")
    c2 = sqlite3.connect(path)
    assert c2.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0] == 7
    c2.close()
