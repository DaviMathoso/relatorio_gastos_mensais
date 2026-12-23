"""Tratamento de extratos: ordenação, verificação de consistência, identificação e importação.

Seção 1 — funções PURAS (sem banco): ordenação, conferências, chaves de identificação, plano de importação.
Seção 2 — ORQUESTRAÇÃO: prévia/confirmação de importação e reaplicação de regras (usa database.py).

Nada é corrigido em silêncio: tudo o que foge do esperado vira um `Issue` exibido ao usuário.
"""
from __future__ import annotations

import hashlib
import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import config
from src import categorizer, database as db
from src.importer import ParsedStatement, RawTransaction, parse_statement
from src.validators import Issue, format_brl, format_date_br, normalize_text

# ═══════════════════════════ 1. FUNÇÕES PURAS ═══════════════════════════


# ── 1.1 Ordenação cronológica ──────────────────────────────────────────
def _start_nodes(rows: list[RawTransaction], prev_closing: int | None) -> list[int] | None:
    """Saldos de partida possíveis para o dia (None se os saldos não formam uma trilha euleriana).

    Cada movimentação é uma aresta (saldo antes → saldo depois), saldo antes = saldo − valor.
    """
    out_deg: dict[int, int] = defaultdict(int)
    in_deg: dict[int, int] = defaultdict(int)
    for r in rows:
        out_deg[r.saldo_cents - r.valor_cents] += 1
        in_deg[r.saldo_cents] += 1
    nodes = set(out_deg) | set(in_deg)
    starts = [x for x in nodes if out_deg[x] - in_deg[x] == 1]
    ends = [x for x in nodes if in_deg[x] - out_deg[x] == 1]
    if any(abs(out_deg[x] - in_deg[x]) > 1 for x in nodes) or len(starts) != len(ends) or len(starts) > 1:
        return None
    if starts:
        return starts
    if prev_closing is not None and prev_closing in nodes:
        return [prev_closing]            # circuito: o dia começa no saldo de fechamento do dia anterior
    first = rows[0].saldo_cents - rows[0].valor_cents
    return [first] + sorted(n for n in nodes if n != first)


def _euler_order(rows: list[RawTransaction], start: int) -> list[int] | None:
    """Ordem interna do dia pela cadeia de saldos (algoritmo de Hierholzer). None se não houver cadeia."""
    adj: dict[int, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        adj[r.saldo_cents - r.valor_cents].append(i)
    ptr: dict[int, int] = defaultdict(int)
    stack: list[tuple[int, int | None]] = [(start, None)]
    path: list[int] = []
    while stack:
        u, e = stack[-1]
        if ptr[u] < len(adj[u]):
            idx = adj[u][ptr[u]]
            ptr[u] += 1
            stack.append((rows[idx].saldo_cents, idx))
        else:
            stack.pop()
            if e is not None:
                path.append(e)
    path.reverse()
    return path if len(path) == len(rows) else None


def _count_orders(rows: list[RawTransaction], starts: list[int], limit: int = 2) -> int:
    """Conta (até `limit`) ordens válidas distintas; usado só para sinalizar ambiguidade."""
    n = len(rows)
    used = [False] * n
    seen: set[tuple[int, ...]] = set()

    def rec(node: int, depth: int, acc: tuple[int, ...]) -> None:
        if len(seen) >= limit:
            return
        if depth == n:
            seen.add(acc)
            return
        for i, r in enumerate(rows):
            if not used[i] and r.saldo_cents - r.valor_cents == node:
                used[i] = True
                rec(r.saldo_cents, depth + 1, acc + (i,))
                used[i] = False

    for st in starts:
        rec(st, 0, ())
    return len(seen)


def order_transactions(txs: list[RawTransaction]) -> tuple[list[RawTransaction], list[Issue]]:
    """Ordena por data efetiva; dentro do dia, pela cadeia de saldos (preserva todos os campos)."""
    issues: list[Issue] = []
    if any(txs[i].date > txs[i + 1].date for i in range(len(txs) - 1)):
        issues.append(Issue("info", "FILE_NOT_CHRONOLOGICAL",
                            "O arquivo não estava em ordem cronológica (aparenta ordenação pelo texto da data, "
                            "dia→mês). Os registros foram reordenados pelas datas reais; nenhum campo foi alterado."))
    by_day: dict[date, list[RawTransaction]] = defaultdict(list)
    for t in txs:
        by_day[t.date].append(t)

    ordered: list[RawTransaction] = []
    reordered, ambiguous, unverified = [], [], []
    prev_closing: int | None = None
    for day in sorted(by_day):
        rows = by_day[day]
        if len(rows) > 1 and all(r.saldo_cents is not None for r in rows):
            starts = _start_nodes(rows, prev_closing)
            idx = _euler_order(rows, starts[0]) if starts else None
            if idx is None:
                unverified.append(day)
                day_rows = rows
            else:
                day_rows = [rows[i] for i in idx]
                if idx != list(range(len(rows))):
                    reordered.append(day)
                if len(rows) <= config.ORDER_UNIQUENESS_MAX_ROWS and _count_orders(rows, starts) > 1:
                    ambiguous.append(day)
        else:
            day_rows = rows
            if len(rows) > 1:
                unverified.append(day)
        ordered.extend(day_rows)
        if day_rows[-1].saldo_cents is not None:
            prev_closing = day_rows[-1].saldo_cents

    if reordered:
        issues.append(Issue("info", "INTRADAY_REORDERED",
                            f"Em {len(reordered)} dia(s) a ordem interna foi reconstruída pela cadeia de saldos "
                            "(o extrato não traz horário)."))
    if ambiguous:
        issues.append(Issue("warning", "INTRADAY_ORDER_AMBIGUOUS",
                            "Mais de uma ordem interna é compatível com os saldos em: "
                            + ", ".join(format_date_br(d) for d in ambiguous) + ". Foi usada uma delas."))
    if unverified:
        issues.append(Issue("warning", "INTRADAY_ORDER_UNVERIFIED",
                            "Não foi possível verificar a ordem interna (saldos ausentes ou sem cadeia) em: "
                            + ", ".join(format_date_br(d) for d in unverified) + ". Mantida a ordem do arquivo."))
    return ordered, issues


# ── 1.2 Conferências de consistência ───────────────────────────────────
def check_consistency(ordered: list[RawTransaction], parsed: ParsedStatement) -> tuple[list[Issue], dict]:
    meta, issues = parsed.metadata, []
    summary: dict = dict(n=len(ordered), first_date=None, last_date=None, opening_cents=None,
                         closing_cents=None, sum_cents=sum(t.valor_cents for t in ordered),
                         header_balance_meaning=None, chain_breaks=0)
    if not ordered:
        return issues, summary
    first, last = ordered[0].date, ordered[-1].date
    summary.update(first_date=first, last_date=last)

    # período declarado × datas reais
    if meta.period_start and meta.period_end:
        if first < meta.period_start or last > meta.period_end:
            issues.append(Issue("warning", "DATES_OUTSIDE_PERIOD",
                                f"Há lançamentos fora do período declarado ({format_date_br(meta.period_start)} a "
                                f"{format_date_br(meta.period_end)}): reais {format_date_br(first)} a {format_date_br(last)}."))
        elif (first, last) != (meta.period_start, meta.period_end):
            issues.append(Issue("info", "PERIOD_DIFFERS_FROM_DATES",
                                f"Período declarado {format_date_br(meta.period_start)} a {format_date_br(meta.period_end)}; "
                                f"lançamentos reais de {format_date_br(first)} a {format_date_br(last)}."))
    months = sorted({(t.date.year, t.date.month) for t in ordered})
    if len(months) > 1:
        issues.append(Issue("info", "MULTIPLE_MONTHS",
                            f"O arquivo abrange {len(months)} meses (" + ", ".join(f"{m:02d}/{y}" for y, m in months)
                            + "), embora o nome possa sugerir um só."))

    # saldos
    if all(t.saldo_cents is not None for t in ordered):
        summary["opening_cents"] = ordered[0].saldo_cents - ordered[0].valor_cents
        summary["closing_cents"] = ordered[-1].saldo_cents
        breaks = [(a, b) for a, b in zip(ordered, ordered[1:]) if a.saldo_cents != b.saldo_cents - b.valor_cents]
        summary["chain_breaks"] = len(breaks)
        if breaks:
            ex = "; ".join(f"entre linhas {a.source_row} e {b.source_row} (diferença {format_brl(b.saldo_cents - b.valor_cents - a.saldo_cents)})"
                           for a, b in breaks[:3])
            issues.append(Issue("warning", "BALANCE_CHAIN_BREAK",
                                f"{len(breaks)} descontinuidade(s) na cadeia de saldos — podem faltar movimentações: {ex}."))
        hb = meta.header_balance_cents
        if hb is not None:
            if hb == summary["closing_cents"]:
                summary["header_balance_meaning"] = "final"
                issues.append(Issue("info", "HEADER_BALANCE_IS_CLOSING",
                                    f"O “Saldo” do cabeçalho ({format_brl(hb)}) coincide com o saldo após o último lançamento: "
                                    f"é o saldo FINAL, não o inicial. Saldo inicial derivado dos lançamentos: "
                                    f"{format_brl(summary['opening_cents'])}."))
            elif hb == summary["opening_cents"]:
                summary["header_balance_meaning"] = "inicial"
                issues.append(Issue("info", "HEADER_BALANCE_IS_OPENING",
                                    f"O “Saldo” do cabeçalho ({format_brl(hb)}) coincide com o saldo anterior ao primeiro lançamento (saldo INICIAL)."))
            else:
                summary["header_balance_meaning"] = "indeterminado"
                issues.append(Issue("warning", "HEADER_BALANCE_UNMATCHED",
                                    f"O “Saldo” do cabeçalho ({format_brl(hb)}) não coincide com o saldo inicial "
                                    f"({format_brl(summary['opening_cents'])}) nem com o final ({format_brl(summary['closing_cents'])}). Semântica indeterminada."))
    else:
        issues.append(Issue("warning", "BALANCES_INCOMPLETE", "Há lançamentos sem saldo; conferência de saldos não realizada."))
    return issues, summary


# ── 1.3 Identificação de transações ────────────────────────────────────
def _h(*parts) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode("utf-8")).hexdigest()[:32]


def base_key(account: str | None, d: date, historico: str, descricao: str, valor_cents: int) -> str:
    """Identidade 'fraca': sem saldo (para detectar semelhantes quando o saldo difere)."""
    return _h(normalize_text(account), d.isoformat(), normalize_text(historico), normalize_text(descricao), valor_cents)


def dedup_key(bkey: str, saldo_cents: int | None, occurrence: int) -> str:
    """Identidade 'forte': base + saldo informado pelo banco + nº da ocorrência idêntica no arquivo."""
    return f"{_h(bkey, saldo_cents)}#{occurrence}"


@dataclass(frozen=True)
class OrderedTx:
    raw: RawTransaction
    seq: int
    account: str
    base_key: str
    dedup_key: str
    initial_type: str | None

    def as_row(self) -> dict:
        r = self.raw
        return dict(source_row=r.source_row, account=self.account, tx_date=r.date.isoformat(), seq=self.seq,
                    historico=r.historico, descricao_original=r.descricao, valor_cents=r.valor_cents,
                    saldo_cents=r.saldo_cents, base_key=self.base_key, dedup_key=self.dedup_key)


def build_ordered(ordered: list[RawTransaction], account: str | None) -> list[OrderedTx]:
    acc = account or ""
    seen: dict[str, int] = defaultdict(int)
    out = []
    for seq, r in enumerate(ordered):
        bk = base_key(acc, r.date, r.historico, r.descricao, r.valor_cents)
        full = _h(bk, r.saldo_cents)
        seen[full] += 1
        out.append(OrderedTx(r, seq, acc, bk, f"{full}#{seen[full]}", categorizer.default_type(r.valor_cents)))
    return out


@dataclass
class ImportPlan:
    new: list[OrderedTx] = field(default_factory=list)
    existing: list[tuple[OrderedTx, int | None]] = field(default_factory=list)
    ambiguous: list[tuple[OrderedTx, list[int], bool]] = field(default_factory=list)  # (tx, ids parecidos, já pendente?)


def plan_import(txs: list[OrderedTx], keys: dict) -> ImportPlan:
    """Decide, para cada linha, se é nova, já existente ou ambígua (requer revisão).

    1) dedup_key igual (ou já marcada como duplicata pelo usuário) → existente.
    2) Mesma base (data+histórico+descrição+valor) mas saldo diferente/ausente, e existe linha do banco
       ainda não pareada → AMBÍGUA (pode ser a mesma com saldo recalculado, ou outra legítima idêntica).
    3) Caso contrário → nova.
    """
    plan = ImportPlan()
    claimed: set[int] = set()
    rest: list[OrderedTx] = []
    for t in txs:
        tid = keys["dedup"].get(t.dedup_key)
        if tid is not None:
            claimed.add(tid)
            plan.existing.append((t, tid))
        elif t.dedup_key in keys["dup_keys"]:
            plan.existing.append((t, None))
        else:
            rest.append(t)
    for t in rest:
        free = [i for i in keys["by_base"].get(t.base_key, []) if i not in claimed]
        if t.dedup_key in keys["pending"]:
            plan.ambiguous.append((t, free, True))
        elif free:
            plan.ambiguous.append((t, free, False))
        else:
            plan.new.append(t)
    return plan


# ═══════════════════════════ 2. ORQUESTRAÇÃO (usa o banco) ═══════════════════════════


@dataclass
class ImportPreview:
    filename: str
    data: bytes
    sha256: str
    parsed: ParsedStatement
    ordered: list[OrderedTx]
    issues: list[Issue]
    summary: dict
    plan: ImportPlan
    already_imported_file: bool = False

    @property
    def blocking(self) -> bool:
        return any(i.level == "error" for i in self.issues) or not self.ordered


@dataclass
class ImportResult:
    import_id: int
    rows_total: int
    rows_new: int
    rows_existing: int
    rows_ambiguous: int
    rows_invalid: int
    rows_to_review: int
    saved_path: str


def preview_import(conn, data: bytes, filename: str) -> ImportPreview:
    """Lê, ordena, confere e planeja a importação SEM gravar nada."""
    parsed = parse_statement(data)
    issues = list(parsed.issues)
    ordered_raw, i1 = order_transactions(parsed.transactions)
    i2, summary = check_consistency(ordered_raw, parsed)
    ordered = build_ordered(ordered_raw, parsed.metadata.account)
    plan = plan_import(ordered, db.load_existing_keys(conn))
    sha = hashlib.sha256(data).hexdigest()
    seen = conn.execute("SELECT 1 FROM imports WHERE file_sha256=?", (sha,)).fetchone() is not None
    if seen:
        issues.append(Issue("info", "FILE_ALREADY_IMPORTED", "Este arquivo (conteúdo idêntico) já foi importado antes."))
    return ImportPreview(Path(filename).name, data, sha, parsed, ordered, issues + i1 + i2, summary, plan, seen)


def _save_original(data: bytes, filename: str, sha: str, directory: Path) -> Path:
    """Guarda a cópia original e intacta do arquivo; nunca sobrescreve outro conteúdo."""
    directory.mkdir(parents=True, exist_ok=True)
    name = Path(filename).name or "extrato.csv"
    dest = directory / name
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() != sha:
        dest = directory / f"{dest.stem}_{sha[:8]}{dest.suffix}"
    if not dest.exists():
        dest.write_bytes(data)
    return dest


def commit_import(conn, preview: ImportPreview, directory: Path | None = None) -> ImportResult:
    """Grava a importação de forma atômica. Linhas existentes não são tocadas (classificações preservadas)."""
    if preview.blocking:
        raise ValueError("Importação bloqueada por erro de leitura.")
    saved = _save_original(preview.data, preview.filename, preview.sha256, directory or config.IMPORTS_DIR)
    meta, s, plan = preview.parsed.metadata, preview.summary, preview.plan
    rules = db.load_rules(conn)
    cat_types = db.category_type_map(conn)
    to_review = 0
    with conn:
        import_id = db.insert_import(
            conn, filename=preview.filename, file_sha256=preview.sha256, saved_path=str(saved),
            profile=preview.parsed.profile, encoding=meta.encoding, account=meta.account,
            period_start=meta.period_start and meta.period_start.isoformat(),
            period_end=meta.period_end and meta.period_end.isoformat(),
            first_date=s["first_date"] and s["first_date"].isoformat(),
            last_date=s["last_date"] and s["last_date"].isoformat(),
            header_balance_cents=meta.header_balance_cents, opening_balance_cents=s["opening_cents"],
            closing_balance_cents=s["closing_cents"], rows_total=len(preview.ordered),
            rows_new=len(plan.new), rows_existing=len(plan.existing),
            rows_ambiguous=len(plan.ambiguous), rows_invalid=len(preview.parsed.invalid_rows),
            issues_json=preview.issues)
        for t in plan.new:
            to_review += _insert_with_suggestion(conn, import_id, t.as_row(), rules, cat_types)
        for t, ids, already_pending in plan.ambiguous:
            if not already_pending:
                db.insert_candidate(conn, import_id, t.as_row(), ids)
    return ImportResult(import_id, len(preview.ordered), len(plan.new), len(plan.existing),
                        len(plan.ambiguous), len(preview.parsed.invalid_rows), to_review, str(saved))


def _insert_with_suggestion(conn, import_id: int, row: dict, rules, cat_types) -> int:
    tx_id = db.insert_bank_transaction(conn, import_id, row)
    sg = categorizer.suggest(row["historico"], row["descricao_original"], row["valor_cents"], rules, cat_types)
    db.insert_classification(conn, tx_id, sg.tx_type, sg.category_id, sg.status, sg.rule_id, sg.note)
    return 1 if sg.status == config.REVIEW else 0


def resolve_candidate(conn, candidate_id: int, resolution: str) -> int | None:
    """'new' → grava como movimentação nova; 'duplicate' → descarta (registrando a decisão)."""
    if resolution not in ("new", "duplicate"):
        raise ValueError("resolution deve ser 'new' ou 'duplicate'")
    cand = db.candidate_as_row(conn, candidate_id)
    if cand["resolution"] is not None:
        return None
    with conn:
        new_id = None
        if resolution == "new":
            new_id = _insert_with_suggestion_id(conn, cand)
        db.mark_candidate(conn, candidate_id, resolution)
    return new_id


def _insert_with_suggestion_id(conn, cand: dict) -> int:
    row = {k: cand[k] for k in ("source_row", "account", "tx_date", "seq", "historico", "descricao_original",
                                "valor_cents", "saldo_cents", "base_key", "dedup_key")}
    tx_id = db.insert_bank_transaction(conn, cand["import_id"], row)
    sg = categorizer.suggest(row["historico"], row["descricao_original"], row["valor_cents"],
                             db.load_rules(conn), db.category_type_map(conn))
    db.insert_classification(conn, tx_id, sg.tx_type, sg.category_id, sg.status, sg.rule_id, sg.note)
    return tx_id


def reapply_rules(conn) -> int:
    """Reaplica as regras às movimentações NÃO confirmadas. Confirmadas e descrições nunca são alteradas."""
    rules, cat_types = db.load_rules(conn), db.category_type_map(conn)
    rows = conn.execute("SELECT t.id, t.historico, t.descricao_original, t.valor_cents FROM bank_transactions t "
                        "JOIN classifications c ON c.transaction_id=t.id WHERE c.status != 'confirmed'").fetchall()
    changed = 0
    for r in rows:
        sg = categorizer.suggest(r["historico"], r["descricao_original"], r["valor_cents"], rules, cat_types)
        changed += db.apply_suggestion(conn, r["id"], sg)
    return changed
