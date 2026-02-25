import pandas as pd
import matplotlib.pyplot as plt

arquivo = 'Gastos_ex.xlsx'

# Mostrar planilhas disponíveis
wb = pd.ExcelFile(arquivo)
print("Planilhas disponíveis:", wb.sheet_names)

sheet_name = input("Digite o nome da planilha: ").strip()

if sheet_name not in wb.sheet_names:
    print(f"Erro: Planilha '{sheet_name}' não encontrada!")
    exit()

# ─── LER SALDO INICIAL DA CÉLULA G2 ───────────────────────────────
df_cabecalho = pd.read_excel(
    arquivo, 
    sheet_name=sheet_name, 
    nrows=1,            # só a primeira linha de dados
    usecols="G"         # só coluna G
)
saldo_inicial = float(df_cabecalho.iloc[0, 0])  # G2 = primeira linha, coluna única
print(f"Saldo inicial lido da célula G2: R$ {saldo_inicial:.2f}")
# ─────────────────────────────────────────────────────────────────────

# Carregar os dados normais da planilha
df = pd.read_excel(arquivo, sheet_name=sheet_name)

# Remover linhas sem data
df = df.dropna(subset=['data'])

# Converter data para string no formato dd/mm/yyyy
df['data'] = df['data'].dt.strftime('%d/%m/%Y')

# Ordenar por data (segurança, evita problemas se as linhas estiverem fora de ordem)
df = df.sort_values('data').reset_index(drop=True)

# ─── PEGAR A PRIMEIRA DATA REAL DA PLANILHA (normalmente A3) ──────
primeira_data = df['data'].iloc[0]                    # primeira data válida
label_inicial = f"{primeira_data} (inicial)"
print(f"Data inicial usada no gráfico: {label_inicial}")
# ─────────────────────────────────────────────────────────────────────

# Inicializar listas para o gráfico
saldos = [saldo_inicial]
saldo_atual = saldo_inicial
gastos = [0]  # gasto zero no ponto inicial

# Calcular saldo acumulado (apenas UM loop, sem repetição!)
for _, row in df.iterrows():
    if row['tipo'] == 'despesa':
        gasto = row['valor']
        saldo_atual -= gasto
        gastos.append(gasto)
    elif row['tipo'] == 'receita':
        saldo_atual += row['valor']
        gastos.append(0)
    else:
        gastos.append(0)  # caso tenha outro tipo, não altera
    saldos.append(saldo_atual)

# ─── EIXO X AGORA COM DATA DINÂMICA ────────────────────────────────
x = [label_inicial] + df['data'].tolist()
y = saldos
# ─────────────────────────────────────────────────────────────────────

# Calcular total de gastos por dia (para anotações)
gastos_por_dia_dict = df[df['tipo'] == 'despesa'].groupby('data')['valor'].sum().to_dict()
gastos_por_dia = [0]  # inicial
for data in df['data'].tolist():
    gastos_por_dia.append(gastos_por_dia_dict.get(data, 0))

# ─── GERAÇÃO DO GRÁFICO ────────────────────────────────────────────
plt.figure(figsize=(12, 6))  # um pouco maior pra respirar melhor

# Largura das barras (quanto menor, mais fininhas)
bar_width = 0.4   # 0.4 = bem fininho, 0.8 = bem grosso (padrão é ~0.8)

# Vamos calcular o valor líquido por dia (receita - despesa) para colorir e anotar corretamente
valores_liquidos_por_dia = df.groupby('data').apply(
    lambda g: g[g['tipo'] == 'receita']['valor'].sum() - g[g['tipo'] == 'despesa']['valor'].sum()
).to_dict()

# Lista com o valor líquido para cada ponto (0 no inicial)
valores_liquidos = [0] + [valores_liquidos_por_dia.get(data, 0) for data in df['data']]

for i in range(len(x)):
    valor_liquido = valores_liquidos[i]
    altura = y[i]  # altura da barra continua sendo o saldo acumulado

    if i == 0:  # ponto inicial
        cor = '#27ae60'  # verde escuro pro inicial
    elif valor_liquido > 0:  # mais receita que despesa no dia
        cor = '#2ECC71'  # verde claro
    elif valor_liquido < 0:  # mais despesa
        cor = '#E74C3C'  # vermelho mais vivo
    else:  # dia neutro (ou só receitas/despesas iguais)
        cor = '#95A5A6'  # cinza neutro

    plt.bar(x[i], altura, width=bar_width, color=cor, edgecolor='white', linewidth=0.5)

plt.grid(True, axis='y', alpha=0.3, linestyle='--')
plt.title(f"Evolução do Saldo - {sheet_name}", fontsize=14, pad=15)
plt.xlabel("Data")
plt.ylabel("Saldo (R$)")
plt.xticks(rotation=45, ha='right', fontsize=9)
plt.ylim(0, max(y) * 1.12 if max(y) > 0 else 100)

# Anotações: valor líquido do dia (apenas quando diferente de zero)
datas_anotadas = set()
for i in range(1, len(x)):
    data_atual = x[i]
    liquido = valores_liquidos[i]

    if data_atual not in datas_anotadas and liquido != 0:
        texto = f"R$ {liquido:+.2f}"   # mostra + ou - automaticamente
        cor_texto = 'darkgreen' if liquido > 0 else 'darkred'

        plt.annotate(texto,
                     (x[i], y[i]),
                     textcoords="offset points",
                     xytext=(0, 12 if liquido > 0 else -25),  # acima se positivo, abaixo se negativo
                     ha='center',
                     fontsize=9,
                     fontweight='bold',
                     color=cor_texto,
                     bbox=dict(facecolor='white', alpha=0.7, edgecolor='none', pad=2))

        datas_anotadas.add(data_atual)

plt.tight_layout()
plt.show()