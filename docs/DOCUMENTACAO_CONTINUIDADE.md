# DOCUMENTAÇÃO DE CONTINUIDADE — Controle Financeiro Pessoal

> Documento técnico para quem for dar continuidade ao projeto (pessoa ou IA). Leia antes de alterar qualquer coisa.

## 1. Objetivo
Aplicação pessoal e **local** para: importar extratos bancários CSV → classificar (tipo financeiro + categoria +
descrição personalizada) → persistir em SQLite → analisar em um dashboard Streamlit/Plotly. Substitui os dois scripts
Matplotlib originais (que continuam no histórico do Git), preservando o que funcionava (evolução, distribuição por categoria, separação Pix
receita/despesa, limite de gasto) e corrigindo limitações.

## 2. Tecnologias (versões testadas)
Python 3.12.3 · streamlit 1.68.0 · plotly 7.2.0 · pandas 3.0.6 · openpyxl 3.1.5 · pytest 9.2.0 · SQLite (stdlib).
`requirements.txt` usa limites mínimos (`streamlit>=1.50` porque a UI usa `width="stretch"`; **não testado em versões menores**).
O código foi escrito para funcionar com pandas 2.2+ e 3.x.

## 3. Arquitetura
Camadas (dependências só para baixo; nenhum módulo de `src/` importa Streamlit exceto `ui.py`):
```
pages/*.py, app.py   (Streamlit)  ──►  src/ui.py
                                        │
        src/processor.py  ◄── importer.py (parsing)        src/migration.py (Excel)
              │   │                 │                             │
   categorizer.py   analytics.py (pandas puro)       database.py (SQLite)
              └──────────── validators.py ── config.py ───────────┘
```
Fluxo de dados: `bytes do CSV → importer.parse_statement → processor.order_transactions/check_consistency →
build_ordered (chaves) → plan_import (novas/existentes/ambíguas) → commit_import (SQLite + categorizer.suggest) →
database.fetch_transactions → analytics.build_dataframe → filtros/KPIs/séries → pages (Plotly)`.

## 4. Estrutura de diretórios e responsabilidades
| Arquivo | Responsabilidade |
|---|---|
| `app.py` | `set_page_config`, menu lateral (`st.navigation`, 4 páginas), contadores na sidebar |
| `config.py` | **Única** fonte de caminhos, parâmetros, cores, categorias/regras semente, `OWN_NAMES` |
| `src/validators.py` | `Issue`, parse de dinheiro pt-BR → **centavos (int)**, datas estritas dd/mm/aaaa, `normalize_text`, `format_brl` |
| `src/importer.py` | Decodificação, localização do cabeçalho **por nome**, metadados, linhas válidas/inválidas. Parsers registrados em `PARSERS` |
| `src/processor.py` | Seção 1 pura: ordenação, conferências, chaves, `plan_import`. Seção 2: `preview_import`, `commit_import`, `resolve_candidate`, `reapply_rules` |
| `src/categorizer.py` | Regras → `Suggestion` (tipo, categoria, status, observação). Sem acesso a banco |
| `src/database.py` | Schema, semente, CRUD (categorias, regras, settings, importações, classificações, legado), backup |
| `src/analytics.py` | DataFrame, filtros, KPIs, séries dos gráficos, distribuições, limite, exportação (sem Plotly) |
| `src/migration.py` | Planilha Excel do modelo antigo → `legacy_transactions` |
| `src/ui.py` | Conexão em cache, CSS, filtro de período, `transaction_editor` (`st.data_editor`), criar regra |
| `pages/dashboard.py` | Layout do wireframe + figuras Plotly (`figure_evolution`, `figure_distribution`) |
| `pages/transactions.py` · `import_data.py` · `settings.py` | Movimentações/exportação · Importação/ambíguas/histórico/migração · Categorias/regras/limite/backup |
| `scripts/` | `limpar_dados.py` (apaga movimentações), `gerar_exemplos.py` (recria `examples/`) |
| `examples/` | Extrato CSV e planilha Excel **fictícios** para testar o sistema |
| `docs/` | Esta documentação e guias (`PERSONALIZAR.md`, `ADICIONAR_BANCO.md`) |
| `config_local.py` | **Opcional e ignorado pelo Git**: seus dados pessoais (veja `docs/PERSONALIZAR.md`) |

## 5. Banco SQLite (`data/database/financeiro.db`, `PRAGMA user_version=1`)
Valores monetários: `INTEGER` em centavos. Datas: `TEXT` ISO (`YYYY-MM-DD`).

**Originais (imutáveis)** — `bank_transactions`: `id, import_id, source_row, account, tx_date, seq, historico,
descricao_original, valor_cents, saldo_cents, base_key, dedup_key (UNIQUE), created_at`. Triggers abortam
`UPDATE` e `DELETE` (protege "nunca sobrescrever a descrição original" e "não apagar automaticamente").
`seq` = posição cronológica reconstruída dentro do arquivo importado.

**Personalizadas** — `classifications` (1:1 com `bank_transactions`): `tx_type, category_id, custom_description,
status ('confirmed'|'auto'|'review'), rule_id, note, updated_at` · `categories (name, norm_name UNIQUE, color)` ·
`category_types (category_id, tx_type)` · `rules (hist_pattern, desc_pattern, match_mode, direction, tx_type,
category_id, needs_review, note, priority, active)` · `settings (key,value)`: `seeded`, `spending_limit_cents`, `spending_limit_period`.

**Auditoria** — `imports` (arquivo, sha256, caminho salvo, perfil, codificação, conta, período, saldos, contagens, `issues_json`) ·
`import_candidates` (linhas ambíguas e a decisão `new|duplicate`).

**Legado (Excel)** — `migrations (file_sha256 UNIQUE, saldo inicial, limite, relatório)` · `legacy_transactions`
(`descricao_excel, categoria_excel, tipo_excel` originais; `valor_cents` com sinal; `saldo_excel_cents`; `tx_type, category_id, custom_description, status, note`).

Tipos gravados: `receita | despesa | transferencia`. Rótulos de UI em `config.TYPE_LABELS`.

## 6. Identificação de transações e reimportação
- `base_key = sha256(conta | data | histórico | descrição | valor)` (textos normalizados: sem acento, minúsculas, espaços colapsados).
- `dedup_key = sha256(base_key | saldo) + "#" + n`, com *n* = nº da ocorrência idêntica dentro do arquivo.
  O **saldo do banco** distingue transações legítimas idênticas no mesmo dia (ex.: duas passagens de R$ 6,13).
- `plan_import`: (1) `dedup_key` já existe ou foi marcada "duplicata" pelo usuário → **existente**; (2) mesma `base_key`
  de uma linha do banco ainda não pareada, mas saldo diferente/ausente → **ambígua** (vai para `import_candidates`, nada é inserido);
  (3) caso contrário → **nova**. Candidatos pendentes não são recriados em reimportações.
- Reimportar nunca toca em linhas existentes ⇒ classificações e descrições ficam intactas. Cópia original do arquivo em `data/imports/` (nome com sufixo do hash se houver conflito de conteúdo).
- Sem coluna Saldo, a identidade cai em `base_key + ocorrência` (aviso `SALDO_COLUMN_MISSING`).

## 7. Fluxo de importação (formato de referência: `examples/extrato_exemplo.csv`)
1. Decodifica (`utf-8-sig`, senão `latin-1`). 2. Acha o cabeçalho por nome (era a linha 7). 3. Lê metadados (conta, período, saldo).
4. Converte linhas; inválidas viram `InvalidRow` (reportadas, nada é corrigido). 5. Ordena por data real; dentro do dia usa a
**cadeia de saldos** (saldo antes = saldo − valor; ordem = trilha euleriana, Hierholzer) porque o extrato não tem horário.
6. Confere: período declarado × datas reais, continuidade de saldos, significado do "Saldo" do cabeçalho.
7. Planeja (nova/existente/ambígua). 8. Usuário confirma. 9. `commit_import` grava tudo em **uma transação**.

**Particularidades do formato de extrato suportado** (observadas em extratos reais e reproduzidas em `examples/`)
- Ordenado como *texto* da data (`01/04` vem antes de `03/03`); dentro do dia, do mais novo ao mais antigo.
- O "Saldo" do cabeçalho é o saldo **final** (coincide com o saldo após o último lançamento), não o inicial. O saldo inicial é derivado: saldo do 1º lançamento − seu valor.
- O período declarado pode diferir das datas reais, e um arquivo pode cobrir mais de um mês.
- A soma dos valores é igual a saldo final − saldo inicial (usada como conferência).
Avisos possíveis (`Issue.code`): `FILE_NOT_CHRONOLOGICAL, INTRADAY_REORDERED, INTRADAY_ORDER_AMBIGUOUS, INTRADAY_ORDER_UNVERIFIED,
BALANCE_CHAIN_BREAK, HEADER_BALANCE_IS_CLOSING/IS_OPENING/UNMATCHED, PERIOD_DIFFERS_FROM_DATES, DATES_OUTSIDE_PERIOD, MULTIPLE_MONTHS,
INVALID_ROWS, SALDO_COLUMN_MISSING, FILE_ALREADY_IMPORTED`.

## 8. Regras de classificação
- Tipo inicial = **sinal** do valor (>0 receita, <0 despesa, 0 → revisão). "Pix" no histórico **nunca** implica transferência.
- Regras (`rules`) por prioridade crescente; a primeira que casa vence. Campos: padrão no histórico e/ou descrição, modo (`contains`, `word`, `regex` — regex deve estar em minúsculas/sem acento), sentido (`any|in|out`), tipo/categoria aplicados, `needs_review`, observação.
- Status: `auto` (regra segura), `review` (sem regra, sem categoria, regra "sugerir apenas", categoria incompatível com o tipo), `confirmed` (usuário). Só `confirmed` é intocável por `reapply_rules`.
- Sementes (`config.SEED_RULES`): supermercado→Alimentação, posto/Uber/estacionamento→Transporte, restaurantes→Alimentação, streaming→Assinaturas, rendimentos B3→Rendimentos (auto); **sugestões que exigem revisão**: Pix com o nome do titular→Transferência, transporte coletivo→Transporte, recebimento recorrente→Salário (regra de **exemplo** com a empresa fictícia "Empresa Exemplo"), fatura de cartão (sem tipo/categoria), Apple, outros eventos B3.
  O nome do titular (`OWN_NAMES`) e regras pessoais devem ficar em `config_local.py` (ignorado pelo Git).
- Categorias são independentes do tipo; `category_types` define quais tipos cada uma aceita (validado em `set_classification`; Aplicação aceita Transferência, e Receita após a migração). Remover categoria em uso (movimentações ou regras) é bloqueado.

## 9. Regras dos cálculos financeiros (`analytics.py`, centavos)
- Receitas = Σ valor(Receita) · Despesas = −Σ valor(Despesa) (estorno positivo reduz despesa).
- Transferências à parte: entradas, saídas, **bruto = entradas+saídas**, líquido = entradas−saídas. Nunca somadas a receitas/despesas.
- Resultado operacional = Receitas − Despesas · Variação do saldo = Σ de **todas** (reconcilia com o saldo do banco: no extrato de exemplo, 3.491,83 − 500,00).
- Exemplo do enunciado (3000/300/500 out/200 in) vira teste: receitas 3000, despesas 300, transferências brutas 700, operacional 2700, variação 2400.
- Evolução de gastos: só Despesas, dias sem gasto preenchidos com 0. Saldo acumulado: saldo informado pelo banco ao fim do dia (só origem `banco`; Excel nunca entra).
- Estrutura preparada para múltiplas contas (`account`), mas o cálculo atual assume **uma conta** (ver §13).

## 10. Gráficos e interface
- **Layout (wireframe)**: menu lateral = `st.navigation`; área principal `st.columns([1.15, 1])`: esquerda = Evolução + Para revisar; direita = Distribuição (legenda Plotly **abaixo**) + Indicadores. `st.columns` empilha em telas estreitas; sidebar recolhe sozinha. Sem posicionamento absoluto.
- Gráfico 1: radio `Gastos acumulados | Gasto diário | Saldo acumulado`; hover com valores em BRL; eixo sem corte em zero (saldo pode ser negativo).
- Gráfico 2: `Categoria` (tipo: despesas/receitas/transferências/todos; medida: valor ou frequência; "separar por tipo" preserva Pix receita×despesa) ou `Tipo financeiro`. Interação: legenda clicável e hover; clicar na fatia **não** filtra (pendente).
- Indicadores: lista `indicators()` em `dashboard.py` (acrescente tuplas para novos) + limite de gasto quando o período foi definido.
- Filtro de período (mês/intervalo) e toggle do Excel em `ui.period_filter`.
- Edição: `ui.transaction_editor` (tipo, categoria, descrição personalizada, "Confirmar"); salvar via `_save_changes`; chave do widget muda após salvar (`_ver`) para limpar o estado.

## 11. Migração do Excel (`migration.py`)
Colunas por nome; saldo inicial = linha sem data com saldo (antiga G2); `limite de gasto` por nome da coluna. `valor corrigido` é recalculado (valor+tipo); saldo do Excel só conferido (`EXCEL_BALANCE_MISMATCH`). Categorias normalizadas (`'transporte '` → Transporte, reportado). `aplicação/poupança`: despesa → sugere **Transferência**; receita → mantém Receita; ambos `review`. Categorias novas criadas (Pix, Poupança); associações ampliadas apenas de forma aditiva. Linhas em branco reportadas. Reexecução do mesmo arquivo é bloqueada (sha256). **Nenhuma associação** com movimentações bancárias (as datas nem se sobrepõem: 2025 × 2026). O "limite de gasto" da planilha é importado para `settings`, **sem período** (a planilha não diz se é dia/semana/mês).

## 12. Funcionalidades
**Concluídas**: importador modular por nome de coluna; ordenação e conferências; identificação/dedup/ambíguas; SQLite com dados originais imutáveis; regras configuráveis; edição e confirmação; categorias CRUD com integridade; dashboard conforme wireframe; filtros; exportação CSV; backup; migração Excel; configuração pessoal fora do Git; arquivos de exemplo; testes (91).
**Pendentes / ideias**: parser de outro banco; detecção de recorrência (salário) além de regras estáticas; parear transferências entre contas próprias (multi-conta); clicar na fatia para filtrar; mesclar categorias; ações em lote na tabela; orçamento por categoria; gráficos comparativos mês a mês; importar CSV direto de `data/imports/` pela UI; tema configurável via `config.py` além das cores atuais.

## 13. Problemas conhecidos e limitações
1. **A interface não foi inspecionada visualmente em navegador** (ambiente sem navegador). Verificado: servidor sobe (`/_stcore/health` ok), `AppTest` renderiza as 4 páginas e o `app.py` sem exceções, troca de modos dos gráficos funciona, lógica de salvar edições testada. Ajustes finos de espaçamento/altura podem ser necessários — veja primeiro `config.CHART_HEIGHT` e o CSS em `ui.inject_css`.
2. Interações do `st.data_editor` não são simuláveis no `AppTest`; testou-se `_save_changes` diretamente.
3. Ordem intradiária é reconstruída por saldos; se mais de uma ordem for compatível, há aviso e uma é escolhida (a detecção só roda para dias com ≤ `ORDER_UNIQUENESS_MAX_ROWS` linhas).
4. Uma conta apenas: transferências entre duas contas próprias importadas apareceriam duas vezes no bruto.
5. As regras semente são genéricas; revise-as para o seu caso. Muitas movimentações caem em revisão por escolha de projeto (conservadorismo).
6. `streamlit>=1.50` presumido, só testado na 1.68.
7. Valores "Sem tipo" (tipo `NULL`, ex.: valor 0 não classificado) entram só na variação do saldo.
8. Conta no CSV vem mascarada (`xxxxxx`); duas contas mascaradas iguais seriam indistinguíveis.

## 14. Decisões arquiteturais e justificativas
- **Centavos inteiros** em todo lugar: evita erro de ponto flutuante; conversão para reais só na plotagem.
- **Originais imutáveis por trigger**: garante a regra de negócio mesmo se o código tiver bug.
- **Classificação em tabela separada**: reimportação não pode sobrescrever personalização.
- **Saldo na chave de deduplicação**: é o melhor discriminador de transações idênticas; ambiguidade vira decisão do usuário, nunca suposição.
- **Importação em duas etapas (prévia → confirmar)** e commit atômico.
- **Excel em tabela própria**, com toggle: respeita "não presumir associações" e mantém a curva de saldo bancária pura.
- **Tipo `Transferência` só por contexto**: Pix sozinho não basta; nome do titular só *sugere*.
- **Regras locais e transparentes** (sem IA); simulador em Configurações.
- **`st.navigation` + `pages/`** em vez do auto-descobrimento, para controlar menu e ordem.
- Módulo extra `ui.py`/`migration.py` além da estrutura sugerida: separam responsabilidades (Streamlit × lógica; Excel × CSV).

## 15. Comandos
```bat
python -m venv .venv && .venv\Scripts\activate && pip install -r requirements.txt
streamlit run app.py
python scripts/limpar_dados.py   :: apaga movimentações (com backup e confirmação)
python scripts/gerar_exemplos.py :: recria examples/
python -m pytest            :: 91 testes (~5 s)
```

---
# INSTRUÇÕES PARA A PRÓXIMA IA

**Estado atual**: versão 1.0 funcional. Importação, classificação, edição, dashboard, migração do Excel, backup e
exportação implementados; `python -m pytest` → 91 aprovados. Nenhum dado pessoal vai no repositório (`data/` e `config_local.py` ignorados).

**Últimas alterações**: criação completa da arquitetura (config, src/*, pages/*, tests/*); refatoração da ordenação
intradiária (`_start_nodes/_euler_order/_count_orders`) para detectar ambiguidade também em circuitos de saldo; configuração pessoal opcional em `config_local.py`; arquivos fictícios em `examples/`;
scripts utilitários em `scripts/`.

**Arquivos prioritários para análise**: `config.py` → `src/processor.py` (ordenação, chaves, plano de importação) →
`src/database.py` (schema e integridade) → `src/analytics.py` (regras financeiras) → `pages/dashboard.py` → `src/ui.py` → `tests/`.

**O que ainda precisa ser feito** (por prioridade): (1) **olhar a interface num navegador** e ajustar layout/altura dos gráficos;
(2) revisar com o usuário as regras semente e o significado do "limite de gasto" (período); (3) parser para outros bancos
(novo `Parser` em `importer.PARSERS`, aliases em `config.CSV_COLUMN_ALIASES`); (4) multi-conta e pareamento de transferências;
(5) itens da lista "Pendentes" (§12).

**Cuidados para evitar regressões**
- Nunca converta dinheiro para `float` em cálculos; use centavos. Não mude a fórmula de `dedup_key`/`base_key` sem migrar o banco (quebra o reconhecimento de importados).
- Não remova os triggers de `bank_transactions`; não escreva SQL que atualize colunas originais.
- `reapply_rules`/`apply_suggestion` não podem tocar em `status='confirmed'` nem em `custom_description` (há teste).
- Não "corrija" dados do arquivo em silêncio: gere `Issue`.
- Transferências nunca entram em receitas/despesas/gastos; `Variação do saldo` deve continuar reconciliando com o saldo do banco (teste).
- Ao mudar `config.SEED_*`, lembre que a semente só roda uma vez (`settings.seeded`); bancos existentes não são atualizados.
- Novos widgets em `data_editor` precisam do padrão de chave versionada (`_ver`) para não reaplicar edições antigas.
- Rode `python -m pytest` antes de entregar; os testes usam apenas dados sintéticos (`tests/conftest.py`) e ignoram `config_local.py` (`CF_IGNORE_LOCAL=1`).
- **Nunca** commite dados reais: nada de extratos, `.db`, nomes ou estabelecimentos reais em código, testes ou documentação. Use os exemplos fictícios de `examples/`.
