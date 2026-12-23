"""Leitura de extratos bancários (somente leitura/parsing; sem regras financeiras).

Cada formato de banco é um *parser* registrado em PARSERS. Para suportar outro banco,
crie uma classe com `profile`, `matches(text)` e `parse(text, encoding)` e registre-a.
Nada aqui calcula saldos, classifica ou acessa o banco de dados.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from datetime import date

import config
from src.validators import Issue, normalize_text, parse_date_br, parse_money_br


class StatementFormatError(Exception):
    """O arquivo não tem a estrutura esperada (ex.: cabeçalho da tabela não encontrado)."""


@dataclass(frozen=True)
class RawTransaction:
    source_row: int              # nº da linha no arquivo (1-based) — rastreabilidade
    date: date
    historico: str               # exatamente como veio no arquivo
    descricao: str               # exatamente como veio no arquivo
    valor_cents: int
    saldo_cents: int | None


@dataclass(frozen=True)
class InvalidRow:
    source_row: int
    raw: str
    reasons: tuple[str, ...]


@dataclass
class StatementMetadata:
    account: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    header_balance_cents: int | None = None   # “Saldo” do cabeçalho; semântica verificada em processor.py
    encoding: str = ""
    header_line: int = 0                       # linha (1-based) do cabeçalho da tabela
    raw: dict[str, str] = field(default_factory=dict)


@dataclass
class ParsedStatement:
    profile: str
    metadata: StatementMetadata
    transactions: list[RawTransaction]
    invalid_rows: list[InvalidRow]
    issues: list[Issue]


def decode_bytes(data: bytes) -> tuple[str, str]:
    """Decodifica tentando as codificações de config.CSV_ENCODINGS em ordem."""
    for enc in config.CSV_ENCODINGS:
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise StatementFormatError("Não foi possível decodificar o arquivo.")


def _split(line: str, delimiter: str) -> list[str]:
    return next(csv.reader([line], delimiter=delimiter), [])


class SemicolonStatementParser:
    """Extrato de conta corrente em CSV com ';', metadados antes da tabela e valores em pt-BR."""

    profile = "extrato_cc_csv_ptbr_v1"

    def __init__(self, delimiter: str = config.CSV_DELIMITER,
                 aliases: dict[str, tuple[str, ...]] | None = None):
        self.delimiter = delimiter
        self.aliases = aliases or config.CSV_COLUMN_ALIASES

    # ── localização do cabeçalho (por nome, nunca por posição fixa) ──
    def _map_columns(self, cells: list[str]) -> dict[str, int]:
        norm = [normalize_text(c) for c in cells]
        mapping: dict[str, int] = {}
        for field_name, names in self.aliases.items():
            for idx, cell in enumerate(norm):
                if cell in names and idx not in mapping.values():
                    mapping[field_name] = idx
                    break
        return mapping

    def _find_header(self, lines: list[str]) -> tuple[int, dict[str, int]] | None:
        for i, line in enumerate(lines[: config.CSV_HEADER_SEARCH_LINES]):
            mapping = self._map_columns(_split(line, self.delimiter))
            if all(k in mapping for k in ("date", "historico", "descricao", "valor")):
                return i, mapping
        return None

    def matches(self, text: str) -> bool:
        return self._find_header(text.splitlines()) is not None

    # ── parsing ──
    def parse(self, text: str, encoding: str = "") -> ParsedStatement:
        lines = text.splitlines()
        found = self._find_header(lines)
        if found is None:
            raise StatementFormatError(
                "Cabeçalho da tabela de movimentações não encontrado "
                "(esperado: Data, Histórico, Descrição, Valor [, Saldo])."
            )
        header_idx, cols = found
        issues: list[Issue] = []
        meta = StatementMetadata(encoding=encoding, header_line=header_idx + 1)
        self._parse_metadata(lines[:header_idx], meta, issues)
        if "saldo" not in cols:
            issues.append(Issue("warning", "SALDO_COLUMN_MISSING",
                                "O arquivo não tem coluna Saldo; conferências de saldo ficam indisponíveis."))

        txs: list[RawTransaction] = []
        invalid: list[InvalidRow] = []
        needed = max(cols.values())
        for offset, line in enumerate(lines[header_idx + 1:], start=header_idx + 2):
            if not line.strip(" ;,\t"):
                continue  # linha em branco
            cells = _split(line, self.delimiter)
            reasons: list[str] = []
            if len(cells) <= needed:
                invalid.append(InvalidRow(offset, line, (f"colunas insuficientes ({len(cells)})",)))
                continue
            try:
                d = parse_date_br(cells[cols["date"]])
            except ValueError as e:
                d = None; reasons.append(str(e))
            try:
                valor = parse_money_br(cells[cols["valor"]])
            except ValueError as e:
                valor = None; reasons.append(f"valor: {e}")
            saldo = None
            if "saldo" in cols:
                raw_saldo = cells[cols["saldo"]]
                if raw_saldo.strip():
                    try:
                        saldo = parse_money_br(raw_saldo)
                    except ValueError as e:
                        reasons.append(f"saldo: {e}")
            historico, descricao = cells[cols["historico"]], cells[cols["descricao"]]
            if not historico.strip() and not descricao.strip():
                reasons.append("histórico e descrição vazios")
            if reasons:
                invalid.append(InvalidRow(offset, line, tuple(reasons)))
                continue
            txs.append(RawTransaction(offset, d, historico, descricao, valor, saldo))

        if invalid:
            issues.append(Issue("warning", "INVALID_ROWS",
                                f"{len(invalid)} linha(s) inválida(s) ou incompleta(s) foram ignoradas (nada foi corrigido)."))
        if not txs:
            issues.append(Issue("error", "NO_TRANSACTIONS", "Nenhuma movimentação válida encontrada."))
        return ParsedStatement(self.profile, meta, txs, invalid, issues)

    def _parse_metadata(self, lines: list[str], meta: StatementMetadata, issues: list[Issue]) -> None:
        for line in lines:
            cells = _split(line, self.delimiter)
            if len(cells) < 2 or not cells[0].strip() or not cells[1].strip():
                continue
            key, value = normalize_text(cells[0]), cells[1].strip()
            meta.raw[cells[0].strip()] = value
            if key == "conta":
                meta.account = value
            elif key == "periodo":
                m = re.search(r"(\d{2}/\d{2}/\d{4})\s*a\s*(\d{2}/\d{2}/\d{4})", value)
                if m:
                    try:
                        meta.period_start, meta.period_end = parse_date_br(m.group(1)), parse_date_br(m.group(2))
                    except ValueError:
                        issues.append(Issue("warning", "PERIOD_UNREADABLE", f"Período ilegível: {value!r}"))
                else:
                    issues.append(Issue("warning", "PERIOD_UNREADABLE", f"Período ilegível: {value!r}"))
            elif key == "saldo":
                try:
                    meta.header_balance_cents = parse_money_br(value)
                except ValueError:
                    issues.append(Issue("warning", "HEADER_BALANCE_UNREADABLE", f"Saldo do cabeçalho ilegível: {value!r}"))


PARSERS = [SemicolonStatementParser()]


def parse_statement(data: bytes) -> ParsedStatement:
    """Ponto de entrada: decodifica, escolhe o parser compatível e devolve a leitura bruta."""
    text, encoding = decode_bytes(data)
    for parser in PARSERS:
        if parser.matches(text):
            return parser.parse(text, encoding)
    raise StatementFormatError(
        "Formato não reconhecido por nenhum parser registrado (veja src/importer.py → PARSERS)."
    )
