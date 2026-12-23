"""Gera os arquivos de exemplo em `examples/` (100% fictícios).

    python scripts/gerar_exemplos.py

- extrato_exemplo.csv   → no layout de extrato bancário que o importador entende
                          (metadados, cabeçalho na linha 7, ';', Latin-1, valores pt-BR, ordenado pelo TEXTO da data).
- planilha_exemplo.xlsx → no modelo de planilha antigo (data, descrição, categoria, tipo, valor, valor corrigido, saldo).
"""
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import openpyxl

OUT = Path(__file__).resolve().parents[1] / "examples"
TITULAR = "Maria Exemplo da Silva"

# (dia/mês/ano, histórico, descrição, valor) em ordem cronológica real. Saldo inicial: 500,00
EXTRATO = [
    ("01/03/2026", "Pix recebido", "Empresa Exemplo Ltda", "3200.00"),
    ("02/03/2026", "Compra no débito", "Supermercado Exemplo Centro", "-187.45"),
    ("02/03/2026", "Compra no débito", "Padaria Modelo", "-12.80"),
    ("03/03/2026", "Compra - crédito debitado", "Posto Modelo Combustiveis", "-150.00"),
    ("04/03/2026", "Pix enviado ", TITULAR, "-1000.00"),
    ("05/03/2026", "Compra no débito", "Restaurante Sabor Exemplo", "-64.90"),
    ("06/03/2026", "Compra - crédito debitado", "Spotify", "-21.90"),
    ("08/03/2026", "Compra - crédito debitado", "Onibus Municipal Bilhete", "-4.50"),
    ("08/03/2026", "Compra - crédito debitado", "Onibus Municipal Bilhete", "-4.50"),   # idêntica, no mesmo dia
    ("10/03/2026", "Pix enviado ", "Joao Exemplo Pereira", "-80.00"),
    ("12/03/2026", "Crédito Evento B3", "* Prov * Rendimento 40 Fii Exemplo11", "9.60"),
    ("14/03/2026", "Compra no débito", "Farmacia Exemplo", "-45.30"),
    ("15/03/2026", "Pagamento efetuado", f"Pagamento Fatura - {TITULAR.upper()}", "-420.00"),
    ("18/03/2026", "Pix recebido", TITULAR, "300.00"),
    ("20/03/2026", "Compra no débito", "Supermercado Exemplo Centro", "-223.10"),
    ("25/03/2026", "Compra no débito", "Auto Posto Exemplo", "-170.00"),
    ("28/03/2026", "Compra - crédito debitado", "Cinema Exemplo", "-52.00"),
    ("01/04/2026", "Pix recebido", "Empresa Exemplo Ltda", "3200.00"),
    ("03/04/2026", "Compra no débito", "Supermercado Exemplo Centro", "-201.37"),
    ("03/04/2026", "Compra no débito", "Bar do Exemplo", "-38.00"),
    ("06/04/2026", "Compra - crédito debitado", "Spotify", "-21.90"),
    ("09/04/2026", "Pix enviado ", TITULAR, "-800.00"),
    ("10/04/2026", "Compra - crédito debitado", "Posto Modelo Combustiveis", "-140.00"),
    ("12/04/2026", "Crédito Evento B3", "* Prov * Rendimento 40 Fii Exemplo11", "9.85"),
    ("15/04/2026", "Compra no débito", "Livraria Exemplo", "-89.90"),
]


def br(v: Decimal) -> str:
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if v < 0 else "") + s


def gerar_csv() -> None:
    saldo, linhas = Decimal("500.00"), []
    for d, h, desc, v in EXTRATO:
        saldo += Decimal(v)
        linhas.append((d, h, desc, br(Decimal(v)), br(saldo)))
    # imita o banco: ordenado pelo TEXTO da data; dentro do dia, do mais novo ao mais antigo
    pos = {l: i for i, l in enumerate(linhas)}
    linhas.sort(key=lambda l: (l[0], -pos[l]))
    topo = ["Column1;Column2;Column3;Column4;Column5", " Extrato Conta Corrente ;;;;", "Conta ;xxxxxx;;;",
            "Período ;01/03/2026 a 30/04/2026;;;", f"Saldo ;{br(saldo)};;;", ";;;;",
            "Data Lançamento;Histórico;Descrição;Valor;Saldo"]
    texto = "\r\n".join(topo + [";".join(l) for l in linhas]) + "\r\n"
    (OUT / "extrato_exemplo.csv").write_bytes(texto.encode("latin-1"))


# (data, descrição, categoria, tipo, valor) — modelo antigo de planilha
PLANILHA = [
    (datetime(2025, 1, 3), "mercado", "alimentação", "despesa", 52.30),
    (datetime(2025, 1, 5), "salário", "salário", "receita", 1800.00),
    (datetime(2025, 1, 8), None, "transporte ", "despesa", 24.00),          # espaço sobrando de propósito
    (datetime(2025, 1, 10), "investimento", "aplicação", "despesa", 300.00),
    (datetime(2025, 1, 15), "rendimento", "aplicação", "receita", 4.20),
    (datetime(2025, 1, 20), None, "pix", "despesa", 35.00),
    (datetime(2025, 1, 22), None, "pix", "receita", 20.00),
    (datetime(2025, 2, 2), "lanche", "alimentação", "despesa", 18.50),
]


def gerar_xlsx(saldo_inicial: float = 100.0, limite: float = 150.0) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Planilha1"
    ws.append(["data", "descrição", "categoria", "tipo", "valor", "valor corrigido", "saldo", None, None, None,
               None, None, None, "limite de gasto"])
    ws.append([None] * 6 + [saldo_inicial] + [None] * 6 + [limite])
    saldo = saldo_inicial
    for d, desc, cat, tipo, valor in PLANILHA:
        corr = -valor if tipo == "despesa" else valor
        saldo = round(saldo + corr, 2)
        ws.append([d, desc, cat, tipo, valor, corr, saldo])
    wb.save(OUT / "planilha_exemplo.xlsx")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    gerar_csv()
    gerar_xlsx()
    print("Gerado em", OUT)
