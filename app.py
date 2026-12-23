"""Ponto de entrada da aplicação.  Execute:  streamlit run app.py"""
import streamlit as st

import config

st.set_page_config(page_title=config.APP_TITLE, page_icon=config.APP_ICON, layout="wide",
                   initial_sidebar_state="expanded")

from src import database as db, ui  # noqa: E402  (após set_page_config)

ui.inject_css()

PAGES = [
    st.Page("pages/dashboard.py", title="Dashboard", icon=":material/dashboard:", default=True),
    st.Page("pages/transactions.py", title="Movimentações", icon=":material/receipt_long:"),
    st.Page("pages/import_data.py", title="Importação", icon=":material/upload_file:"),
    st.Page("pages/settings.py", title="Configurações", icon=":material/settings:"),
]
navigation = st.navigation(PAGES, position="sidebar")

conn = ui.get_conn()
with st.sidebar:
    st.divider()
    pending = db.count_pending_candidates(conn)
    n_review = conn.execute("SELECT (SELECT COUNT(*) FROM classifications WHERE status='review') + "
                            "(SELECT COUNT(*) FROM legacy_transactions WHERE status='review')").fetchone()[0]
    st.caption(f"{config.APP_ICON} {config.APP_TITLE}")
    st.caption(f"Para revisar: **{n_review}**" + (f" · Ambíguas na importação: **{pending}**" if pending else ""))

navigation.run()
