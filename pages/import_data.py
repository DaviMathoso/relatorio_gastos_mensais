"""Importação — extrato bancário (CSV), resolução de ambiguidades, histórico e migração do Excel."""
import pandas as pd
import streamlit as st

import config
from src import database as db, migration, processor, ui
from src.importer import StatementFormatError
from src.validators import format_brl, format_date_br

conn = ui.get_conn()
ICON = {"info": ":material/info:", "warning": ":material/warning:", "error": ":material/error:"}


def show_issues(issues):
    for i in issues:
        {"info": st.info, "warning": st.warning, "error": st.error}[i.level](i.message, icon=ICON[i.level])


st.title("Importação")
tab_csv, tab_amb, tab_hist, tab_xlsx = st.tabs(["Extrato bancário (CSV)", "Ambíguas", "Histórico", "Migrar Excel antigo"])

# ───────────── CSV ─────────────
with tab_csv:
    st.caption("O arquivo original é copiado intacto para `data/imports/`. Reimportar o mesmo extrato não duplica "
               "movimentações nem altera suas classificações.")
    up = st.file_uploader("Extrato (.csv)", type=["csv"], key="up_csv")
    if up is not None:
        pv = None
        try:
            pv = processor.preview_import(conn, up.getvalue(), up.name)
        except StatementFormatError as e:
            st.error(str(e))
    if up is not None and pv is not None:
        meta, s, plan = pv.parsed.metadata, pv.summary, pv.plan
        new_keys = {t.dedup_key for t in plan.new}
        m = st.columns(5)
        m[0].metric("Linhas lidas", len(pv.ordered))
        m[1].metric("Novas", len(plan.new))
        m[2].metric("Já existentes", len(plan.existing))
        m[3].metric("Ambíguas", len(plan.ambiguous), help="Semelhantes a uma já importada, mas com saldo diferente: você decide depois.")
        m[4].metric("Inválidas", len(pv.parsed.invalid_rows))
        with st.expander("Metadados e conferências", expanded=True):
            st.write(
                f"**Conta:** {meta.account or '—'}  \n"
                f"**Período declarado:** {format_date_br(meta.period_start)} a {format_date_br(meta.period_end)}  \n"
                f"**Datas reais:** {format_date_br(s['first_date'])} a {format_date_br(s['last_date'])}  \n"
                f"**Saldo do cabeçalho:** {format_brl(meta.header_balance_cents)} (interpretado como: {s['header_balance_meaning'] or 'não verificado'})  \n"
                f"**Saldo inicial derivado:** {format_brl(s['opening_cents'])} · **Saldo final:** {format_brl(s['closing_cents'])}  \n"
                f"**Soma dos valores:** {format_brl(s['sum_cents'], signed=True)} · **Codificação:** {meta.encoding} · **Perfil:** {pv.parsed.profile}")
        show_issues(pv.issues)
        if pv.parsed.invalid_rows:
            with st.expander(f"Linhas inválidas ({len(pv.parsed.invalid_rows)})"):
                st.dataframe(pd.DataFrame([dict(linha=r.source_row, motivos="; ".join(r.reasons), conteúdo=r.raw) for r in pv.parsed.invalid_rows]),
                             hide_index=True, width="stretch")
        with st.expander("Prévia em ordem cronológica"):
            st.dataframe(pd.DataFrame([dict(data=t.raw.date, histórico=" ".join(t.raw.historico.split()),
                                            descrição=" ".join(t.raw.descricao.split()), valor=format_brl(t.raw.valor_cents),
                                            saldo=format_brl(t.raw.saldo_cents),
                                            situação=("nova" if t.dedup_key in new_keys else "já existente/ambígua")) for t in pv.ordered]),
                         hide_index=True, width="stretch", height=300,
                         column_config={"data": st.column_config.DateColumn(format="DD/MM/YYYY")})
        if st.button("Confirmar importação", type="primary", disabled=pv.blocking, key="btn_commit_csv"):
            r = processor.commit_import(conn, pv)
            st.session_state["import_result"] = r
            st.rerun()
    if res := st.session_state.pop("import_result", None):
        st.success(f"Importação concluída: **{res.rows_new} nova(s)**, {res.rows_existing} já existente(s), "
                   f"{res.rows_ambiguous} ambígua(s), {res.rows_invalid} inválida(s). "
                   f"{res.rows_to_review} nova(s) foram para revisão. Cópia original: `{res.saved_path}`")

# ───────────── Ambíguas ─────────────
with tab_amb:
    cands = db.list_pending_candidates(conn)
    if not cands:
        st.success("Nenhuma linha ambígua pendente.")
    else:
        st.caption("Estas linhas se parecem com movimentações já importadas (mesma data, histórico, descrição e valor), "
                   "mas o saldo difere. Podem ser a mesma operação com saldo recalculado ou outra legítima idêntica. Nada foi inserido ainda.")
    for c in cands:
        with st.container(border=True):
            st.markdown(f"**{format_date_br(c['tx_date'])}** · {' '.join(c['historico'].split())} · "
                        f"{' '.join(c['descricao_original'].split())} · **{format_brl(c['valor_cents'])}** · saldo {format_brl(c['saldo_cents'])}")
            if c["matches"]:
                st.dataframe(pd.DataFrame([dict(id=x["id"], data=x["tx_date"], valor=format_brl(x["valor_cents"]),
                                                saldo=format_brl(x["saldo_cents"])) for x in c["matches"]]),
                             hide_index=True, width="stretch")
            b1, b2, _ = st.columns([1, 1, 4])
            if b1.button("É nova", key=f"cand_new_{c['id']}"):
                processor.resolve_candidate(conn, c["id"], "new")
                st.rerun()
            if b2.button("É duplicata", key=f"cand_dup_{c['id']}"):
                processor.resolve_candidate(conn, c["id"], "duplicate")
                st.rerun()

# ───────────── Histórico ─────────────
with tab_hist:
    hist = db.list_imports(conn)
    if not hist:
        st.caption("Nenhuma importação realizada.")
    else:
        st.dataframe(pd.DataFrame([dict(
            id=h["id"], quando=h["imported_at"], arquivo=h["filename"], período=f"{format_date_br(h['first_date'])} a {format_date_br(h['last_date'])}",
            total=h["rows_total"], novas=h["rows_new"], existentes=h["rows_existing"], ambíguas=h["rows_ambiguous"],
            inválidas=h["rows_invalid"], saldo_inicial=format_brl(h["opening_balance_cents"]), saldo_final=format_brl(h["closing_balance_cents"]),
        ) for h in hist]), hide_index=True, width="stretch")
    migs = conn.execute("SELECT * FROM migrations ORDER BY id DESC").fetchall()
    if migs:
        st.subheader("Migrações do Excel")
        st.dataframe(pd.DataFrame([dict(id=m["id"], quando=m["migrated_at"], arquivo=m["filename"], linhas=m["rows_migrated"],
                                        saldo_inicial=format_brl(m["initial_balance_cents"]), limite=format_brl(m["spending_limit_cents"])) for m in migs]),
                     hide_index=True, width="stretch")

# ───────────── Migração do Excel ─────────────
with tab_xlsx:
    st.caption("Importa a planilha antiga (colunas: data, descrição, categoria, tipo, valor, …) para uma área **separada**. "
               "Nenhum registro é associado ao extrato bancário; revise-os em Movimentações → Excel migrado.")
    upx = st.file_uploader("Planilha (.xlsx)", type=["xlsx"], key="up_xlsx")
    pm = None
    if upx is not None:
        try:
            pm = migration.preview_migration(conn, upx.getvalue(), upx.name)
        except Exception as e:  # arquivo ilegível
            st.error(f"Não foi possível ler a planilha: {e}")
    if upx is not None and pm is not None:
        m = st.columns(4)
        m[0].metric("Registros", len(pm.rows))
        m[1].metric("Para revisão", pm.n_review)
        m[2].metric("Linhas ignoradas", len(pm.skipped))
        m[3].metric("Categorias novas", len(pm.categories_to_create), help=", ".join(pm.categories_to_create) or None)
        if pm.initial_balances:
            st.write("**Saldo inicial por planilha:** " + " · ".join(f"{k}: {format_brl(v)}" for k, v in pm.initial_balances.items()))
        show_issues(pm.issues)
        if pm.skipped:
            st.dataframe(pd.DataFrame(pm.skipped, columns=["planilha", "linha", "motivo"]), hide_index=True, width="stretch")
        with st.expander("Prévia dos registros"):
            st.dataframe(pd.DataFrame([dict(data=r.tx_date, descrição=r.descricao, categoria=r.categoria, tipo_excel=r.tipo_excel,
                                            valor=format_brl(r.valor_cents), tipo_novo=config.TYPE_LABELS[r.tx_type],
                                            status=config.STATUS_LABELS[r.status]) for r in pm.rows]),
                         hide_index=True, width="stretch", height=300,
                         column_config={"data": st.column_config.DateColumn(format="DD/MM/YYYY")})
        if st.button("Confirmar migração", type="primary", disabled=pm.already_migrated, key="btn_commit_xlsx"):
            st.session_state["mig_result"] = migration.commit_migration(conn, pm)
            st.rerun()
    if res := st.session_state.pop("mig_result", None):
        st.success(f"Migração concluída: {res['rows']} registro(s), {res['review']} para revisão. "
                   f"Categorias criadas: {', '.join(res['categories_created']) or 'nenhuma'}. "
                   f"Associações ampliadas: {', '.join(res['categories_widened']) or 'nenhuma'}.")
