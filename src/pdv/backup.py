from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.engine import URL, make_url

from pdv.config import settings


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1_048_576), b""):
            digest.update(chunk)
    return digest.hexdigest()


def database_engine(database_url: str | None = None) -> str:
    backend = make_url(database_url or settings.database_url).get_backend_name()
    if backend == "sqlite":
        return "sqlite"
    if backend == "postgresql":
        return "postgresql"
    raise RuntimeError("Motor de banco não suportado para backup integrado.")


def _postgres_environment(url: URL) -> tuple[list[str], dict[str, str]]:
    environment = os.environ.copy()
    if url.password is not None:
        environment["PGPASSWORD"] = url.password
    if settings.postgres_tools_container:
        url = url.set(host="127.0.0.1", port=5432)
    public_url = url.set(drivername="postgresql", password=None).render_as_string(
        hide_password=False
    )
    return [public_url], environment


def _run_postgres_tool(
    command: list[str],
    environment: dict[str, str],
    *,
    input_path: Path | None = None,
    output_path: Path | None = None,
) -> None:
    environment = environment.copy()
    if settings.postgres_tools_container:
        password = environment.pop("PGPASSWORD", None)
        container_command = ["docker", "exec"]
        if password:
            container_command.extend(["--env", f"PGPASSWORD={password}"])
        command = [*container_command, settings.postgres_tools_container, *command]
    try:
        if input_path or output_path:
            with (
                input_path.open("rb") if input_path else open(os.devnull, "rb") as source,
                output_path.open("wb") if output_path else open(os.devnull, "wb") as target,
            ):
                completed = subprocess.run(
                    command,
                    env=environment,
                    stdin=source if input_path else None,
                    stdout=target if output_path else None,
                    stderr=subprocess.PIPE,
                    check=False,
                    timeout=120,
                )
        else:
            completed = subprocess.run(
                command,
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                check=False,
                timeout=120,
            )
    except FileNotFoundError as exc:
        raise RuntimeError("Ferramenta PostgreSQL não encontrada no servidor.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("A operação PostgreSQL excedeu o tempo limite.") from exc
    if completed.returncode != 0:
        raise RuntimeError("A ferramenta PostgreSQL retornou falha; consulte os logs do servidor.")


def _copy_images(destination: Path, stamp: str) -> str | None:
    image_source = settings.data_dir / "product-images"
    image_destination = destination / f"pdv-{stamp}.product-images"
    if image_source.is_dir():
        shutil.copytree(image_source, image_destination)
        return image_destination.name
    return None


def _write_configuration_snapshot(destination: Path, stamp: str) -> str:
    """Salva apenas configuração operacional não sigilosa para recuperação."""
    snapshot = {
        "app_name": settings.app_name,
        "database_engine": database_engine(),
        "secure_cookies": settings.secure_cookies,
        "allowed_origins": sorted(settings.origin_set),
        "created_at": datetime.now(UTC).isoformat(),
    }
    path = destination / f"pdv-{stamp}.configuration.json"
    path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    return path.name


def _backup_sqlite(destination: Path, stamp: str) -> Path:
    database_path = Path(settings.database_url.removeprefix("sqlite:///"))
    if not database_path.exists():
        raise RuntimeError("Banco de dados SQLite não encontrado.")
    temporary = destination / f"pdv-{stamp}.db.tmp"
    final = destination / f"pdv-{stamp}.db"
    source = sqlite3.connect(database_path)
    target = sqlite3.connect(temporary)
    try:
        source.backup(target)
        integrity = target.execute("PRAGMA integrity_check").fetchone()
        if integrity is None or integrity[0] != "ok":
            raise RuntimeError("integrity_check do SQLite falhou")
        if target.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("foreign_key_check do SQLite falhou")
    finally:
        target.close()
        source.close()
    temporary.replace(final)
    return final


def _backup_postgresql(destination: Path, stamp: str) -> Path:
    temporary = destination / f"pdv-{stamp}.dump.tmp"
    final = destination / f"pdv-{stamp}.dump"
    url = make_url(settings.database_url)
    target, environment = _postgres_environment(url)
    command = [
        settings.postgres_dump_binary,
        "--format=custom",
        "--no-owner",
        "--no-privileges",
    ]
    if settings.postgres_tools_container:
        _run_postgres_tool([*command, *target], environment, output_path=temporary)
    else:
        _run_postgres_tool([*command, "--file", str(temporary), *target], environment)
    temporary.replace(final)
    verify_backup_file(final, "postgresql")
    return final


def verify_backup_file(path: Path, engine: str) -> None:
    if engine == "sqlite":
        connection = sqlite3.connect(path)
        try:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()
            foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        finally:
            connection.close()
        if integrity is None or integrity[0] != "ok" or foreign_keys:
            raise RuntimeError("A verificação SQLite do backup falhou.")
        return
    if engine == "postgresql":
        if settings.postgres_tools_container:
            remote_path = f"/tmp/pdv-backup-{uuid.uuid4().hex}.dump"
            try:
                copied = subprocess.run(
                    [
                        "docker",
                        "cp",
                        str(path),
                        f"{settings.postgres_tools_container}:{remote_path}",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
                if copied.returncode != 0:
                    raise RuntimeError(
                        "Não foi possível preparar a verificação do backup PostgreSQL."
                    )
                _run_postgres_tool(
                    [settings.postgres_restore_binary, "--list", remote_path], os.environ.copy()
                )
            finally:
                subprocess.run(
                    ["docker", "exec", settings.postgres_tools_container, "rm", "-f", remote_path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
        else:
            _run_postgres_tool(
                [settings.postgres_restore_binary, "--list", str(path)], os.environ.copy()
            )
        return
    raise RuntimeError("Motor de backup desconhecido.")


def create_backup(destination: Path) -> dict[str, str]:
    """Cria backup consistente de SQLite ou PostgreSQL e o valida antes de publicar."""
    destination.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    engine = database_engine()
    database = (
        _backup_sqlite(destination, stamp)
        if engine == "sqlite"
        else _backup_postgresql(destination, stamp)
    )
    images_directory = _copy_images(destination, stamp)
    configuration_file = _write_configuration_snapshot(destination, stamp)
    digest = sha256(database)
    manifest = {
        "created_at": datetime.now(UTC).isoformat(),
        "database": database.name,
        "database_engine": engine,
        "sha256": digest,
        "images_directory": images_directory,
        "configuration_file": configuration_file,
        "application": settings.app_name,
        "timezone": "UTC",
        "restore_note": (
            "Restaure somente em ambiente isolado ou em janela de manutenção controlada."
        ),
    }
    manifest_path = destination / f"pdv-{stamp}.manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {
        "database": database.name,
        "manifest": manifest_path.name,
        "sha256": digest,
        "engine": engine,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Cria backup consistente e verificado do PDV.")
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        result = create_backup(args.destination)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc
    print(args.destination / result["database"])
