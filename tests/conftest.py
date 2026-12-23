"""Fixtures compartilhadas. Todos os dados de teste são SINTÉTICOS (independentes dos arquivos reais)."""
import io
import os

os.environ["CF_IGNORE_LOCAL"] = "1"   # testes não leem config_local.py (dados pessoais)

import openpyxl
import pytest

import config
from src import database as db

# (data, histórico, descrição, valor, saldo) em ordem CRONOLÓGICA REAL. Saldo inicial: 100,00
CHRONO = [
    ("02/01/2026", "Pix recebido", "Empresa Exemplo Ltda", "3.000,00", "3.100,00"),
    ("02/01/2026", "Compra no débito", "Supermercado Bom Preco Centro", "-300,00", "2.800,00"),
    ("15/01/2026", "Pix enviado ", "Maria Titular Silva", "-500,00", "2.300,00"),
    ("20/01/2026", "Pix recebido", "Maria Titular Silva", "200,00", "2.500,00"),
    ("03/02/2026", "Compra no débito", "Auto Posto Central", "-150,00", "2.350,00"),
    ("10/02/2026", "Compra no débito", "Padaria Pao Quente", "-25,50", "2.324,50"),
    ("10/02/2026", "Compra no débito", "Padaria Pao Quente", "-25,50", "2.299,00"),
]


def make_csv(rows=None, *, account="12345", period="01/01/2026 a 28/02/2026", header_balance="2.299,00",
             encoding="latin-1", order="bank", extra_lines=()) -> bytes:
    """Gera um extrato no layout do banco: metadados, cabeçalho na linha 7, ';' e valores pt-BR.

    order='bank' imita o banco: ordenado pelo TEXTO da data (dia→mês) e, no mesmo dia, do mais novo ao mais antigo.
    """
    rows = list(CHRONO if rows is None else rows)
    if order == "bank":
        key = {r: i for i, r in enumerate(rows)}
        rows = sorted(rows, key=lambda r: (r[0], -key[r]))
    lines = ["Column1;Column2;Column3;Column4;Column5", " Extrato Conta Corrente ;;;;", f"Conta ;{account};;;",
             f"Período ;{period};;;", f"Saldo ;{header_balance};;;", ";;;;",
             "Data Lançamento;Histórico;Descrição;Valor;Saldo"]
    lines += [";".join(r) for r in rows] + list(extra_lines)
    return ("\r\n".join(lines) + "\r\n").encode(encoding)


def make_xlsx(rows, *, initial=100.0, limit=150) -> bytes:
    """Planilha no modelo antigo. rows: (data, descrição, categoria, tipo, valor)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Planilha1"
    ws.append(["data", "descrição", "categoria", "tipo", "valor", "valor corrigido", "saldo", None, None, None, None, None, None, "limite de gasto"])
    ws.append([None, None, None, None, None, None, initial] + [None] * 6 + [limit])
    saldo = initial
    for d, desc, cat, tipo, valor in rows:
        corr = None if valor is None else (-valor if tipo == "despesa" else valor)
        saldo = round(saldo + (corr or 0), 2)
        ws.append([d, desc, cat, tipo, valor, corr, saldo])
    ws.append([None] * 6 + [saldo])        # linha em branco com fórmula/saldo repetido
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


@pytest.fixture
def csv_bytes():
    return make_csv()


@pytest.fixture
def dirs(tmp_path):
    return tmp_path / "imports"
