"""Baixa a extensão vss do repositório oficial do DuckDB para ser embutida no executável.

Só o build acessa a rede; o app nunca instala extensões em execução. O DuckDB verifica a
assinatura da extensão ao carregar.
"""

from __future__ import annotations

from pathlib import Path

import duckdb

TARGET = Path(__file__).resolve().parents[1] / "vendor" / "duckdb_extensions"


def main() -> None:
    TARGET.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(config={"extension_directory": str(TARGET)})
    connection.execute("INSTALL vss")
    connection.execute("LOAD vss")
    path, version = connection.execute(
        "SELECT install_path, extension_version FROM duckdb_extensions() "
        "WHERE extension_name = 'vss'"
    ).fetchone()
    print(f"vss {version} (DuckDB {duckdb.__version__}): {Path(path).relative_to(TARGET)}")


if __name__ == "__main__":
    main()
