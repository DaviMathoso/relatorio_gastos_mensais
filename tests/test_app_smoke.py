"""Teste de fumaça da interface (Streamlit AppTest, sem navegador) e da lógica de salvar edições."""
import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import config
from src import database as db, migration as m, processor as p, ui
from tests.conftest import make_csv, make_xlsx

ROOT = config.ROOT

import datetime as dt


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "app.db")
    monkeypatch.setattr(config, "IMPORTS_DIR", tmp_path / "imp")
    st.cache_resource.clear()
    c = db.connect()
    p.commit_import(c, p.preview_import(c, make_csv(), "e.csv"), tmp_path / "imp")
    m.commit_migration(c, m.preview_migration(c, make_xlsx([(dt.datetime(2025, 6, 13), None, "aplicação", "despesa", 10.0)]), "g.xlsx"), tmp_path / "imp")
    c.close()
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


@pytest.mark.parametrize("page", ["pages/dashboard.py", "pages/transactions.py", "pages/import_data.py", "pages/settings.py"])
def test_pages_render_without_exception(app_env, page):
    at = AppTest.from_file(str(ROOT / page), default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]


def test_dashboard_modes_switch_without_error(app_env):
    at = AppTest.from_file(str(ROOT / "pages/dashboard.py"), default_timeout=60).run()
    for label in ("Gasto diário", "Saldo acumulado", "Gastos acumulados"):
        at.radio(key="evo_mode").set_value(label).run()
        assert not at.exception
    at.radio(key="dist_dim").set_value("Tipo financeiro").run()
    assert not at.exception
    at.radio(key="dist_dim").set_value("Categoria").run()
    at.selectbox(key="dist_type").set_value("Todos os tipos").run()
    at.checkbox(key="dist_split").set_value(True).run()
    assert not at.exception


def test_full_app_entrypoint_with_navigation(app_env):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]


def test_editor_save_logic_confirms_changes_and_reports_errors(app_env):
    c = db.connect()
    ids = {r["descricao_original"]: r["id"] for r in c.execute("SELECT id, descricao_original FROM bank_transactions")}
    padaria = [i for d, i in ids.items() if d.startswith("Padaria")][0]
    base = pd.DataFrame({"Tipo": ["Despesa"], "Categoria": [None], "Descrição personalizada": [None], "Confirmar": [False],
                         "Data": [dt.date(2026, 2, 10)], "Descrição original": ["Padaria Pao Quente"]}, index=[f"banco:{padaria}"])
    names = {x["name"]: x["id"] for x in db.list_categories(c)}
    ed = base.copy(); ed["Categoria"] = ["Alimentação"]; ed["Descrição personalizada"] = ["Pão do café"]
    n, errs = ui._save_changes(c, base, ed, names)
    assert (n, errs) == (1, [])
    row = c.execute("SELECT * FROM classifications WHERE transaction_id=?", (padaria,)).fetchone()
    assert (row["status"], row["category_id"], row["custom_description"]) == ("confirmed", names["Alimentação"], "Pão do café")
    bad = ed.copy(); bad["Categoria"] = ["Salário"]                      # categoria incompatível com Despesa
    n, errs = ui._save_changes(c, ed, bad, names)
    assert n == 0 and "não está associada" in errs[0]
    only_desc = ed.copy(); only_desc["Descrição personalizada"] = ["Outro texto"]
    assert ui._save_changes(c, ed, only_desc, names) == (1, [])
    nocat = base.copy(); nocat["Confirmar"] = [True]
    n, errs = ui._save_changes(c, base, nocat, names)
    assert n == 0 and "Defina tipo e categoria" in errs[0]
    c.close()
