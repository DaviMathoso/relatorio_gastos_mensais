import pandas as pd
import matplotlib.pyplot as plt

# Nome do arquivo
arquivo = 'Gastos_ex.xlsx'

# Seleção da planilha
wb = pd.ExcelFile(arquivo)
print("Planilhas disponíveis:", wb.sheet_names)

sheet_name = input("Digite o nome da planilha: ").strip()

if sheet_name not in wb.sheet_names:
    print(f"Erro: Planilha '{sheet_name}' não encontrada!")
    exit()

# Carregar os dados da planilha selecionada
df = pd.read_excel(arquivo, sheet_name=sheet_name)

# Separar 'pix' por tipo (despesa/receita)
df['categoria_ajustada'] = df['categoria'].astype(str).str.lower()
mask_pix = df['categoria_ajustada'] == 'pix'
df.loc[mask_pix & (df['tipo'] == 'despesa'), 'categoria_ajustada'] = 'pix_despesa'
df.loc[mask_pix & (df['tipo'] == 'receita'), 'categoria_ajustada'] = 'pix_receita'
df['categoria_ajustada'] = df['categoria_ajustada'].str.capitalize()

# Filtrar apenas as despesas
df_despesas = df[df['tipo'] == 'despesa']

# Contar frequência por categoria ajustada
contagem_categorias = df_despesas['categoria_ajustada'].value_counts()

# Preparar explode (destaca a maior)
explode = [0.1 if idx == contagem_categorias.idxmax() else 0 for idx in contagem_categorias.index]

# Paleta de cores
cores = plt.cm.tab10(range(len(contagem_categorias)))

# ─── GRÁFICO DE PIZZA COM A FORMATAÇÃO QUE VOCÊ PEDIU ───────────────────────
plt.figure(figsize=(9, 9))

wedges, texts, autotexts = plt.pie(
    contagem_categorias,
    labels=contagem_categorias.index,
    autopct='%1.1f%%',
    explode=explode,
    colors=cores,
    shadow=True,
    startangle=90,
    textprops={'fontsize': 9, 'fontweight': 'bold'},
    pctdistance=0.85,          # Porcentagem mais para dentro
    labeldistance=1.1,         # Nomes mais para fora
    wedgeprops={'edgecolor': 'white'}
)

# Ajustar cor do texto das porcentagens para contraste
for autotext in autotexts:
    autotext.set_color('white')
    autotext.set_fontweight('bold')

# Título e ajustes finais
plt.title(f'Distribuição de Frequência de Gastos por Categoria - {sheet_name}', fontsize=14)
plt.axis('equal')

# Texto de destaque da categoria mais frequente
categoria_mais_frequente = contagem_categorias.idxmax()
frequencia_maxima = contagem_categorias.max()
plt.figtext(0.5, 0.02,
            f'Categoria mais frequente: {categoria_mais_frequente} ({frequencia_maxima} vezes)',
            ha='center', fontsize=11,
            bbox=dict(facecolor='yellow', alpha=0.4))

plt.tight_layout()
plt.show()