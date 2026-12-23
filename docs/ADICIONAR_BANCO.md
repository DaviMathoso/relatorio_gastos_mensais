# Suportar o extrato de outro banco

Toda a leitura de arquivos está isolada em `src/importer.py`. O restante do sistema (ordenação, conferências,
deduplicação, classificação, gráficos) não depende do formato do banco.

## Caso fácil: só mudam os nomes das colunas
Acrescente os nomes em `config.CSV_COLUMN_ALIASES` (comparação sem acento e sem maiúsculas):
```python
CSV_COLUMN_ALIASES = {
    "date": ("data lancamento", "data", "dt. lancamento"),   # ← novo alias
    ...
}
```
O cabeçalho é localizado **por nome**, então metadados antes da tabela são ignorados automaticamente.
Se o separador for diferente, ajuste `CSV_DELIMITER`; se a codificação for outra, `CSV_ENCODINGS`.

## Caso difícil: layout diferente (OFX, colunas de débito/crédito separadas…)
1. Crie uma classe em `src/importer.py` com `profile`, `matches(text)` e `parse(text, encoding)`, devolvendo um
   `ParsedStatement` (use `SemicolonStatementParser` como modelo).
2. Registre-a na lista `PARSERS`.
3. Regras: valores em **centavos (int)**; despesas negativas e receitas positivas; guarde histórico/descrição
   **exatamente como vieram**; reporte problemas como `Issue`/`InvalidRow`, nunca corrija em silêncio.
4. Crie um arquivo fictício em `examples/` e testes em `tests/test_importer.py`.

O que o sistema espera de cada linha: data, histórico, descrição, valor e (idealmente) saldo. O **saldo** é usado para
reconstruir a ordem dentro do dia e para reconhecer movimentações já importadas; sem ele a importação funciona, mas com
menos conferências.
