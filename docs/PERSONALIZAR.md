# Personalizar sem expor dados pessoais

O repositório traz apenas dados **fictícios**. Suas informações reais (seu nome, regras específicas, o banco com
suas movimentações) ficam **só no seu computador**.

## O que o Git NÃO versiona (ver `.gitignore`)
| O quê | Onde |
|---|---|
| Banco SQLite com suas movimentações | `data/database/*.db` |
| Cópias dos extratos/planilhas que você importou | `data/imports/` |
| Exportações e backups | `data/exports/` |
| Sua configuração pessoal | `config_local.py` |
| Ambiente virtual | `.venv/` |

## Passo a passo: colocar o seu nome
1. Copie `config_local.example.py` para `config_local.py`.
2. Edite `OWN_NAMES` com o seu nome **como aparece nos extratos**. Pix/TED com esse nome passam a ser *sugeridos* como
   Transferência (sempre em "Para revisar").
3. (Opcional) acrescente regras pessoais em `EXTRA_SEED_RULES`.
4. Reinicie o app.

> **Atenção:** categorias e regras iniciais só são criadas na **primeira execução** (banco novo). Se você já tem um
> banco, ajuste regras em *Configurações → Regras de classificação*; `OWN_NAMES` vale para bancos novos, e para um
> banco existente basta editar/criar a regra "Pix com nome do titular" nessa mesma tela.

## Outras personalizações (também em `config_local.py`)
Qualquer constante MAIÚSCULA de `config.py` pode ser sobrescrita: `DB_PATH` (guardar o banco em outra pasta),
`CHART_HEIGHT`, `TYPE_COLORS`, `CATEGORY_PALETTE`, `REVIEW_PANEL_MAX_ROWS`…

## Antes de publicar um fork ou enviar um commit
- `git status` — nada de `.db`, `data/imports/*`, `config_local.py`, extratos ou planilhas reais.
- Não cole trechos de extratos reais em issues, testes ou documentação; use `examples/`.
- Dados que já foram commitados **permanecem no histórico do Git** mesmo depois de apagados.
