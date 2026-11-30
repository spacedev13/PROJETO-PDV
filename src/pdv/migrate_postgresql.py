from __future__ import annotations

import argparse
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, func, inspect, select
from sqlalchemy.engine import make_url

from pdv.models import Base


def _alembic_config(database_url: str) -> Config:
    config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def _rows_in_batches(
    rows: Iterable[dict[str, Any]], batch_size: int = 500
) -> Iterable[list[dict[str, Any]]]:
    batch: list[dict[str, Any]] = []
    for row in rows:
        batch.append(row)
        if len(batch) == batch_size:
            yield batch
            batch = []
    if batch:
        yield batch


def _copy_table(source: Engine, target: Engine, table: Any) -> tuple[int, int]:
    with source.connect() as source_connection:
        if source.dialect.name == "sqlite":
            source_connection.exec_driver_sql("BEGIN")
        source_column_names = {
            column["name"] for column in inspect(source_connection).get_columns(table.name)
        }
        source_columns = [column for column in table.columns if column.name in source_column_names]
        rows = (dict(row) for row in source_connection.execute(select(*source_columns)).mappings())
        source_count = 0
        with target.begin() as target_connection:
            for batch in _rows_in_batches(rows):
                target_connection.execute(table.insert(), batch)
                source_count += len(batch)
    with target.connect() as target_connection:
        target_count = int(target_connection.scalar(select(func.count()).select_from(table)) or 0)
    return source_count, target_count


def migrate_sqlite_to_postgresql(source_path: Path, target_url: str) -> dict[str, int]:
    if make_url(target_url).get_backend_name() != "postgresql":
        raise RuntimeError("O destino deve ser uma URL PostgreSQL.")
    if not source_path.is_file():
        raise RuntimeError("Banco SQLite de origem não encontrado.")

    source = create_engine(
        f"sqlite:///{source_path.as_posix()}", connect_args={"check_same_thread": False}
    )
    target = create_engine(target_url, pool_pre_ping=True)
    try:
        command.upgrade(_alembic_config(target_url), "head")
        with target.connect() as target_connection:
            occupied = [
                table.name
                for table in Base.metadata.sorted_tables
                if int(target_connection.scalar(select(func.count()).select_from(table)) or 0) > 0
            ]
        if occupied:
            raise RuntimeError("O banco PostgreSQL de destino já possui dados do PDV.")

        counts: dict[str, int] = {}
        for table in Base.metadata.sorted_tables:
            source_count, target_count = _copy_table(source, target, table)
            if source_count != target_count:
                raise RuntimeError(f"Contagem divergente na tabela {table.name}.")
            counts[table.name] = source_count
        return counts
    finally:
        source.dispose()
        target.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Copia SQLite para PostgreSQL preservando dados e IDs."
    )
    parser.add_argument(
        "source", type=Path, help="arquivo SQLite de origem, preferencialmente um backup"
    )
    parser.add_argument(
        "--target-url-env",
        default="PDV_POSTGRES_URL",
        help="nome da variável de ambiente com a URL PostgreSQL",
    )
    parser.add_argument(
        "--confirm", action="store_true", help="confirma a cópia para o destino vazio"
    )
    args = parser.parse_args()
    if not args.confirm:
        raise SystemExit("Confirme a migração com --confirm.")
    target_url = os.environ.get(args.target_url_env)
    if not target_url:
        raise SystemExit(f"A variável {args.target_url_env} não foi definida.")
    try:
        counts = migrate_sqlite_to_postgresql(args.source, target_url)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc
    print("Migração concluída:")
    for table_name, count in counts.items():
        print(f"{table_name}: {count}")
