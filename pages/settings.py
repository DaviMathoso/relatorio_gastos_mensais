"""Configurações — categorias, regras de classificação, limite de gasto e dados (backup/exportação)."""
from datetime import datetime
from decimal import Decimal

import pandas as pd
import streamlit as st

import config
from src import categorizer, database as db, processor, ui
from src.validators import format_brl

conn = ui.get_conn()
TL = config.TYPE_LABELS
MODES = {"contains": "contém", "word": "palavra inteira", "regex": "expressão regular"}
DIRS = {"any": "qualquer", "in": "entrada (+)", "out": "saída (−)"}

st.title("Configurações")
tab_cat, tab_rules, tab_pref, tab_data = st.tabs(["Categorias", "Regras de classificação", "Preferências", "Dados e backup"])

# ───────────── Categorias ─────────────
with tab_cat:
    cats = db.list_categories(conn)
    st.dataframe(pd.DataFrame([dict(Categoria=c["name"], Tipos=", ".join(TL[t] for t in c["types"]), Cor=c["color"],
                                    Movimentações=c["n_transactions"], Regras=c["n_rules"]) for c in cats]),
                 hide_index=True, width="stretch",
                 column_config={"Cor": st.column_config.TextColumn(width="small")})
    left, right = st.columns(2)
    with left, st.form("new_cat", clear_on_submit=True):
        st.markdown("**Nova categoria**")
        name = st.text_input("Nome")
        types = st.multiselect("Tipos financeiros permitidos", list(config.LABEL_TO_TYPE), default=["Despesa"])
        color = st.color_picker("Cor", value=config.CATEGORY_PALETTE[len(cats) % len(config.CATEGORY_PALETTE)])
        if st.form_submit_button("Criar"):
            try:
                db.create_category(conn, name, [config.LABEL_TO_TYPE[t] for t in types], color)
                st.rerun()
            except db.DatabaseError as e:
                st.error(str(e))
    with right:
        st.markdown("**Editar / remover**")
        by_name = {c["name"]: c for c in cats}
        sel = st.selectbox("Categoria", list(by_name), key="cat_sel")
        c = by_name[sel]
        with st.form(f"edit_cat_{c['id']}"):
            new_name = st.text_input("Nome", c["name"])
            new_types = st.multiselect("Tipos permitidos", list(config.LABEL_TO_TYPE), default=[TL[t] for t in c["types"]])
            new_color = st.color_picker("Cor", c["color"])
            if st.form_submit_button("Salvar alterações"):
                try:
                    db.update_category(conn, c["id"], new_name, new_color, [config.LABEL_TO_TYPE[t] for t in new_types])
                    st.rerun()
                except db.DatabaseError as e:
                    st.error(str(e))
        if st.button("Remover categoria", key=f"del_cat_{c['id']}"):
            try:
                db.delete_category(conn, c["id"])
                st.rerun()
            except db.DatabaseError as e:
                st.error(str(e))

# ───────────── Regras ─────────────
with tab_rules:
    st.caption("Regras são avaliadas por **prioridade** (menor primeiro); a primeira que casar vence. Textos são comparados sem acento "
               "e sem diferença de maiúsculas. Regras marcadas *sugerir apenas* mandam a movimentação para revisão.")
    rules = db.load_rules(conn, only_active=False)
    cat_by_id = {c["id"]: c["name"] for c in db.list_categories(conn)}
    st.dataframe(pd.DataFrame([dict(
        Prioridade=r.priority, Nome=r.name, Histórico=r.hist_pattern, Descrição=r.desc_pattern, Modo=MODES[r.match_mode],
        Sentido=DIRS[r.direction], Tipo=TL.get(r.tx_type, "(pelo sinal)"), Categoria=cat_by_id.get(r.category_id, "—"),
        Revisar=r.needs_review, Ativa=r.active) for r in rules]), hide_index=True, width="stretch")

    labels = {"➕ Nova regra": None} | {f"{r.priority:>3} · {r.name}": r for r in rules}
    pick = labels[st.selectbox("Regra", list(labels), key="rule_pick")]
    cat_names = {c["name"]: c["id"] for c in db.list_categories(conn)}
    with st.form(f"rule_form_{pick.id if pick else 'new'}"):
        name = st.text_input("Nome", pick.name if pick else "")
        c1, c2 = st.columns(2)
        hist = c1.text_input("Padrão no histórico (opcional)", pick.hist_pattern or "" if pick else "")
        desc = c2.text_input("Padrão na descrição (opcional)", pick.desc_pattern or "" if pick else "")
        c3, c4, c5 = st.columns(3)
        mode = c3.selectbox("Modo", list(MODES), index=list(MODES).index(pick.match_mode) if pick else 0, format_func=MODES.get)
        direction = c4.selectbox("Sentido do valor", list(DIRS), index=list(DIRS).index(pick.direction) if pick else 0, format_func=DIRS.get)
        prio = c5.number_input("Prioridade", 0, 9999, pick.priority if pick else 100)
        c6, c7 = st.columns(2)
        t_opts = ["(pelo sinal do valor)"] + list(config.LABEL_TO_TYPE)
        t_idx = 0 if not pick or not pick.tx_type else t_opts.index(TL[pick.tx_type])
        t_sel = c6.selectbox("Tipo aplicado", t_opts, index=t_idx)
        k_opts = ["(sem categoria)"] + list(cat_names)
        k_idx = 0 if not pick or pick.category_id is None else k_opts.index(cat_by_id[pick.category_id])
        k_sel = c7.selectbox("Categoria aplicada", k_opts, index=k_idx)
        note = st.text_input("Observação mostrada em “Para revisar”", pick.note or "" if pick else "")
        c8, c9 = st.columns(2)
        review = c8.checkbox("Sugerir apenas (sempre enviar para revisão)", pick.needs_review if pick else False)
        active = c9.checkbox("Ativa", pick.active if pick else True)
        b1, b2 = st.columns(2)
        save, delete = b1.form_submit_button("Salvar regra", type="primary"), b2.form_submit_button("Excluir regra", disabled=pick is None)
    if save or delete:
        try:
            if delete and pick:
                db.delete_rule(conn, pick.id)
            else:
                db.save_rule(conn, categorizer.Rule(
                    pick.id if pick else None, name.strip() or "Regra sem nome", hist.strip() or None, desc.strip() or None,
                    mode, direction, None if t_sel == t_opts[0] else config.LABEL_TO_TYPE[t_sel],
                    None if k_sel == k_opts[0] else cat_names[k_sel], review, note.strip() or None, int(prio), active))
            st.rerun()
        except db.DatabaseError as e:
            st.error(str(e))

    st.divider()
    st.markdown("**Simulador** — veja qual regra seria aplicada")
    s1, s2, s3 = st.columns([2, 3, 1])
    sim_h, sim_d = s1.text_input("Histórico", "Compra no débito"), s2.text_input("Descrição", "Auto Posto Exemplo Ltda")
    sim_v = s3.number_input("Valor", value=-50.0, step=1.0)
    sg = categorizer.suggest(sim_h, sim_d, int(Decimal(str(sim_v)) * 100), db.load_rules(conn), db.category_type_map(conn))
    rule_name = next((r.name for r in rules if r.id == sg.rule_id), "nenhuma regra")
    st.write(f"→ **{TL.get(sg.tx_type, '—')}** / **{cat_by_id.get(sg.category_id, 'sem categoria')}** · "
             f"status: *{config.STATUS_LABELS[sg.status]}* · regra: {rule_name}" + (f" · {sg.note}" if sg.note else ""))

# ───────────── Preferências ─────────────
with tab_pref:
    st.markdown("**Limite de gasto** (vem do “limite de gasto” da planilha antiga)")
    cur = db.get_setting(conn, "spending_limit_cents")
    per = db.get_setting(conn, "spending_limit_period", "none")
    PER = {"none": "Não definido", "day": "Por dia", "week": "Por semana", "month": "Por mês"}
    with st.form("limit_form"):
        val = st.number_input("Valor (R$)", min_value=0.0, step=10.0, value=(int(cur) / 100 if cur else 0.0), format="%.2f")
        period = st.selectbox("Período do limite", list(PER), index=list(PER).index(per) if per in PER else 0, format_func=PER.get,
                              help="A planilha não informa se o limite é diário, semanal ou mensal; escolha aqui.")
        if st.form_submit_button("Salvar"):
            db.set_setting(conn, "spending_limit_cents", str(int((Decimal(str(val)) * 100).to_integral_value())) if val else None)
            db.set_setting(conn, "spending_limit_period", period)
            st.success("Preferências salvas.")

# ───────────── Dados ─────────────
with tab_data:
    n_bank = conn.execute("SELECT COUNT(*) FROM bank_transactions").fetchone()[0]
    n_leg = conn.execute("SELECT COUNT(*) FROM legacy_transactions").fetchone()[0]
    st.write(f"Banco de dados: `{config.DB_PATH}` · **{n_bank}** movimentações bancárias · **{n_leg}** do Excel.")
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Backup do SQLite**")
        if st.button("Criar backup agora"):
            path = db.backup_database(conn)
            st.session_state["last_backup"] = str(path)
        if lb := st.session_state.get("last_backup"):
            st.success(f"Backup criado: `{lb}`")
            with open(lb, "rb") as fh:
                st.download_button("Baixar backup", fh.read(), file_name=lb.split("/")[-1].split("\\")[-1])
    with c2:
        st.markdown("**Reaplicar regras**")
        st.caption("Reavalia apenas movimentações NÃO confirmadas. Confirmadas e descrições personalizadas nunca são alteradas.")
        if st.button("Reaplicar regras às pendentes"):
            st.success(f"{processor.reapply_rules(conn)} movimentação(ões) reavaliadas.")
