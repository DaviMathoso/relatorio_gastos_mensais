"""EXEMPLO de configuração pessoal.

Copie este arquivo para `config_local.py` (o Git ignora esse nome) e edite o que quiser.
Nada aqui é obrigatório: qualquer constante MAIÚSCULA de config.py pode ser sobrescrita.

Observação: categorias e regras iniciais só são criadas na PRIMEIRA execução (banco novo).
Em um banco que já existe, edite as regras em  Configurações → Regras de classificação.
"""

# Seu nome como aparece nos extratos (Pix/TED para você mesmo são sugeridos como Transferência)
OWN_NAMES = ("Seu Nome Completo",)

# Regras pessoais que entram junto das regras iniciais (somente na primeira execução)
EXTRA_SEED_RULES = [
    # dict(name="Meu mercado", hist_pattern=None, desc_pattern="mercado do bairro", match_mode="contains",
    #      direction="out", tx_type="despesa", category="Alimentação", needs_review=False, priority=45, note=None),
]

# Exemplos de outras personalizações:
# from pathlib import Path
# DB_PATH = Path("D:/MeusDados/financeiro.db")   # guardar o banco fora da pasta do projeto
# CHART_HEIGHT = 420
