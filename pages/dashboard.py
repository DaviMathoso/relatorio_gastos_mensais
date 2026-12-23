"""Dashboard — disposição conforme o wireframe:

  ┌ filtros ───────────────────────────────┐
  │ Gráfico 1 (evolução)  │ Gráfico 2 (dist.) │   coluna esquerda: gráfico 1 + Para revisar
  │ Para revisar          │ Indicadores       │   coluna direita : gráfico 2 (legenda abaixo) + indicadores
  └────────────────────────────────────────┘
O menu lateral é fornecido por app.py (st.navigation). Em telas estreitas o Streamlit empilha as colunas.
"""
import plotly.graph_objects as go
import streamlit as st

import config
from src import analytics, database as db, ui
from src.validators import format_brl

conn = ui.get_conn()
SEPARATORS = ",."   # decimal "," e milhar "."


def _reais(series):
    return (series / 100).tolist()


# ───────────────────────────── figuras ─────────────────────────────
def figure_evolution(df, start, end, mode: str) -> go.Figure | None:
    fig = go.Figure()
    if mode == "Saldo acumulado":
        s = analytics.balance_series(df, start, end)
        if s.empty:
            return None
        hover = [f"{d:%d/%m/%Y}<br>Saldo: <b>{format_brl(v)}</b><br>Movimento do dia: {format_brl(n, signed=True)}"
                 for d, v, n in zip(s["data"], s["saldo_cents"], s["liquido_dia_cents"])]
        fig.add_trace(go.Scatter(x=s["data"], y=_reais(s["saldo_cents"]), mode="lines+markers", name="Saldo",
                                 line=dict(color=config.TYPE_COLORS[config.TRANSFERENCIA], width=2.5),
                                 marker=dict(size=5), customdata=hover, hovertemplate="%{customdata}<extra></extra>"))
        fig.add_hline(y=0, line_width=1, line_color="#9AA3AE")
        ytitle = "Saldo em conta (R$)"
    else:
        s = analytics.spending_series(df, start, end)
        if s.empty:
            return None
        color = config.TYPE_COLORS[config.DESPESA]
        if mode == "Gastos acumulados":
            hover = [f"{d:%d/%m/%Y}<br>Acumulado: <b>{format_brl(a)}</b><br>No dia: {format_brl(v)}"
                     for d, a, v in zip(s["data"], s["acumulado_cents"], s["diario_cents"])]
            fig.add_trace(go.Scatter(x=s["data"], y=_reais(s["acumulado_cents"]), mode="lines", name="Gastos acumulados",
                                     line=dict(color=color, width=2.5), fill="tozeroy", fillcolor="rgba(194,69,61,0.10)",
                                     customdata=hover, hovertemplate="%{customdata}<extra></extra>"))
            ytitle = "Gastos acumulados (R$)"
        else:
            hover = [f"{d:%d/%m/%Y}<br>Gasto: <b>{format_brl(v)}</b> ({n} movimentação(ões))"
                     for d, v, n in zip(s["data"], s["diario_cents"], s["n"])]
            fig.add_trace(go.Bar(x=s["data"], y=_reais(s["diario_cents"]), name="Gasto diário", marker_color=color,
                                 customdata=hover, hovertemplate="%{customdata}<extra></extra>"))
            ytitle = "Gasto por dia (R$)"
    fig.update_layout(
        height=config.CHART_HEIGHT, margin=dict(l=10, r=10, t=10, b=10), separators=SEPARATORS,
        showlegend=False, hovermode="closest", plot_bgcolor="white", paper_bgcolor="rgba(0,0,0,0)",
        xaxis=dict(type="date", tickformat="%d/%m", showgrid=False, title=None),
        yaxis=dict(title=ytitle, tickprefix="R$ ", tickformat=",.0f", gridcolor="#E6EAF0", zeroline=False),
        font=dict(family=config.CHART_FONT, size=12),
    )
    return fig


def figure_distribution(df, dimension: str, metric: str, tx_type: str | None, split: bool, cat_colors: dict) -> go.Figure | None:
    if dimension == "Tipo financeiro":
        d = analytics.type_distribution(df)
        if d.empty:
            return None
        labels, values, counts = d["rotulo"].tolist(), d["valor"].tolist(), d["n"].tolist()
        colors = [config.TYPE_COLORS[t] for t in d["tipo"]]
        metric_is_freq = False
    else:
        d = analytics.category_distribution(df, tx_type, metric, split)
        if d.empty:
            return None
        labels, values, counts = d["rotulo"].tolist(), d["valor"].tolist(), d["n"].tolist()
        colors = [cat_colors.get(l.split(" · ")[0], config.UNCATEGORIZED_COLOR) for l in labels]
        metric_is_freq = metric == "frequencia"
    if metric_is_freq:
        hover = [f"<b>{l}</b><br>{int(v)} movimentação(ões)" for l, v in zip(labels, values)]
        shown = values
    else:
        hover = [f"<b>{l}</b><br>{format_brl(int(v))}<br>{n} movimentação(ões)" for l, v, n in zip(labels, values, counts)]
        shown = [v / 100 for v in values]
    fig = go.Figure(go.Pie(labels=labels, values=shown, hole=0.5, sort=False, direction="clockwise",
                           marker=dict(colors=colors, line=dict(color="white", width=2)),
                           textinfo="percent", customdata=hover, hovertemplate="%{customdata}<extra></extra>"))
    fig.update_layout(
        height=config.CHART_HEIGHT + 40, margin=dict(l=10, r=10, t=10, b=10), separators=SEPARATORS,
        legend=dict(orientation="h", yanchor="top", y=-0.02, xanchor="center", x=0.5),   # legenda ABAIXO (wireframe)
        paper_bgcolor="rgba(0,0,0,0)", font=dict(family=config.CHART_FONT, size=12),
    )
    return fig


PLOT_CFG = {"displaylogo": False, "responsive": True}

# ───────────────────────────── dados e filtros ─────────────────────────────
st.title("Dashboard")
all_df = ui.load_df(conn, include_legacy=True)
if all_df.empty:
    st.info("Ainda não há movimentações. Importe um extrato em **Importação**.")
    st.stop()

start, end, legacy = ui.period_filter(all_df, key="flt")
df = analytics.filter_df(all_df, start, end, include_legacy=legacy)
cat_colors = {c["name"]: c["color"] for c in db.list_categories(conn)}

left, right = st.columns([1.15, 1], gap="medium")

# ── B. Gráfico 1: evolução ──
with left:
    with st.container(border=True):
        st.subheader("Evolução")
        mode = st.radio("Visualização", ["Gastos acumulados", "Gasto diário", "Saldo acumulado"],
                        horizontal=True, label_visibility="collapsed", key="evo_mode")
        fig = figure_evolution(df, start, end, mode)
        if fig is None:
            st.caption("Sem dados para este período/visualização.")
        else:
            st.plotly_chart(fig, width="stretch", config=PLOT_CFG)
        if mode == "Saldo acumulado":
            st.caption("Saldo informado pelo banco ao fim de cada dia (inclui transferências). O Excel antigo não entra nesta curva.")
        else:
            st.caption("Somente movimentações do tipo Despesa; transferências e aplicações não contam como gasto.")

# ── D. Gráfico 2: distribuição ──
with right:
    with st.container(border=True):
        st.subheader("Distribuição")
        dim = st.radio("Dimensão", ["Categoria", "Tipo financeiro"], horizontal=True, key="dist_dim",
                       label_visibility="collapsed")
        tx_type, metric, split = config.DESPESA, "valor", False
        if dim == "Categoria":
            c1, c2 = st.columns(2)
            t_opts = {"Despesas": config.DESPESA, "Receitas": config.RECEITA, "Transferências": config.TRANSFERENCIA, "Todos os tipos": None}
            tx_type = t_opts[c1.selectbox("Tipo", list(t_opts), key="dist_type")]
            metric = {"Valor (R$)": "valor", "Frequência": "frequencia"}[c2.selectbox("Medida", ["Valor (R$)", "Frequência"], key="dist_metric")]
            split = st.checkbox("Separar categorias por tipo (ex.: Pix · Despesa × Pix · Receita)", key="dist_split")
        fig2 = figure_distribution(df, dim, metric, tx_type, split, cat_colors)
        if fig2 is None:
            st.caption("Sem dados para este período/seleção.")
        else:
            st.plotly_chart(fig2, width="stretch", config=PLOT_CFG)
            st.caption("Clique na legenda para ocultar/mostrar itens. Transferências aparecem em valor bruto (módulo).")

# ── C. Para revisar ──
with left:
    with st.container(border=True):
        queue = analytics.review_queue(df)
        total_review = len(queue)
        st.subheader(f"Para revisar ({total_review})")
        pending = db.count_pending_candidates(conn)
        if pending:
            st.warning(f"{pending} linha(s) de importação são ambíguas (podem ser duplicatas) e aguardam decisão.")
            st.page_link("pages/import_data.py", label="Resolver em Importação", icon=":material/arrow_forward:")
        if queue.empty:
            st.success("Nada pendente neste período.")
        else:
            st.caption("Sugestões das regras já vêm preenchidas. Ajuste e marque **Confirmar**, ou apenas edite tipo/categoria.")
            ui.transaction_editor(conn, queue.head(config.REVIEW_PANEL_MAX_ROWS), key="dash_review", show_reason=True, height=320)
            if total_review > config.REVIEW_PANEL_MAX_ROWS:
                st.caption(f"Mostrando {config.REVIEW_PANEL_MAX_ROWS} de {total_review}. Veja todas em Movimentações.")
            ui.rule_from_transaction_form(conn, queue.head(config.REVIEW_PANEL_MAX_ROWS), key="dash_rule")

# ── E. Painel complementar: indicadores (modular) ──
def indicators(k: analytics.Kpis) -> list[tuple[str, str, str | None]]:
    """(rótulo, valor, ajuda). Para adicionar um indicador, acrescente uma tupla aqui."""
    return [
        ("Receitas", format_brl(k.receitas), None),
        ("Despesas", format_brl(k.despesas), None),
        ("Transferências (bruto)", format_brl(k.transf_bruto),
         f"Entradas {format_brl(k.transf_entradas)} · Saídas {format_brl(k.transf_saidas)} · Líquido {format_brl(k.transf_liquido, signed=True)}"),
        ("Resultado operacional", format_brl(k.resultado_operacional, signed=True), "Receitas − Despesas (sem transferências)."),
        ("Variação do saldo", format_brl(k.variacao_saldo, signed=True), "Soma de todas as movimentações, inclusive transferências."),
        ("Movimentações", str(k.n), f"{k.n_revisar} para revisar"),
    ]


with right:
    with st.container(border=True):
        st.subheader("Indicadores")
        kp = analytics.compute_kpis(df)
        items = indicators(kp)
        for i in range(0, len(items), 2):
            cols = st.columns(2)
            for col, (label, value, help_) in zip(cols, items[i:i + 2]):
                col.metric(label, value, help=help_)
        st.caption(f"Entradas de transferência {format_brl(kp.transf_entradas)} · saídas {format_brl(kp.transf_saidas)}.")
        limit = db.get_setting(conn, "spending_limit_cents")
        period = db.get_setting(conn, "spending_limit_period", "none")
        if limit and period in ("day", "week", "month"):
            u = analytics.limit_usage(df, int(limit), period)
            if len(u):
                over = int(u["excedeu"].sum())
                name = {"day": "dias", "week": "semanas", "month": "meses"}[period]
                st.metric(f"Limite de gasto ({format_brl(int(limit))}/{ {'day':'dia','week':'semana','month':'mês'}[period] })",
                          f"{over} {name} acima", help=f"Maior gasto no período: {format_brl(int(u['gasto_cents'].max()))}")
        elif limit:
            st.caption(f"Limite de gasto de {format_brl(int(limit))} definido, mas sem período. Escolha dia/semana/mês em Configurações.")
