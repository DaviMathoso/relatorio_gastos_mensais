"""Funções puras de validação, conversão e normalização.

Dinheiro é SEMPRE representado em centavos (int). Nunca usamos float para somar valores.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

# Formato monetário brasileiro: 1.234,56 | -36,70 | 70,00 | 2.000,00 | R$ 1.000,00
_MONEY_RE = re.compile(r"^[+-]?(\d{1,3}(\.\d{3})+|\d+)(,\d{1,2})?$")
_SPACES_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class Issue:
    """Aviso/erro encontrado durante a leitura ou o processamento de um arquivo."""
    level: str            # 'info' | 'warning' | 'error'
    code: str             # identificador estável (útil em testes)
    message: str
    row: int | None = None  # linha do arquivo, quando aplicável


def collapse_spaces(text: str) -> str:
    return _SPACES_RE.sub(" ", text or "").strip()


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def normalize_text(text: str | None) -> str:
    """minúsculas, sem acentos, espaços colapsados. Usada em chaves e comparações."""
    return collapse_spaces(strip_accents(text or "")).casefold()


def parse_money_br(text: str | None) -> int:
    """'1.234,56' -> 123456 (centavos). Levanta ValueError se o formato não for válido."""
    if text is None:
        raise ValueError("valor ausente")
    s = text.strip().replace("R$", "").replace("\u2212", "-").replace(" ", "").replace("\xa0", "")
    if not s:
        raise ValueError("valor vazio")
    if not _MONEY_RE.match(s):
        raise ValueError(f"valor monetário inválido: {text!r}")
    sign = -1 if s.startswith("-") else 1
    s = s.lstrip("+-").replace(".", "")
    reais, _, cents = s.partition(",")
    cents = (cents + "00")[:2]
    return sign * (int(reais) * 100 + int(cents))


def parse_date_br(text: str | None) -> date:
    """'03/11/2026' -> date(2026, 11, 3). Estrito: apenas dd/mm/aaaa."""
    if text is None or not text.strip():
        raise ValueError("data ausente")
    try:
        return datetime.strptime(text.strip(), "%d/%m/%Y").date()
    except ValueError as exc:
        raise ValueError(f"data inválida: {text!r}") from exc


def cents_to_decimal(cents: int) -> Decimal:
    return Decimal(cents) / Decimal(100)


def format_brl(cents: int | None, signed: bool = False) -> str:
    """12345 -> 'R$ 123,45' (independe do locale do sistema)."""
    if cents is None:
        return "—"
    sign = "-" if cents < 0 else ("+" if signed and cents > 0 else "")
    value = abs(int(cents))
    reais = f"{value // 100:,}".replace(",", ".")
    return f"{sign}R$ {reais},{value % 100:02d}"


def format_date_br(d: date | str | None) -> str:
    if d is None:
        return "—"
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return d.strftime("%d/%m/%Y")
