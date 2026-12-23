"""Movimentações — consulta, filtros, edição de classificação e exportação."""
from datetime import datetime

import streamlit as st

import config
from src import analytics, database as db, ui

conn = ui.get_conn()
MAX_ROWS = 600

st.title("Movimentações")
all_df = ui.load_df(conn, include_legacy=True)
if all_df.empty:
    st.info("Ainda não há movimentações. Importe um extrato em **Importação**.")
    st.stop()

start, end, _ = ui.period_filter(all_df, key="tx")
c1, c2, c3, c4 = st.columns([1.2, 1.4, 1.2, 2], vertical_alignment="bottom")
f_type = c1.multiselect("Tipo", list(config.LABEL_TO_TYPE), key="tx_f_type")
cats = sorted(all_df["categoria"].dropna().unique().tolist())
f_cat = c2.multiselect("Categoria", cats + [config.UNCATEGORIZED_LABEL], key="tx_f_cat")
f_status = c3.multiselect("Status", list(config.STATUS_LABELS.values()), key="tx_f_status")
f_text = c4.text_input("Buscar na descrição", key="tx_f_text")


def apply_filters(d):
    d = analytics.filter_df(d, start, end, include_legacy=True)
    if f_type:
        d = d[d["tipo"].isin([config.LABEL_TO_TYPE[t] for t in f_type])]
    if f_cat:
        keep = d["categoria"].isin(f_cat) | (d["categoria"].isna() & (config.UNCATEGORIZED_LABEL in f_cat))
        d = d[keep]
    if f_status:
        inv = {v: k for k, v in config.STATUS_LABELS.items()}
        d = d[d["status"].isin([inv[s] for s in f_status])]
    if f_text.strip():
        t = f_text.strip().casefold()
        hay = (d["descricao_original"].fillna("") + " " + d["descricao_custom"].fillna("") + " " + d["historico"].fillna("")).str.casefold()
        d = d[hay.str.contains(t, regex=False)]
    return d.sort_values(["data", "seq"], ascending=[False, False])


filtered = apply_filters(all_df)
bank, legacy = filtered[filtered["origem"] == "banco"], filtered[filtered["origem"] == "excel"]
tab_bank, tab_legacy = st.tabs([f"Extrato bancário ({len(bank)})", f"Excel migrado ({len(legacy)})"])

with tab_bank:
    if len(bank) > MAX_ROWS:
        st.caption(f"Exibindo as {MAX_ROWS} mais recentes de {len(bank)}. Refine os filtros para ver as demais.")
    ui.transaction_editor(conn, bank.head(MAX_ROWS), key="tx_bank", show_reason=True, height=520)
    st.caption("Histórico e descrição originais vêm do banco e **não são editáveis**. "
               "Tipo, categoria e descrição personalizada são suas.")

with tab_legacy:
    if legacy.empty:
        st.caption("Nenhum registro do Excel neste filtro. A migração é feita em **Importação**.")
    else:
        st.caption("Registros da planilha antiga, mantidos separados do extrato. Os marcados *Para revisar* "
                   "(aplicação/poupança) têm sugestão de tipo diferente do Excel — veja o Motivo.")
        ui.transaction_editor(conn, legacy.head(MAX_ROWS), key="tx_legacy", show_reason=True, height=420)

st.divider()
with st.expander("Exportar movimentações classificadas"):
    scope = st.radio("O que exportar", ["Resultado dos filtros acima", "Tudo"], horizontal=True, key="tx_exp_scope")
    data = filtered if scope.startswith("Resultado") else all_df
    out = analytics.export_dataframe(data.sort_values(["data", "seq"]))
    csv_bytes = out.to_csv(index=False, sep=";", decimal=",", encoding="utf-8-sig").encode("utf-8-sig")
    st.caption(f"{len(out)} linha(s). CSV com ';' e decimal ',' (abre direto no Excel em pt-BR).")
    d1, d2 = st.columns(2)
    d1.download_button("Baixar CSV", csv_bytes, file_name=f"movimentacoes_{datetime.now():%Y%m%d}.csv", mime="text/csv")
    if d2.button("Salvar cópia em data/exports"):
        config.EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
        path = config.EXPORTS_DIR / f"movimentacoes_{datetime.now():%Y%m%d_%H%M%S}.csv"
        path.write_bytes(csv_bytes)
        st.success(f"Salvo em {path}")
