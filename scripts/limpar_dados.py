"""Apaga as movimentações do banco (mantém categorias, regras e preferências).

Uso (com o app PARADO, na raiz do projeto, com o ambiente virtual ativo):
    python scripts/limpar_dados.py

Cria um backup antes e pede confirmação. Para zerar TUDO (inclusive categorias e regras),
basta apagar o arquivo do banco (config.DB_PATH).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # permite `from src import ...`

from src import database as db  # noqa: E402

TABELAS = ("import_candidates", "classifications", "bank_transactions",
           "imports", "legacy_transactions", "migrations")


def main() -> None:
    conn = db.connect()
    print("Backup criado em:", db.backup_database(conn))
    if input("Apagar TODAS as movimentações e importações? Digite SIM: ").strip() != "SIM":
        sys.exit("Cancelado.")
    with conn:
        conn.execute("DROP TRIGGER IF EXISTS trg_bank_no_delete")      # trava contra exclusão acidental
        for tabela in TABELAS:
            conn.execute(f"DELETE FROM {tabela}")
        conn.execute("DELETE FROM sqlite_sequence")                     # IDs recomeçam do 1
    db.init_db(conn)                                                    # recria a trava
    print("Pronto. Categorias, regras e preferências foram mantidas.")


if __name__ == "__main__":
    main()
