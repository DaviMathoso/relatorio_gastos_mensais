# Controle Financeiro Pessoal

Aplicação **local** para organizar suas finanças a partir de extratos bancários em CSV. Importa as movimentações,
sugere classificações por regras que você controla, guarda tudo em SQLite e mostra análises interativas num dashboard.

**Python · Streamlit · Plotly · SQLite · pandas** — roda no seu computador, sem nuvem, sem APIs externas, sem IA.

## O que faz
- **Importa** extratos CSV (layout configurável, localizado por nome de coluna) e **migra** planilhas Excel antigas.
- **Confere** o arquivo: ordem cronológica, continuidade de saldos, período, significado do saldo do cabeçalho — e avisa, sem corrigir nada em silêncio.
- **Não duplica**: reimportar o mesmo extrato (ou um que se sobrepõe) preserva suas classificações e descrições.
- **Classifica** em *tipo financeiro* (Receita, Despesa, Transferência) e *categoria*, com regras configuráveis; na dúvida, manda para revisão.
- **Dashboard**: evolução de gastos / saldo, distribuição por categoria ou tipo, indicadores e painel "Para revisar".
- **Segurança dos dados**: valores em centavos inteiros, dados originais do banco imutáveis, backup e exportação.

## Início rápido (Windows)

```bat
git clone <URL-DO-REPOSITORIO>
cd controle_financeiro

python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

streamlit run app.py
```
O navegador abre em `http://localhost:8501` (**mantenha o terminal aberto** enquanto usa o app).
Linux/macOS: `python3 -m venv .venv && source .venv/bin/activate`, o restante é igual.

### Experimente com os dados de exemplo
1. Menu **Importação** → envie `examples/extrato_exemplo.csv` → *Confirmar importação*.
2. (Opcional) aba **Migrar Excel antigo** → envie `examples/planilha_exemplo.xlsx`.
3. Abra o **Dashboard**, revise sugestões em *Para revisar* e teste os filtros.

Os arquivos de `examples/` são **100% fictícios**.

### Testes
```bat
python -m pytest
```

## Estrutura do projeto

```
controle_financeiro/
├── app.py                  Ponto de entrada: menu lateral e navegação entre páginas
├── config.py               TODAS as configurações (caminhos, cores, categorias e regras iniciais)
├── config_local.example.py Modelo para sua configuração pessoal (copie para config_local.py)
├── requirements.txt        Dependências
│
├── pages/                  Telas (Streamlit)
│   ├── dashboard.py          gráficos, indicadores e painel "Para revisar"
│   ├── transactions.py       lista editável, filtros e exportação
│   ├── import_data.py        importar CSV, resolver ambiguidades, migrar Excel
│   └── settings.py           categorias, regras, limite de gasto, backup
│
├── src/                    Lógica (sem interface, exceto ui.py)
│   ├── importer.py           lê o arquivo do banco (um "parser" por formato)
│   ├── processor.py          ordena, confere, identifica duplicatas, orquestra a importação
│   ├── categorizer.py        regras de classificação
│   ├── analytics.py          cálculos financeiros e dados dos gráficos
│   ├── database.py           SQLite: tabelas, integridade, backup
│   ├── migration.py          planilha Excel antiga → banco
│   ├── validators.py         conversões e validações (dinheiro, datas, textos)
│   └── ui.py                 componentes compartilhados das telas
│
├── examples/               Arquivos FICTÍCIOS para testar (extrato CSV e planilha Excel)
├── scripts/                limpar_dados.py · gerar_exemplos.py
├── docs/                   Documentação técnica e guias
├── tests/                  Testes automatizados (pytest, dados sintéticos)
└── data/                   Criada em uso — banco, cópias dos arquivos importados, exportações (NÃO versionada)
```

**Onde mexer para…**
| Quero… | Vá em… |
|---|---|
| mudar caminhos, cores, altura dos gráficos | `config.py` (ou `config_local.py`) |
| usar o extrato de outro banco | `docs/ADICIONAR_BANCO.md` e `src/importer.py` |
| mudar como as movimentações são classificadas | Configurações → Regras (ou `src/categorizer.py`) |
| mudar um cálculo financeiro | `src/analytics.py` (regras documentadas no topo do arquivo) |
| mudar o layout do dashboard | `pages/dashboard.py` |

## Usando com seus próprios dados
1. Copie `config_local.example.py` para `config_local.py` e coloque seu nome em `OWN_NAMES` — esse arquivo **não vai para o Git**.
2. Importe seus extratos pela tela **Importação**.
3. Para recomeçar do zero: `python scripts/limpar_dados.py` (faz backup antes e pede confirmação).

Detalhes em [`docs/PERSONALIZAR.md`](docs/PERSONALIZAR.md).

## Regras financeiras (resumo)
- **Receitas** e **Despesas** são somadas separadamente; **Transferências** (aplicações, resgates, entre contas próprias) ficam à parte e nunca contam como gasto nem renda.
- **Resultado operacional** = Receitas − Despesas. **Variação do saldo** = soma de todas as movimentações (bate com o saldo do banco).
- "Pix" sozinho **não** é transferência: só contexto (ex.: seu próprio nome) *sugere* isso, sempre em revisão.

## Privacidade
Funciona offline. Seu banco de dados, extratos importados e `config_local.py` são ignorados pelo Git (`.gitignore`).
Não publique extratos reais em issues, testes ou documentação.

## Documentação
- [`docs/DOCUMENTACAO_CONTINUIDADE.md`](docs/DOCUMENTACAO_CONTINUIDADE.md) — arquitetura, modelo de dados, regras e decisões
- [`docs/PERSONALIZAR.md`](docs/PERSONALIZAR.md) — configuração pessoal sem expor dados
- [`docs/ADICIONAR_BANCO.md`](docs/ADICIONAR_BANCO.md) — suportar outro formato de extrato
