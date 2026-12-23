"""Componentes compartilhados da interface Streamlit (conexão, filtros, editor de movimentações)."""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

import config
from src import analytics, categorizer, database as db, processor
from src.validators import format_brl, normalize_text

CUSTOM = "Personalizado"
ALL = "Todo o período"


@st.cache_resource
def get_conn():
    return db.connect()


def inject_css() -> None:
    st.markdown(
        """
        <style>
        .block-container {padding-top: 1.6rem; padding-bottom: 2rem; max-width: 1500px;}
        [data-testid="stMetricValue"] {font-size: 1.35rem;}
        [data-testid="stMetricLabel"] p {font-size: .85rem; color: #5F6B7A;}
        h1, h2, h3 {letter-spacing: -0.01em;}
        </style>
        """,
        unsafe_allow_html=True,
    )


def load_df(conn, include_legacy: bool = True) -> pd.DataFrame:
    return analytics.build_dataframe(db.fetch_transactions(conn, include_legacy=include_legacy))


# ───────────────────────────── filtro de período ─────────────────────────────
def period_filter(df: pd.DataFrame, key: str = "flt") -> tuple[date | None, date | None, bool]:
    """Filtro por mês / período, compartilhado entre páginas. Retorna (início, fim, incluir_excel)."""
    months = analytics.month_options(df)
    options = [ALL] + months[::-1] + [CUSTOM]
    c1, c2, c3 = st.columns([2, 3, 2], vertical_alignment="bottom")
    choice = c1.selectbox("Período", options, key=f"{key}_period",
                          format_func=lambda o: o if o in (ALL, CUSTOM) else f"{o[5:]}/{o[:4]}")
    start = end = None
    if choice == CUSTOM:
        lo, hi = (df["data"].min().date(), df["data"].max().date()) if len(df) else (date.today(), date.today())
        rng = c2.date_input("Intervalo", value=(lo, hi), key=f"{key}_range", format="DD/MM/YYYY")
        if isinstance(rng, (tuple, list)) and len(rng) == 2:
            start, end = rng
    elif choice != ALL:
        start, end = analytics.month_bounds(choice)
    has_legacy = bool((df["origem"] == "excel").any()) if len(df) else False
    legacy = c3.toggle("Incluir histórico do Excel", key=f"{key}_legacy", value=False,
                       disabled=not has_legacy, help="Registros migrados da planilha antiga (2025). "
                       "Ficam separados do extrato; não entram na curva de saldo.")
    return start, end, legacy


# ───────────────────────────── editor de movimentações ─────────────────────────────
def _label_options(conn):
    cats = db.list_categories(conn)
    return [c["name"] for c in cats], {c["name"]: c["id"] for c in cats}


def transaction_editor(conn, df: pd.DataFrame, key: str, *, show_reason: bool = False, height: int | None = None) -> None:
    """Tabela editável. Edita tipo, categoria e descrição personalizada; nunca os dados originais do banco."""
    if df.empty:
        st.caption("Nenhuma movimentação para exibir.")
        return
    ver = st.session_state.setdefault(f"{key}_ver", 0)
    cat_names, name_to_id = _label_options(conn)
    view = pd.DataFrame({
        "Data": df["data"].dt.date,
        "Origem": df["origem"].map({"banco": "Banco", "excel": "Excel"}),
        "Histórico": df["historico"].map(lambda s: " ".join(str(s).split())),
        "Descrição original": df["descricao_original"].map(lambda s: " ".join(str(s).split())),
        "Valor": df["valor_cents"].map(format_brl),
        "Tipo": df["tipo"].map(config.TYPE_LABELS),
        "Categoria": df["categoria"],
        "Descrição personalizada": df["descricao_custom"],
        "Confirmar": False,
    })
    if show_reason:
        view["Motivo"] = df["note"]
    view.index = df["key"].values
    disabled = [c for c in view.columns if c not in ("Tipo", "Categoria", "Descrição personalizada", "Confirmar")]
    edited = st.data_editor(
        view, key=f"{key}_ed{ver}", hide_index=True, width="stretch", height=height, disabled=disabled,
        column_config={
            "Data": st.column_config.DateColumn(format="DD/MM/YYYY", width="small"),
            "Origem": st.column_config.TextColumn(width="small"),
            "Valor": st.column_config.TextColumn(width="small"),
            "Tipo": st.column_config.SelectboxColumn(options=list(config.LABEL_TO_TYPE), width="small"),
            "Categoria": st.column_config.SelectboxColumn(options=cat_names, width="medium"),
            "Descrição personalizada": st.column_config.TextColumn(width="medium"),
            "Confirmar": st.column_config.CheckboxColumn(help="Marque para confirmar a classificação exibida.", width="small"),
        },
    )
    if st.button("Salvar alterações", key=f"{key}_save", type="primary"):
        n, errors = _save_changes(conn, view, edited, name_to_id)
        for e in errors:
            st.error(e)
        if n:
            st.session_state[f"{key}_ver"] = ver + 1
            st.session_state["_flash"] = f"{n} movimentação(ões) atualizada(s)."
            if not errors:
                st.rerun()
        elif not errors:
            st.info("Nenhuma alteração para salvar.")
    if flash := st.session_state.pop("_flash", None):
        st.success(flash)


def _clean(v):
    return None if (v is None or pd.isna(v)) else v


def _save_changes(conn, original: pd.DataFrame, edited: pd.DataFrame, name_to_id: dict) -> tuple[int, list[str]]:
    saved, errors = 0, []
    for k in edited.index:
        o, e = original.loc[k], edited.loc[k]
        o_tipo, e_tipo = _clean(o["Tipo"]), _clean(e["Tipo"])
        o_cat, e_cat = _clean(o["Categoria"]), _clean(e["Categoria"])
        o_desc, e_desc = _clean(o["Descrição personalizada"]), _clean(e["Descrição personalizada"])
        class_changed = (o_tipo != e_tipo) or (o_cat != e_cat)
        confirm = bool(e["Confirmar"])
        desc_changed = (o_desc or "") != (e_desc or "")
        if not (class_changed or confirm or desc_changed):
            continue
        origem, ident = k.split(":")
        ident = int(ident)
        label = f"{o['Data']:%d/%m/%Y} {o['Descrição original'][:30]}"
        tx_type = config.LABEL_TO_TYPE.get(e_tipo) if e_tipo else None
        cat_id = name_to_id.get(e_cat) if e_cat else None
        try:
            if class_changed or confirm:
                if cat_id is None or tx_type is None:
                    raise db.DatabaseError("Defina tipo e categoria antes de confirmar.")
                desc = e_desc if desc_changed else db.KEEP
                if origem == "banco":
                    db.set_classification(conn, ident, tx_type=tx_type, category_id=cat_id, custom_description=desc)
                else:
                    db.set_legacy_classification(conn, ident, tx_type=tx_type, category_id=cat_id, custom_description=desc)
            else:
                (db.set_description if origem == "banco" else db.set_legacy_description)(conn, ident, e_desc)
            saved += 1
        except db.DatabaseError as ex:
            errors.append(f"{label}: {ex}")
    return saved, errors


# ───────────────────────────── criar regra a partir de uma movimentação ─────────────────────────────
def rule_from_transaction_form(conn, df: pd.DataFrame, key: str) -> None:
    bank = df[df["origem"] == "banco"]
    if bank.empty:
        return
    with st.expander("Criar regra a partir de uma movimentação"):
        options = {r["key"]: f"{r['data']:%d/%m} · {' '.join(str(r['descricao_original']).split())[:38]} · {format_brl(r['valor_cents'])}"
                   for _, r in bank.head(200).iterrows()}
        k = st.selectbox("Movimentação", list(options), format_func=options.get, key=f"{key}_rk")
        row = bank[bank["key"] == k].iloc[0]
        words = normalize_text(row["descricao_original"]).split()
        pattern = st.text_input("Texto a procurar na descrição (sem acento, minúsculas)", " ".join(words[:2]), key=f"{key}_rp")
        c1, c2 = st.columns(2)
        t_label = c1.selectbox("Tipo", list(config.LABEL_TO_TYPE), index=list(config.LABEL_TO_TYPE).index(
            config.TYPE_LABELS.get(row["tipo"], "Despesa")), key=f"{key}_rt")
        tx_type = config.LABEL_TO_TYPE[t_label]
        allowed = db.category_type_map(conn)
        cats = [c for c in db.list_categories(conn) if tx_type in allowed[c["id"]]]
        cat_label = c2.selectbox("Categoria", [c["name"] for c in cats], key=f"{key}_rc")
        if st.button("Criar regra e reaplicar às pendentes", key=f"{key}_rb"):
            try:
                if not pattern.strip():
                    raise db.DatabaseError("Informe o texto a procurar.")
                cat = next(c for c in cats if c["name"] == cat_label)
                db.save_rule(conn, categorizer.Rule(
                    None, f"Regra: {pattern.strip()}", None, pattern.strip(), "contains",
                    "in" if row["valor_cents"] > 0 else "out", tx_type, cat["id"], False, None, 100))
                n = processor.reapply_rules(conn)
                st.session_state["_flash"] = f"Regra criada. {n} movimentação(ões) não confirmadas foram reavaliadas."
                st.rerun()
            except (db.DatabaseError, StopIteration) as ex:
                st.error(str(ex))
