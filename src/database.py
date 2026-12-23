"""Persistência em SQLite.

Separação de responsabilidades dos dados:
  * ORIGINAIS (imutáveis, protegidos por triggers): bank_transactions
  * PERSONALIZADOS (editáveis): classifications, categories, category_types, rules, settings
  * HISTÓRICO/AUDITORIA: imports, import_candidates
  * LEGADO (Excel antigo, separado até revisão): migrations, legacy_transactions
Valores monetários são INTEGER em centavos.
"""
from __future__ import annotations

import contextlib
import json
import sqlite3
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import config
from src.categorizer import Rule
from src.validators import normalize_text

SCHEMA_VERSION = 1
KEEP = object()   # sentinela: "não alterar este campo"


class DatabaseError(Exception):
    """Violação de integridade / operação inválida (mensagem pronta para o usuário)."""


SCHEMA = """
CREATE TABLE IF NOT EXISTS imports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  filename TEXT NOT NULL, file_sha256 TEXT NOT NULL, saved_path TEXT,
  profile TEXT, encoding TEXT, account TEXT,
  period_start TEXT, period_end TEXT, first_date TEXT, last_date TEXT,
  header_balance_cents INTEGER, opening_balance_cents INTEGER, closing_balance_cents INTEGER,
  rows_total INTEGER NOT NULL, rows_new INTEGER NOT NULL, rows_existing INTEGER NOT NULL,
  rows_ambiguous INTEGER NOT NULL, rows_invalid INTEGER NOT NULL,
  issues_json TEXT, imported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bank_transactions (          -- DADOS ORIGINAIS DO BANCO (imutáveis)
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  import_id INTEGER NOT NULL REFERENCES imports(id),
  source_row INTEGER, account TEXT,
  tx_date TEXT NOT NULL, seq INTEGER NOT NULL,           -- seq: ordem cronológica dentro do arquivo importado
  historico TEXT NOT NULL, descricao_original TEXT NOT NULL,
  valor_cents INTEGER NOT NULL, saldo_cents INTEGER,
  base_key TEXT NOT NULL, dedup_key TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_bank_base_key ON bank_transactions(base_key);
CREATE INDEX IF NOT EXISTS ix_bank_date ON bank_transactions(tx_date, seq);
CREATE TRIGGER IF NOT EXISTS trg_bank_no_update BEFORE UPDATE ON bank_transactions
BEGIN SELECT RAISE(ABORT, 'bank_transactions é imutável (dados originais do banco)'); END;
CREATE TRIGGER IF NOT EXISTS trg_bank_no_delete BEFORE DELETE ON bank_transactions
BEGIN SELECT RAISE(ABORT, 'bank_transactions não pode ser apagada automaticamente'); END;

CREATE TABLE IF NOT EXISTS categories (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, norm_name TEXT NOT NULL UNIQUE, color TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS category_types (
  category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  tx_type TEXT NOT NULL CHECK (tx_type IN ('receita','despesa','transferencia')),
  PRIMARY KEY (category_id, tx_type)
);
CREATE TABLE IF NOT EXISTS rules (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, hist_pattern TEXT, desc_pattern TEXT,
  match_mode TEXT NOT NULL DEFAULT 'contains' CHECK (match_mode IN ('contains','word','regex')),
  direction TEXT NOT NULL DEFAULT 'any' CHECK (direction IN ('any','in','out')),
  tx_type TEXT CHECK (tx_type IS NULL OR tx_type IN ('receita','despesa','transferencia')),
  category_id INTEGER REFERENCES categories(id),
  needs_review INTEGER NOT NULL DEFAULT 0, note TEXT,
  priority INTEGER NOT NULL DEFAULT 100, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS classifications (            -- INFORMAÇÕES PERSONALIZADAS (1:1 com bank_transactions)
  transaction_id INTEGER PRIMARY KEY REFERENCES bank_transactions(id),
  tx_type TEXT CHECK (tx_type IS NULL OR tx_type IN ('receita','despesa','transferencia')),
  category_id INTEGER REFERENCES categories(id),
  custom_description TEXT,
  status TEXT NOT NULL CHECK (status IN ('confirmed','auto','review')),
  rule_id INTEGER REFERENCES rules(id) ON DELETE SET NULL,
  note TEXT, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS import_candidates (          -- linhas ambíguas aguardando decisão do usuário
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  import_id INTEGER NOT NULL REFERENCES imports(id),
  source_row INTEGER, account TEXT, tx_date TEXT NOT NULL, seq INTEGER NOT NULL,
  historico TEXT NOT NULL, descricao_original TEXT NOT NULL,
  valor_cents INTEGER NOT NULL, saldo_cents INTEGER,
  base_key TEXT NOT NULL, dedup_key TEXT NOT NULL,
  matches_json TEXT NOT NULL,                            -- ids de bank_transactions parecidas
  resolution TEXT CHECK (resolution IS NULL OR resolution IN ('new','duplicate')),
  resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS migrations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  filename TEXT NOT NULL, file_sha256 TEXT NOT NULL UNIQUE, saved_path TEXT,
  rows_read INTEGER, rows_migrated INTEGER, initial_balance_cents INTEGER, spending_limit_cents INTEGER,
  report_json TEXT, migrated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS legacy_transactions (        -- Excel antigo: NÃO associado ao extrato bancário
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  migration_id INTEGER NOT NULL REFERENCES migrations(id),
  sheet TEXT NOT NULL, source_row INTEGER NOT NULL,
  tx_date TEXT NOT NULL, seq INTEGER NOT NULL,
  descricao_excel TEXT, categoria_excel TEXT, tipo_excel TEXT,
  valor_cents INTEGER NOT NULL,                          -- com sinal (despesa < 0), como “valor corrigido”
  saldo_excel_cents INTEGER,
  tx_type TEXT CHECK (tx_type IS NULL OR tx_type IN ('receita','despesa','transferencia')),
  category_id INTEGER REFERENCES categories(id),
  custom_description TEXT,
  status TEXT NOT NULL CHECK (status IN ('confirmed','auto','review')),
  note TEXT, updated_at TEXT NOT NULL,
  UNIQUE (migration_id, sheet, source_row)
);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ───────────────────────────── conexão / inicialização ─────────────────────────────
def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or config.DB_PATH)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection, seed: bool = True) -> None:
    with conn:
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    if seed and get_setting(conn, "seeded") is None:
        _seed(conn)


def _seed(conn: sqlite3.Connection) -> None:
    with conn:
        for name, types in config.SEED_CATEGORIES.items():
            create_category(conn, name, types, _commit=False)
        for r in config.SEED_RULES:
            cat_id = get_category_id(conn, r["category"]) if r.get("category") else None
            conn.execute(
                "INSERT INTO rules (name,hist_pattern,desc_pattern,match_mode,direction,tx_type,category_id,"
                "needs_review,note,priority,active) VALUES (?,?,?,?,?,?,?,?,?,?,1)",
                (r["name"], r.get("hist_pattern"), r.get("desc_pattern"), r["match_mode"], r["direction"],
                 r.get("tx_type"), cat_id, int(r["needs_review"]), r.get("note"), r["priority"]),
            )
        set_setting(conn, "seeded", "1", _commit=False)


# ───────────────────────────── settings ─────────────────────────────
def get_setting(conn, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key: str, value: str | None, _commit: bool = True) -> None:
    sql = "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
    if _commit:
        with conn:
            conn.execute(sql, (key, value))
    else:
        conn.execute(sql, (key, value))


# ───────────────────────────── categorias ─────────────────────────────
def get_category_id(conn, name: str) -> int | None:
    row = conn.execute("SELECT id FROM categories WHERE norm_name=?", (normalize_text(name),)).fetchone()
    return row["id"] if row else None


def category_type_map(conn) -> dict[int, set[str]]:
    out: dict[int, set[str]] = {r["id"]: set() for r in conn.execute("SELECT id FROM categories")}
    for r in conn.execute("SELECT category_id, tx_type FROM category_types"):
        out[r["category_id"]].add(r["tx_type"])
    return out


def list_categories(conn) -> list[dict]:
    types = category_type_map(conn)
    used_bank = dict(conn.execute("SELECT category_id, COUNT(*) FROM classifications WHERE category_id IS NOT NULL GROUP BY 1").fetchall())
    used_leg = dict(conn.execute("SELECT category_id, COUNT(*) FROM legacy_transactions WHERE category_id IS NOT NULL GROUP BY 1").fetchall())
    used_rules = dict(conn.execute("SELECT category_id, COUNT(*) FROM rules WHERE category_id IS NOT NULL GROUP BY 1").fetchall())
    return [
        dict(id=r["id"], name=r["name"], color=r["color"], types=sorted(types[r["id"]]),
             n_transactions=used_bank.get(r["id"], 0) + used_leg.get(r["id"], 0),
             n_rules=used_rules.get(r["id"], 0))
        for r in conn.execute("SELECT * FROM categories ORDER BY norm_name")
    ]


def _check_types(types) -> list[str]:
    types = list(dict.fromkeys(types))
    bad = [t for t in types if t not in config.TX_TYPES]
    if bad:
        raise DatabaseError(f"Tipo(s) financeiro(s) inválido(s): {bad}")
    return types


def create_category(conn, name: str, types, color: str | None = None, _commit: bool = True) -> int:
    name = " ".join((name or "").split())
    if not name:
        raise DatabaseError("O nome da categoria não pode ser vazio.")
    if get_category_id(conn, name) is not None:
        raise DatabaseError(f"Já existe uma categoria com o nome “{name}”.")
    types = _check_types(types)
    if not types:
        raise DatabaseError("Associe a categoria a pelo menos um tipo financeiro.")
    if color is None:
        n = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
        color = config.CATEGORY_PALETTE[n % len(config.CATEGORY_PALETTE)]

    def _do():
        cur = conn.execute("INSERT INTO categories(name,norm_name,color,created_at) VALUES (?,?,?,?)",
                           (name, normalize_text(name), color, now()))
        conn.executemany("INSERT INTO category_types VALUES (?,?)", [(cur.lastrowid, t) for t in types])
        return cur.lastrowid

    if _commit:
        with conn:
            return _do()
    return _do()


def update_category(conn, category_id: int, name: str | None = None, color: str | None = None, types=None) -> None:
    row = conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
    if row is None:
        raise DatabaseError("Categoria inexistente.")
    with conn:
        if name is not None:
            name = " ".join(name.split())
            other = get_category_id(conn, name)
            if not name or (other is not None and other != category_id):
                raise DatabaseError("Nome vazio ou já usado por outra categoria.")
            conn.execute("UPDATE categories SET name=?, norm_name=? WHERE id=?", (name, normalize_text(name), category_id))
        if color is not None:
            conn.execute("UPDATE categories SET color=? WHERE id=?", (color, category_id))
        if types is not None:
            types = _check_types(types)
            if not types:
                raise DatabaseError("Associe a categoria a pelo menos um tipo financeiro.")
            removed = category_type_map(conn)[category_id] - set(types)
            for t in removed:
                n = conn.execute("SELECT COUNT(*) FROM classifications WHERE category_id=? AND tx_type=?", (category_id, t)).fetchone()[0]
                n += conn.execute("SELECT COUNT(*) FROM legacy_transactions WHERE category_id=? AND tx_type=?", (category_id, t)).fetchone()[0]
                if n:
                    raise DatabaseError(f"Não é possível remover o tipo “{config.TYPE_LABELS[t]}”: {n} movimentação(ões) usam a categoria com esse tipo.")
            conn.execute("DELETE FROM category_types WHERE category_id=?", (category_id,))
            conn.executemany("INSERT INTO category_types VALUES (?,?)", [(category_id, t) for t in types])


def delete_category(conn, category_id: int) -> None:
    info = next((c for c in list_categories(conn) if c["id"] == category_id), None)
    if info is None:
        raise DatabaseError("Categoria inexistente.")
    if info["n_transactions"] or info["n_rules"]:
        raise DatabaseError(
            f"Não é possível remover “{info['name']}”: usada por {info['n_transactions']} movimentação(ões) "
            f"e {info['n_rules']} regra(s). Reclassifique-as ou ajuste as regras antes.")
    with conn:
        conn.execute("DELETE FROM categories WHERE id=?", (category_id,))


# ───────────────────────────── regras ─────────────────────────────
def _row_to_rule(r) -> Rule:
    return Rule(r["id"], r["name"], r["hist_pattern"], r["desc_pattern"], r["match_mode"], r["direction"],
                r["tx_type"], r["category_id"], bool(r["needs_review"]), r["note"], r["priority"], bool(r["active"]))


def load_rules(conn, only_active: bool = True) -> list[Rule]:
    sql = "SELECT * FROM rules" + (" WHERE active=1" if only_active else "") + " ORDER BY priority, id"
    return [_row_to_rule(r) for r in conn.execute(sql)]


def save_rule(conn, rule: Rule) -> int:
    if not (rule.hist_pattern or rule.desc_pattern):
        raise DatabaseError("A regra precisa de ao menos um padrão (histórico ou descrição).")
    if rule.tx_type is not None and rule.tx_type not in config.TX_TYPES:
        raise DatabaseError("Tipo financeiro inválido na regra.")
    if rule.match_mode == "regex":
        import re
        for p in (rule.hist_pattern, rule.desc_pattern):
            if p:
                try:
                    re.compile(p)
                except re.error as e:
                    raise DatabaseError(f"Expressão regular inválida: {e}") from e
    vals = (rule.name, rule.hist_pattern or None, rule.desc_pattern or None, rule.match_mode, rule.direction,
            rule.tx_type, rule.category_id, int(rule.needs_review), rule.note or None, rule.priority, int(rule.active))
    with conn:
        if rule.id is None:
            return conn.execute(
                "INSERT INTO rules (name,hist_pattern,desc_pattern,match_mode,direction,tx_type,category_id,"
                "needs_review,note,priority,active) VALUES (?,?,?,?,?,?,?,?,?,?,?)", vals).lastrowid
        conn.execute(
            "UPDATE rules SET name=?,hist_pattern=?,desc_pattern=?,match_mode=?,direction=?,tx_type=?,category_id=?,"
            "needs_review=?,note=?,priority=?,active=? WHERE id=?", vals + (rule.id,))
        return rule.id


def delete_rule(conn, rule_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM rules WHERE id=?", (rule_id,))


# ───────────────────────────── importações / movimentações bancárias ─────────────────────────────
def insert_import(conn, **f) -> int:
    f.setdefault("imported_at", now())
    if not isinstance(f.get("issues_json", ""), str):
        f["issues_json"] = json.dumps([asdict(i) for i in f["issues_json"]], ensure_ascii=False)
    cols = ",".join(f)
    cur = conn.execute(f"INSERT INTO imports ({cols}) VALUES ({','.join('?' * len(f))})", tuple(f.values()))
    return cur.lastrowid


def list_imports(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM imports ORDER BY id DESC")]


def load_existing_keys(conn) -> dict:
    """Índices usados para reconhecer movimentações já importadas."""
    dedup, by_base = {}, {}
    for r in conn.execute("SELECT id, base_key, dedup_key FROM bank_transactions"):
        dedup[r["dedup_key"]] = r["id"]
        by_base.setdefault(r["base_key"], []).append(r["id"])
    dup_keys, pending = set(), set()
    for r in conn.execute("SELECT dedup_key, resolution FROM import_candidates"):
        if r["resolution"] == "duplicate":
            dup_keys.add(r["dedup_key"])
        elif r["resolution"] is None:
            pending.add(r["dedup_key"])
    return dict(dedup=dedup, by_base=by_base, dup_keys=dup_keys, pending=pending)


def insert_bank_transaction(conn, import_id: int, row: dict) -> int:
    cur = conn.execute(
        "INSERT INTO bank_transactions (import_id,source_row,account,tx_date,seq,historico,descricao_original,"
        "valor_cents,saldo_cents,base_key,dedup_key,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (import_id, row["source_row"], row["account"], row["tx_date"], row["seq"], row["historico"],
         row["descricao_original"], row["valor_cents"], row["saldo_cents"], row["base_key"], row["dedup_key"], now()))
    return cur.lastrowid


def insert_classification(conn, tx_id: int, tx_type, category_id, status, rule_id=None, note=None) -> None:
    conn.execute(
        "INSERT INTO classifications (transaction_id,tx_type,category_id,status,rule_id,note,updated_at) VALUES (?,?,?,?,?,?,?)",
        (tx_id, tx_type, category_id, status, rule_id, note, now()))


def insert_candidate(conn, import_id: int, row: dict, matches: list[int]) -> int:
    cur = conn.execute(
        "INSERT INTO import_candidates (import_id,source_row,account,tx_date,seq,historico,descricao_original,"
        "valor_cents,saldo_cents,base_key,dedup_key,matches_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (import_id, row["source_row"], row["account"], row["tx_date"], row["seq"], row["historico"],
         row["descricao_original"], row["valor_cents"], row["saldo_cents"], row["base_key"], row["dedup_key"],
         json.dumps(matches)))
    return cur.lastrowid


def list_pending_candidates(conn) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM import_candidates WHERE resolution IS NULL ORDER BY tx_date, seq"):
        d = dict(r)
        ids = json.loads(d["matches_json"])
        d["matches"] = [dict(x) for x in conn.execute(
            f"SELECT id, tx_date, historico, descricao_original, valor_cents, saldo_cents FROM bank_transactions "
            f"WHERE id IN ({','.join('?' * len(ids))})", ids)] if ids else []
        out.append(d)
    return out


def count_pending_candidates(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM import_candidates WHERE resolution IS NULL").fetchone()[0]


def mark_candidate(conn, candidate_id: int, resolution: str) -> None:
    conn.execute("UPDATE import_candidates SET resolution=?, resolved_at=? WHERE id=? AND resolution IS NULL",
                 (resolution, now(), candidate_id))


def candidate_as_row(conn, candidate_id: int) -> dict:
    r = conn.execute("SELECT * FROM import_candidates WHERE id=?", (candidate_id,)).fetchone()
    if r is None:
        raise DatabaseError("Candidato inexistente.")
    return dict(r)


def category_info(conn, category_id: int | None) -> dict | None:
    if category_id is None:
        return None
    r = conn.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
    return dict(r) if r else None


# ───────────────────────────── classificação (edição pelo usuário) ─────────────────────────────
def _validate_class(conn, tx_type, category_id) -> None:
    if tx_type is not None and tx_type not in config.TX_TYPES:
        raise DatabaseError(f"Tipo inválido: {tx_type}")
    if category_id is not None:
        allowed = category_type_map(conn).get(category_id)
        if allowed is None:
            raise DatabaseError("Categoria inexistente.")
        if tx_type is not None and tx_type not in allowed:
            nome = category_info(conn, category_id)["name"]
            raise DatabaseError(f"A categoria “{nome}” não está associada ao tipo “{config.TYPE_LABELS[tx_type]}”. "
                                "Ajuste a associação em Configurações ou escolha outra categoria.")


def set_classification(conn, tx_id: int, *, tx_type, category_id, custom_description=KEEP,
                       status: str = config.CONFIRMED, note=None) -> None:
    """Grava a classificação escolhida pelo usuário (nunca toca nos dados originais do banco)."""
    _validate_class(conn, tx_type, category_id)
    if status not in (config.CONFIRMED, config.AUTO, config.REVIEW):
        raise DatabaseError("Status inválido.")
    with conn:
        cur = conn.execute("UPDATE classifications SET tx_type=?, category_id=?, status=?, rule_id=NULL, note=?, updated_at=? "
                           "WHERE transaction_id=?", (tx_type, category_id, status, note, now(), tx_id))
        if cur.rowcount == 0:
            raise DatabaseError("Movimentação inexistente.")
        if custom_description is not KEEP:
            conn.execute("UPDATE classifications SET custom_description=? WHERE transaction_id=?",
                         ((custom_description or "").strip() or None, tx_id))


def set_description(conn, tx_id: int, text: str | None) -> None:
    with conn:
        conn.execute("UPDATE classifications SET custom_description=?, updated_at=? WHERE transaction_id=?",
                     ((text or "").strip() or None, now(), tx_id))


def apply_suggestion(conn, tx_id: int, suggestion, *, only_unconfirmed: bool = True) -> bool:
    """Aplica uma sugestão de regra. Nunca sobrescreve 'confirmed' nem a descrição personalizada."""
    sql = ("UPDATE classifications SET tx_type=?, category_id=?, status=?, rule_id=?, note=?, updated_at=? "
           "WHERE transaction_id=?" + (" AND status != 'confirmed'" if only_unconfirmed else ""))
    with conn:
        cur = conn.execute(sql, (suggestion.tx_type, suggestion.category_id, suggestion.status,
                                 suggestion.rule_id, suggestion.note, now(), tx_id))
    return cur.rowcount > 0


# ───────────────────────────── legado (Excel) ─────────────────────────────
def set_legacy_classification(conn, legacy_id: int, *, tx_type, category_id, custom_description=KEEP,
                              status: str = config.CONFIRMED) -> None:
    _validate_class(conn, tx_type, category_id)
    with conn:
        cur = conn.execute("UPDATE legacy_transactions SET tx_type=?, category_id=?, status=?, updated_at=? WHERE id=?",
                           (tx_type, category_id, status, now(), legacy_id))
        if cur.rowcount == 0:
            raise DatabaseError("Movimentação legada inexistente.")
        if custom_description is not KEEP:
            conn.execute("UPDATE legacy_transactions SET custom_description=? WHERE id=?",
                         ((custom_description or "").strip() or None, legacy_id))


def set_legacy_description(conn, legacy_id: int, text: str | None) -> None:
    with conn:
        conn.execute("UPDATE legacy_transactions SET custom_description=?, updated_at=? WHERE id=?",
                     ((text or "").strip() or None, now(), legacy_id))


# ───────────────────────────── leitura para análise ─────────────────────────────
def fetch_transactions(conn, include_legacy: bool = True) -> list[dict]:
    sql = """
    SELECT t.id AS id, 'banco' AS origem, t.tx_date, t.seq, t.historico, t.descricao_original,
           c.custom_description, t.valor_cents, t.saldo_cents, c.tx_type, c.category_id,
           cat.name AS categoria, c.status, c.note
    FROM bank_transactions t
    JOIN classifications c ON c.transaction_id = t.id
    LEFT JOIN categories cat ON cat.id = c.category_id
    """
    if include_legacy:
        sql += """
    UNION ALL
    SELECT l.id, 'excel', l.tx_date, l.seq, COALESCE(l.tipo_excel,''), COALESCE(l.descricao_excel,''),
           l.custom_description, l.valor_cents, l.saldo_excel_cents, l.tx_type, l.category_id,
           cat.name, l.status, l.note
    FROM legacy_transactions l LEFT JOIN categories cat ON cat.id = l.category_id
    """
    return [dict(r) for r in conn.execute(sql + " ORDER BY tx_date, origem, seq")]


# ───────────────────────────── backup ─────────────────────────────
def backup_database(conn, dest_dir: Path | None = None) -> Path:
    dest_dir = Path(dest_dir or config.BACKUP_DIR)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"financeiro_backup_{datetime.now():%Y%m%d_%H%M%S}.db"
    with contextlib.closing(sqlite3.connect(str(dest))) as dst:
        conn.backup(dst)
    return dest
