"""Classificação por regras locais, simples e transparentes (sem IA externa).

Princípios:
  * O tipo inicial vem do SINAL do valor (positivo = receita, negativo = despesa).
  * "Pix" no histórico NÃO implica transferência; só uma regra com contexto (ex.: nome do
    titular) sugere Transferência — e sempre marcada para revisão.
  * Regras são avaliadas por prioridade crescente; a primeira que casar vence.
  * Na dúvida (sem categoria, sem regra, regra marcada para revisão), status = 'review'.
Textos são comparados normalizados (minúsculas, sem acento, espaços colapsados).
Padrões 'regex' devem ser escritos já normalizados (minúsculas, sem acento).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import config
from src.validators import normalize_text


@dataclass(frozen=True)
class Rule:
    id: int | None
    name: str
    hist_pattern: str | None
    desc_pattern: str | None
    match_mode: str          # contains | word | regex
    direction: str           # any | in | out
    tx_type: str | None
    category_id: int | None
    needs_review: bool
    note: str | None
    priority: int
    active: bool = True


@dataclass(frozen=True)
class Suggestion:
    tx_type: str | None
    category_id: int | None
    status: str              # 'auto' | 'review'
    rule_id: int | None
    note: str | None


def default_type(valor_cents: int) -> str | None:
    """Tipo inicial pelo sinal. Zero é ambíguo (None → revisão)."""
    if valor_cents > 0:
        return config.RECEITA
    if valor_cents < 0:
        return config.DESPESA
    return None


def _match_text(mode: str, pattern: str, text: str) -> bool:
    if mode == "regex":
        try:
            return re.search(pattern, text) is not None
        except re.error:
            return False
    p = normalize_text(pattern)
    if not p:
        return False
    if mode == "word":
        return re.search(rf"(?<!\w){re.escape(p)}(?!\w)", text) is not None
    return p in text  # contains


def rule_matches(rule: Rule, historico: str, descricao: str, valor_cents: int) -> bool:
    if not rule.active or not (rule.hist_pattern or rule.desc_pattern):
        return False
    if rule.direction == "in" and valor_cents <= 0:
        return False
    if rule.direction == "out" and valor_cents >= 0:
        return False
    if rule.hist_pattern and not _match_text(rule.match_mode, rule.hist_pattern, normalize_text(historico)):
        return False
    if rule.desc_pattern and not _match_text(rule.match_mode, rule.desc_pattern, normalize_text(descricao)):
        return False
    return True


def suggest(historico: str, descricao: str, valor_cents: int, rules: list[Rule],
            category_types: dict[int, set[str]]) -> Suggestion:
    base_type = default_type(valor_cents)
    for rule in sorted((r for r in rules if r.active), key=lambda r: (r.priority, r.id or 0)):
        if not rule_matches(rule, historico, descricao, valor_cents):
            continue
        tx_type = rule.tx_type or base_type
        note = rule.note
        review = rule.needs_review or tx_type is None
        if rule.category_id is None:
            review = True
            note = note or "Sem categoria definida."
        elif tx_type and tx_type not in category_types.get(rule.category_id, set()):
            review = True
            note = (note + " " if note else "") + "(Categoria não associada a este tipo.)"
        return Suggestion(tx_type, rule.category_id, config.REVIEW if review else config.AUTO, rule.id, note)
    return Suggestion(base_type, None, config.REVIEW, None, "Sem regra correspondente: defina a categoria.")
