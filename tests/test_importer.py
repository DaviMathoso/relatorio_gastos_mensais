import datetime as dt

import pytest

from src.importer import StatementFormatError, decode_bytes, parse_statement
from src.validators import format_brl, parse_date_br, parse_money_br
from tests.conftest import CHRONO, make_csv


# 1. Importação do CSV
def test_parse_reads_all_rows_and_preserves_original_text():
    p = parse_statement(make_csv())
    assert len(p.transactions) == len(CHRONO) and not p.invalid_rows
    hist = {t.historico for t in p.transactions}
    assert "Pix enviado " in hist            # espaço final preservado (texto original do banco)


# 2. Identificação do cabeçalho (sétima linha) + metadados ignorados
def test_header_is_found_by_name_on_line_7():
    p = parse_statement(make_csv())
    assert p.metadata.header_line == 7
    assert p.metadata.account == "12345"
    assert (p.metadata.period_start, p.metadata.period_end) == (dt.date(2026, 1, 1), dt.date(2026, 2, 28))
    assert p.metadata.header_balance_cents == 229900


def test_columns_found_by_name_not_position():
    text = "lixo\nSaldo;Valor;Descrição;Histórico;Data\n2.299,00;-10,00;Loja;Compra;05/01/2026\n"
    p = parse_statement(text.encode("latin-1"))
    t = p.transactions[0]
    assert (t.valor_cents, t.saldo_cents, t.descricao, t.historico, t.date) == (-1000, 229900, "Loja", "Compra", dt.date(2026, 1, 5))


def test_missing_header_raises():
    with pytest.raises(StatementFormatError):
        parse_statement(b"nada;de;tabela\n1;2;3\n")


# 3. Codificação
def test_latin1_and_utf8_are_both_decoded():
    rows = [("05/01/2026", "Crédito Evento B3", "Rendimento Ação", "1,00", "101,00")]
    for enc in ("latin-1", "utf-8"):
        p = parse_statement(make_csv(rows, encoding=enc, header_balance="101,00"))
        assert p.transactions[0].historico == "Crédito Evento B3"
        assert p.transactions[0].descricao == "Rendimento Ação"
    assert decode_bytes("Ação".encode("latin-1"))[1] == "latin-1"
    assert decode_bytes("Ação".encode("utf-8"))[1] == "utf-8-sig"


# 4. Valores monetários
@pytest.mark.parametrize("text,cents", [("1.234,56", 123456), ("-36,70", -3670), ("70,00", 7000), ("2.000,00", 200000),
                                         ("0,01", 1), ("R$ 1.000,00", 100000), ("-1.234.567,89", -123456789), ("5", 500), ("3,5", 350)])
def test_parse_money(text, cents):
    assert parse_money_br(text) == cents


@pytest.mark.parametrize("bad", ["", "abc", "1,234,56", "1.5", "12,345", None, "1.37,43"])
def test_parse_money_rejects_invalid(bad):
    with pytest.raises(ValueError):
        parse_money_br(bad)


def test_money_is_integer_cents_no_float_error():
    assert sum(parse_money_br(x) for x in ["0,10", "0,20"]) == 30     # 0.1+0.2 != 0.3 em float
    assert format_brl(123456) == "R$ 1.234,56" and format_brl(-5) == "-R$ 0,05" and format_brl(None) == "—"


# 5. Datas
def test_parse_date_is_strict_dd_mm_yyyy():
    assert parse_date_br("03/11/2026") == dt.date(2026, 11, 3)
    for bad in ("2026-11-03", "31/02/2026", "3/11/26", "", None):
        with pytest.raises(ValueError):
            parse_date_br(bad)


# 11 (parte). Registros inválidos são reportados, não corrigidos
def test_invalid_rows_are_reported_not_fixed():
    extra = ["31/02/2026;Compra;Data impossivel;-1,00;10,00", "05/01/2026;Compra;Valor ruim;abc;10,00",
             "05/01/2026;Compra", ";;;;", "06/01/2026;;;-1,00;5,00"]
    p = parse_statement(make_csv(extra_lines=extra))
    assert len(p.transactions) == len(CHRONO)
    assert [r.source_row for r in p.invalid_rows] == [15, 16, 17, 19]      # linha em branco ignorada
    assert any(i.code == "INVALID_ROWS" for i in p.issues)
