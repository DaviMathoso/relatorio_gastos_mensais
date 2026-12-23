"""Migração da planilha Excel antiga para o SQLite (tabela `legacy_transactions`).

Princípios:
  * Os registros do Excel ficam SEPARADOS das movimentações bancárias. Nenhuma associação presumida.
  * Datas, categorias, tipos, descrições, valores e saldos são preservados.
  * Colunas são localizadas por NOME; o saldo inicial é a linha sem data com saldo preenchido (era G2).
  * O 'valor corrigido' é RECALCULADO (valor + tipo) em centavos; o saldo do Excel é apenas conferido.
  * Categorias 'aplicação'/'poupança' como despesa são sugeridas como Transferência e vão para revisão.
"""
from __future__ import annotations

import hashlib
import io
import json
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd

import config
from src import database as db
from src.processor import _save_original
from src.validators import Issue, format_brl, normalize_text

COLUMN_ALIASES = {
    "data": ("data",), "descricao": ("descricao",), "categoria": ("categoria",), "tipo": ("tipo",),
    "valor": ("valor",), "valor_corrigido": ("valor corrigido",), "saldo": ("saldo",),
    "limite": ("limite de gasto", "limite"),
}


@dataclass
class LegacyRow:
    sheet: str
    source_row: int
    seq: int
    tx_date: date
    descricao: str | None
    categoria: str            # nome normalizado para exibição (1ª letra maiúscula, sem espaços sobrando)
    categoria_original: str   # como estava no Excel
    tipo_excel: str
    valor_cents: int          # com sinal
    saldo_excel_cents: int | None
    tx_type: str
    status: str
    note: str | None


@dataclass
class MigrationPreview:
    filename: str
    data: bytes
    sha256: str
    rows: list[LegacyRow]
    skipped: list[tuple[str, int, str]]
    issues: list[Issue]
    initial_balances: dict[str, int]
    spending_limit_cents: int | None
    categories_to_create: list[str]
    already_migrated: bool = False

    @property
    def n_review(self) -> int:
        return sum(r.status == config.REVIEW for r in self.rows)


def _to_cents(v) -> int:
    return int((Decimal(str(v)) * 100).to_integral_value())


def _colmap(columns) -> dict[str, str]:
    out = {}
    for key, names in COLUMN_ALIASES.items():
        for c in columns:
            if normalize_text(str(c)) in names and key not in out:
                out[key] = c
    return out


def _display_name(raw: str) -> str:
    s = " ".join(raw.split())
    return s[:1].upper() + s[1:]


def read_workbook(data: bytes) -> tuple[list[LegacyRow], list, list[Issue], dict, int | None]:
    issues: list[Issue] = []
    rows: list[LegacyRow] = []
    skipped: list[tuple[str, int, str]] = []
    initial: dict[str, int] = {}
    limit: int | None = None
    xl = pd.ExcelFile(io.BytesIO(data))
    seq = 0
    renamed: dict[str, str] = {}
    for sheet in xl.sheet_names:
        df = xl.parse(sheet)
        cm = _colmap(df.columns)
        missing = [k for k in ("data", "categoria", "tipo", "valor") if k not in cm]
        if missing:
            issues.append(Issue("warning", "SHEET_SKIPPED", f"Planilha “{sheet}” ignorada: faltam colunas {missing}."))
            continue
        if "limite" in cm and df[cm["limite"]].notna().any():
            lim = _to_cents(df[cm["limite"]].dropna().iloc[0])
            limit = lim if limit is None else limit
        running: int | None = None
        mismatches = blank = 0
        last_date = None
        unordered = False
        for idx, r in df.iterrows():
            excel_row = int(idx) + 2   # cabeçalho = linha 1
            d = r[cm["data"]]
            saldo_raw = r[cm["saldo"]] if "saldo" in cm else None
            if pd.isna(d):
                if running is None and "saldo" in cm and pd.notna(saldo_raw):
                    running = initial[sheet] = _to_cents(saldo_raw)   # saldo inicial (antiga célula G2)
                elif pd.notna(r[cm["valor"]]):
                    skipped.append((sheet, excel_row, "valor sem data"))
                else:
                    blank += 1
                continue
            tipo = normalize_text(str(r[cm["tipo"]])) if pd.notna(r[cm["tipo"]]) else ""
            if tipo not in ("despesa", "receita"):
                skipped.append((sheet, excel_row, f"tipo não reconhecido: {r[cm['tipo']]!r}"))
                continue
            if pd.isna(r[cm["valor"]]):
                skipped.append((sheet, excel_row, "valor ausente"))
                continue
            try:
                dd = pd.Timestamp(d).date()
            except Exception:
                skipped.append((sheet, excel_row, f"data inválida: {d!r}"))
                continue
            cents = _to_cents(r[cm["valor"]])
            signed = -cents if tipo == "despesa" else cents
            if running is not None:
                running += signed
            saldo_x = _to_cents(saldo_raw) if "saldo" in cm and pd.notna(saldo_raw) else None
            if running is not None and saldo_x is not None and running != saldo_x:
                mismatches += 1
            if last_date and dd < last_date:
                unordered = True
            last_date = dd

            cat_raw = str(r[cm["categoria"]]) if pd.notna(r[cm["categoria"]]) else ""
            cat = _display_name(cat_raw) if cat_raw.strip() else "Outros"
            if cat_raw != cat_raw.strip() or "  " in cat_raw:
                renamed[cat_raw] = cat
            desc = str(r[cm["descricao"]]).strip() if "descricao" in cm and pd.notna(r[cm["descricao"]]) else None
            tx_type, status, note = tipo, config.CONFIRMED, None
            if normalize_text(cat) in config.LEGACY_TRANSFER_CATEGORIES:
                status = config.REVIEW
                if tipo == "despesa":
                    tx_type = config.TRANSFERENCIA
                    note = (f"Excel: despesa em “{cat}”. Sugerido: Transferência (dinheiro movido para investimento/poupança). Confirme.")
                else:
                    note = (f"Excel: receita em “{cat}”. Pode ser rendimento (Receita) ou resgate (Transferência). Confirme.")
            rows.append(LegacyRow(sheet, excel_row, seq, dd, desc or None, cat, cat_raw, tipo, signed, saldo_x, tx_type, status, note))
            seq += 1
        if blank:
            issues.append(Issue("info", "BLANK_ROWS", f"Planilha “{sheet}”: {blank} linha(s) em branco (apenas fórmulas) ignorada(s)."))
        if mismatches:
            issues.append(Issue("warning", "EXCEL_BALANCE_MISMATCH",
                                f"Planilha “{sheet}”: {mismatches} saldo(s) do Excel diferem do recalculado (saldo inicial + valores). Valores do Excel preservados; nada foi corrigido."))
        if unordered:
            issues.append(Issue("info", "EXCEL_NOT_CHRONOLOGICAL", f"Planilha “{sheet}”: linhas fora de ordem cronológica."))
    for raw, shown in renamed.items():
        issues.append(Issue("info", "CATEGORY_NORMALIZED", f"Categoria {raw!r} normalizada para “{shown}” (espaços/maiúsculas)."))
    return rows, skipped, issues, initial, limit


def preview_migration(conn, data: bytes, filename: str) -> MigrationPreview:
    rows, skipped, issues, initial, limit = read_workbook(data)
    sha = hashlib.sha256(data).hexdigest()
    if skipped:
        issues.append(Issue("info", "ROWS_SKIPPED", f"{len(skipped)} linha(s) sem dados de movimentação foram ignoradas (ex.: linhas em branco com fórmulas)."))
    n_rev = sum(r.status == config.REVIEW for r in rows)
    if n_rev:
        issues.append(Issue("warning", "LEGACY_REVIEW", f"{n_rev} registro(s) de aplicação/poupança ficarão marcados para revisão."))
    if limit is not None:
        issues.append(Issue("info", "SPENDING_LIMIT_FOUND",
                            f"“Limite de gasto” = {format_brl(limit)} encontrado. O período do limite (dia/semana/mês) não consta na planilha: defina-o em Configurações."))
    existing_names = {normalize_text(c["name"]) for c in db.list_categories(conn)}
    to_create = sorted({r.categoria for r in rows if normalize_text(r.categoria) not in existing_names})
    done = conn.execute("SELECT 1 FROM migrations WHERE file_sha256=?", (sha,)).fetchone() is not None
    if done:
        issues.append(Issue("warning", "ALREADY_MIGRATED", "Este arquivo já foi migrado; nada será duplicado."))
    return MigrationPreview(Path(filename).name, data, sha, rows, skipped, issues, initial, limit, to_create, done)


def commit_migration(conn, pv: MigrationPreview, directory: Path | None = None) -> dict:
    if pv.already_migrated:
        raise ValueError("Arquivo já migrado.")
    saved = _save_original(pv.data, pv.filename, pv.sha256, directory or config.IMPORTS_DIR)
    needed: dict[str, set[str]] = {}
    for r in pv.rows:
        needed.setdefault(r.categoria, set()).add(r.tx_type)
    created, widened = [], []
    with conn:
        for name, types in sorted(needed.items()):
            cid = db.get_category_id(conn, name)
            if cid is None:
                db.create_category(conn, name, sorted(types), _commit=False)
                created.append(name)
            else:
                missing = types - db.category_type_map(conn)[cid]
                if missing:   # ampliação aditiva: o Excel usava a categoria com esse tipo
                    conn.executemany("INSERT INTO category_types VALUES (?,?)", [(cid, t) for t in missing])
                    widened.append(f"{name} (+{', '.join(config.TYPE_LABELS[t] for t in sorted(missing))})")
        cur = conn.execute(
            "INSERT INTO migrations (filename,file_sha256,saved_path,rows_read,rows_migrated,initial_balance_cents,"
            "spending_limit_cents,report_json,migrated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (pv.filename, pv.sha256, str(saved), len(pv.rows) + len(pv.skipped), len(pv.rows),
             next(iter(pv.initial_balances.values()), None), pv.spending_limit_cents,
             json.dumps(dict(issues=[asdict(i) for i in pv.issues], skipped=pv.skipped, created=created, widened=widened),
                        ensure_ascii=False), db.now()))
        mid = cur.lastrowid
        for r in pv.rows:
            conn.execute(
                "INSERT INTO legacy_transactions (migration_id,sheet,source_row,tx_date,seq,descricao_excel,categoria_excel,"
                "tipo_excel,valor_cents,saldo_excel_cents,tx_type,category_id,custom_description,status,note,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (mid, r.sheet, r.source_row, r.tx_date.isoformat(), r.seq, r.descricao, r.categoria_original, r.tipo_excel,
                 r.valor_cents, r.saldo_excel_cents, r.tx_type, db.get_category_id(conn, r.categoria),
                 r.descricao, r.status, r.note, db.now()))
        if pv.spending_limit_cents is not None and db.get_setting(conn, "spending_limit_cents") is None:
            db.set_setting(conn, "spending_limit_cents", str(pv.spending_limit_cents), _commit=False)
    return dict(migration_id=mid, rows=len(pv.rows), review=pv.n_review, categories_created=created,
                categories_widened=widened, saved_path=str(saved))
