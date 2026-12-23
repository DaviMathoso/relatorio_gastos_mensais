import pytest

import config
from src import categorizer as cz, database as db, processor as p
from tests.conftest import make_csv


def rules_and_types(conn):
    return db.load_rules(conn), db.category_type_map(conn)


def sug(conn, hist, desc, valor):
    r, t = rules_and_types(conn)
    return cz.suggest(hist, desc, valor, r, t)


def cat(conn, name):
    return db.get_category_id(conn, name)


# 7/8. tipo por sinal
def test_default_type_by_sign():
    assert cz.default_type(100) == config.RECEITA and cz.default_type(-1) == config.DESPESA and cz.default_type(0) is None


# Regras iniciais
def test_supermarket_and_fuel_rules_are_automatic(conn):
    s = sug(conn, "Compra no débito", "Supermercado Modelo Centro", -1818)
    assert (s.tx_type, s.category_id, s.status) == (config.DESPESA, cat(conn, "Alimentação"), config.AUTO)
    s = sug(conn, "Compra no débito", "Auto Posto Exemplo Ltda", -5000)
    assert (s.category_id, s.status) == (cat(conn, "Transporte"), config.AUTO)


def test_word_mode_avoids_false_positives(conn):
    # "bar" não pode casar com "Barbearia" nem com "Barras"
    assert sug(conn, "Compra no débito", "Barbearia Exemplo", -4500).category_id is None
    assert sug(conn, "Compra no débito", "Loja Barras do Sul", -6137).category_id is None
    assert sug(conn, "Compra no débito", "Bar do Exemplo", -500).category_id == cat(conn, "Alimentação")


def test_uncertain_goes_to_review(conn):
    s = sug(conn, "Pix enviado", "Joao Exemplo Pereira", -2000)
    assert s.status == config.REVIEW and s.tx_type == config.DESPESA and s.category_id is None   # sem regra
    s = sug(conn, "Pagamento efetuado", "Pagamento Fatura - X", -2452)
    assert s.status == config.REVIEW and "fatura" in s.note.lower()


# 9. Transferência exige contexto: PIX sozinho NÃO é transferência
def test_pix_alone_is_never_a_transfer(conn):
    for valor in (-5000, 5000):
        assert sug(conn, "Pix enviado", "Pessoa Qualquer", valor).tx_type != config.TRANSFERENCIA


def test_own_name_pix_is_suggested_as_transfer_but_needs_review(conn):
    name = config.OWN_NAMES[0]
    s = sug(conn, "Pix enviado ", name.upper(), -100000)
    assert s.tx_type == config.TRANSFERENCIA and s.status == config.REVIEW
    assert s.category_id == cat(conn, "Transferência entre contas")
    # a mesma descrição em outro histórico (ex.: pagamento de fatura do titular) não vira transferência
    assert sug(conn, "Pagamento efetuado", f"Pagamento Fatura - {name}", -2452).tx_type != config.TRANSFERENCIA


def test_b3_events(conn):
    s = sug(conn, "Crédito Evento B3", "* Prov * Rendimento 40 Fii Exemplo11", 360)
    assert (s.tx_type, s.category_id, s.status) == (config.RECEITA, cat(conn, "Rendimentos"), config.AUTO)
    s = sug(conn, "Crédito Evento B3", "Amortizacao Qualquer", 10000)
    assert s.status == config.REVIEW and s.category_id is None


def test_direction_and_priority_and_inactive(conn):
    cid = cat(conn, "Lazer")
    mk = lambda prio, direction="any", active=True: cz.Rule(None, "r", None, "cinema", "contains", direction, config.DESPESA, cid, False, None, prio, active)
    t = db.category_type_map(conn)
    assert cz.suggest("c", "Cinema Central", -100, [mk(1, "in")], t).category_id is None          # sentido errado
    assert cz.suggest("c", "Cinema Central", -100, [mk(1, active=False)], t).category_id is None
    outro = cz.Rule(2, "o", None, "cinema", "contains", "any", config.DESPESA, cat(conn, "Compras"), False, None, 5)
    assert cz.suggest("c", "Cinema Central", -100, [outro, cz.Rule(1, "m", None, "cinema", "contains", "any", config.DESPESA, cid, False, None, 1)], t).category_id == cid


def test_category_not_allowed_for_type_forces_review(conn):
    r = cz.Rule(1, "x", None, "salario", "contains", "any", config.DESPESA, cat(conn, "Salário"), False, None, 1)
    s = cz.suggest("c", "salario", -100, [r], db.category_type_map(conn))
    assert s.status == config.REVIEW and "não associada" in s.note


def test_regex_mode_and_bad_regex_does_not_crash(conn):
    t = db.category_type_map(conn)
    ok = cz.Rule(1, "x", None, r"spotify|netflix", "regex", "any", config.DESPESA, cat(conn, "Assinaturas"), False, None, 1)
    bad = cz.Rule(2, "y", None, "([", "regex", "any", config.DESPESA, cat(conn, "Lazer"), False, None, 0)
    assert cz.suggest("c", "Ebn*Spotify", -1290, [bad, ok], t).category_id == cat(conn, "Assinaturas")


# 10. Preservação das classificações: reaplicar regras não toca nas confirmadas
def test_reapply_rules_never_overrides_confirmed(conn, dirs):
    p.commit_import(conn, p.preview_import(conn, make_csv(), "e.csv"), dirs)
    tx = conn.execute("SELECT id FROM bank_transactions WHERE descricao_original LIKE 'Supermercado%'").fetchone()["id"]
    lazer = cat(conn, "Lazer")
    db.set_classification(conn, tx, tx_type=config.DESPESA, category_id=lazer, custom_description="Mercado do mês")
    # nova regra que mudaria tudo + apagar sugestão da pendente
    db.save_rule(conn, cz.Rule(None, "padaria", None, "padaria", "contains", "out", config.DESPESA, cat(conn, "Alimentação"), False, None, 1))
    p.reapply_rules(conn)
    row = conn.execute("SELECT * FROM classifications WHERE transaction_id=?", (tx,)).fetchone()
    assert (row["category_id"], row["status"], row["custom_description"]) == (lazer, "confirmed", "Mercado do mês")
