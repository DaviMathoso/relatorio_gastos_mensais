"""Configuração centralizada do projeto.

Todos os caminhos, parâmetros de processamento, cores e dados iniciais (semente)
ficam aqui. Para mudar onde o banco ou os arquivos ficam, altere SOMENTE este arquivo.
Os caminhos são relativos à raiz do projeto (a pasta onde este arquivo está).
"""
from __future__ import annotations

import importlib
import os
from pathlib import Path

# ───────────── Configuração LOCAL (opcional, fora do Git) ─────────────
# Crie `config_local.py` (copie de `config_local.example.py`) para colocar aqui o SEU nome, regras
# pessoais, caminhos e cores sem alterar este arquivo versionado. Veja docs/PERSONALIZAR.md.
try:
    _local = None if os.environ.get("CF_IGNORE_LOCAL") == "1" else importlib.import_module("config_local")
except ImportError:
    _local = None


def _opt(name, default):
    return getattr(_local, name, default)


# ──────────────────────────── Caminhos ────────────────────────────
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "database" / "financeiro.db"   # banco SQLite
IMPORTS_DIR = DATA_DIR / "imports"                  # cópias originais dos CSV/Excel importados
EXPORTS_DIR = DATA_DIR / "exports"                  # exportações das movimentações classificadas
BACKUP_DIR = DATA_DIR / "exports" / "backups"       # backups do SQLite

# ───────────────────── Tipos financeiros (valores gravados) ─────────────────────
RECEITA, DESPESA, TRANSFERENCIA = "receita", "despesa", "transferencia"
TX_TYPES = (RECEITA, DESPESA, TRANSFERENCIA)
TYPE_LABELS = {RECEITA: "Receita", DESPESA: "Despesa", TRANSFERENCIA: "Transferência"}
LABEL_TO_TYPE = {v: k for k, v in TYPE_LABELS.items()}

# Status de classificação de uma movimentação
CONFIRMED, AUTO, REVIEW = "confirmed", "auto", "review"
STATUS_LABELS = {CONFIRMED: "Confirmada", AUTO: "Automática", REVIEW: "Para revisar"}

# ───────────────────────── Processamento de extratos ─────────────────────────
CSV_ENCODINGS = ("utf-8-sig", "latin-1")   # tentadas em ordem; latin-1 (ISO-8859-1) é o do banco
CSV_DELIMITER = ";"
CSV_HEADER_SEARCH_LINES = 60               # até onde procurar a linha de cabeçalho da tabela
# Nomes de coluna aceitos (comparação sem acento/maiúsculas). Para outro banco, acrescente aliases.
CSV_COLUMN_ALIASES = {
    "date": ("data lancamento", "data", "data do lancamento", "data movimentacao"),
    "historico": ("historico",),
    "descricao": ("descricao",),
    "valor": ("valor",),
    "saldo": ("saldo",),
}
# Limite de linhas por dia para checar se a ordem reconstruída pelos saldos é única
ORDER_UNIQUENESS_MAX_ROWS = 12

# Migração do Excel antigo
LEGACY_TRANSFER_CATEGORIES = ("aplicacao", "poupanca")   # nomes normalizados (sem acento)

# ───────────────────────── Interface ─────────────────────────
APP_TITLE = "Controle Financeiro"
APP_ICON = "💶"
CHART_HEIGHT = 340
CHART_FONT = "sans-serif"
TYPE_COLORS = {RECEITA: "#2E7D5B", DESPESA: "#C2453D", TRANSFERENCIA: "#4F6D9A"}
UNCATEGORIZED_LABEL = "Sem categoria"
UNCATEGORIZED_COLOR = "#9AA3AE"
CATEGORY_PALETTE = (
    "#4F6D9A", "#C2453D", "#2E7D5B", "#C48A2C", "#7A5C99", "#2A8C9B",
    "#B5617F", "#6B7F3A", "#8C6D4F", "#5F6B7A",
)
REVIEW_PANEL_MAX_ROWS = 30   # linhas exibidas no painel "Para revisar" do Dashboard

# ───────────────────────── Dados iniciais (semente) ─────────────────────────
# Titular(es) da conta: Pix/TED com esse nome são SUGERIDOS como Transferência (sempre em revisão).
# Troque pelo seu nome em `config_local.py` (não edite aqui, para não versionar dados pessoais).
OWN_NAMES = _opt("OWN_NAMES", ("Maria Exemplo da Silva",))

# categoria -> tipos permitidos
SEED_CATEGORIES = {
    "Alimentação": (DESPESA,),
    "Transporte": (DESPESA,),
    "Compras": (DESPESA,),
    "Lazer": (DESPESA,),
    "Saúde": (DESPESA,),
    "Moradia": (DESPESA,),
    "Educação": (DESPESA,),
    "Assinaturas": (DESPESA,),
    "Salário": (RECEITA,),
    "Rendimentos": (RECEITA,),
    "Aplicação": (TRANSFERENCIA,),
    "Transferência entre contas": (TRANSFERENCIA,),
    "Outros": (RECEITA, DESPESA, TRANSFERENCIA),
}

# Regras iniciais de classificação (editáveis em Configurações). Menor prioridade = avaliada primeiro.
# match_mode: contains (contém, sem acento/caixa) | word (palavra inteira) | regex
# needs_review=True => a regra apenas SUGERE; a movimentação vai para o painel "Para revisar".
SEED_RULES = [
    # Pix com o nome do titular: contexto de transferência própria (nunca automático)
    *[dict(name=f"Pix com nome do titular ({n})", hist_pattern="pix", desc_pattern=n,
           match_mode="contains", direction="any", tx_type=TRANSFERENCIA,
           category="Transferência entre contas", needs_review=True, priority=10,
           note="Nome igual ao do titular: possível transferência entre contas próprias. Confirme.")
      for n in OWN_NAMES],
    dict(name="Pagamento de fatura de cartão", hist_pattern="pagamento efetuado",
         desc_pattern="pagamento fatura", match_mode="contains", direction="out",
         tx_type=None, category=None, needs_review=True, priority=20,
         note="Pagamento de fatura: confirme se é Despesa ou Transferência (evite contar compras do cartão duas vezes)."),
    dict(name="Rendimentos/proventos B3", hist_pattern="credito evento b3",
         desc_pattern=r"rendimento|juros s/capital|dividendo", match_mode="regex", direction="in",
         tx_type=RECEITA, category="Rendimentos", needs_review=False, priority=30, note=None),
    dict(name="Outros eventos B3", hist_pattern="credito evento b3", desc_pattern=None,
         match_mode="contains", direction="any", tx_type=None, category=None,
         needs_review=True, priority=31,
         note="Evento B3 não reconhecido (pode ser amortização/resgate = Transferência)."),
    dict(name="Recebimento recorrente (salário?) — EXEMPLO", hist_pattern=None, desc_pattern="empresa exemplo",
         match_mode="contains", direction="in", tx_type=RECEITA, category="Salário",
         needs_review=True, priority=40,
         note="Recebimento recorrente da mesma empresa: confirme se é salário."),
    dict(name="Supermercados", hist_pattern=None, desc_pattern="supermerc", match_mode="contains",
         direction="out", tx_type=DESPESA, category="Alimentação", needs_review=False, priority=50, note=None),
    dict(name="Postos de combustível", hist_pattern=None, desc_pattern="posto", match_mode="word",
         direction="out", tx_type=DESPESA, category="Transporte", needs_review=False, priority=51, note=None),
    dict(name="Aplicativos de transporte", hist_pattern=None, desc_pattern="uber", match_mode="word",
         direction="out", tx_type=DESPESA, category="Transporte", needs_review=False, priority=52, note=None),
    dict(name="Estacionamento", hist_pattern=None, desc_pattern="estacionamento", match_mode="contains",
         direction="out", tx_type=DESPESA, category="Transporte", needs_review=False, priority=53, note=None),
    dict(name="Transporte coletivo", hist_pattern=None, desc_pattern=r"onibus|bilhete unico|metro",
         match_mode="regex", direction="out", tx_type=DESPESA, category="Transporte",
         needs_review=True, priority=54, note="Parece transporte coletivo; confirme."),
    dict(name="Restaurantes e lanchonetes", hist_pattern=None,
         desc_pattern=r"\b(lanches?|restaurante|churrascaria|sorvetes?|cafe|bar|gastronomia|padaria)\b",
         match_mode="regex", direction="out", tx_type=DESPESA, category="Alimentação",
         needs_review=False, priority=60, note=None),
    dict(name="Assinaturas de streaming", hist_pattern=None, desc_pattern=r"spotify|netflix",
         match_mode="regex", direction="out", tx_type=DESPESA, category="Assinaturas",
         needs_review=False, priority=70, note=None),
    dict(name="Apple (assinatura ou compra?)", hist_pattern=None, desc_pattern="apple.com/bill",
         match_mode="contains", direction="out", tx_type=DESPESA, category="Assinaturas",
         needs_review=True, priority=71, note="Cobrança Apple pode ser assinatura ou compra avulsa."),
]

# ───────────── Regras extras e sobreposições vindas de config_local.py ─────────────
SEED_RULES = SEED_RULES + list(_opt("EXTRA_SEED_RULES", []))
if _local is not None:
    for _name in dir(_local):
        if _name.isupper() and _name not in ("SEED_RULES",):
            globals()[_name] = getattr(_local, _name)    # ex.: DB_PATH, TYPE_COLORS, CHART_HEIGHT
