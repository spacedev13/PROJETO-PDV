from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from sqlalchemy.engine import make_url

from pdv.backup import _postgres_environment, database_engine, verify_backup_file
from pdv.config import settings


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1_048_576), b""):
            value.update(chunk)
    return value.hexdigest()


def _restore_images(manifest: dict[str, object], base: Path, data_dir: Path) -> None:
    images_directory = manifest.get("images_directory")
    if not isinstance(images_directory, str):
        return
    source = base / images_directory
    if not source.is_dir():
        raise RuntimeError("Diretório de imagens declarado no manifesto não existe.")
    destination = data_dir / "product-images"
    if destination.exists():
        raise RuntimeError("Destino de imagens já existe; preserve ou mova-o antes de restaurar.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, destination)


def _restore_postgresql(backup: Path, target_url: str) -> None:
    target, environment = _postgres_environment(make_url(target_url))
    command = [
        settings.postgres_restore_binary,
        "--clean",
        "--if-exists",
        "--no-owner",
        "--no-privileges",
        "--dbname",
        *target,
    ]
    if settings.postgres_tools_container:
        remote_path = f"/tmp/pdv-restore-{uuid.uuid4().hex}.dump"
        copied = subprocess.run(
            ["docker", "cp", str(backup), f"{settings.postgres_tools_container}:{remote_path}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if copied.returncode != 0:
            raise RuntimeError("Não foi possível transferir o backup para a ferramenta PostgreSQL.")
        password = environment.pop("PGPASSWORD", None)
        docker_command = ["docker", "exec"]
        if password:
            docker_command.extend(["--env", f"PGPASSWORD={password}"])
        try:
            completed = subprocess.run(
                [*docker_command, settings.postgres_tools_container, *command, remote_path],
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                check=False,
                timeout=300,
            )
        finally:
            subprocess.run(
                ["docker", "exec", settings.postgres_tools_container, "rm", "-f", remote_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
    else:
        completed = subprocess.run(
            [*command, str(backup)],
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=False,
            timeout=300,
        )
    if completed.returncode != 0:
        raise RuntimeError("pg_restore falhou; o banco de destino pode exigir recuperação.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Restaura um backup PDV validado.")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("destination", type=Path, nargs="?", help="destino SQLite")
    parser.add_argument("--confirm", action="store_true", help="confirma a operação destrutiva")
    parser.add_argument(
        "--isolated",
        action="store_true",
        help="declara que PDV_RESTORE_DATABASE_URL aponta para banco isolado",
    )
    parser.add_argument("--restore-images-to", type=Path, help="diretório de dados vazio")
    args = parser.parse_args()
    if not args.confirm:
        raise SystemExit("Confirme a restauração com --confirm e mantenha o serviço parado.")
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    backup = args.manifest.parent / str(manifest.get("database", ""))
    engine = manifest.get("database_engine")
    if engine not in {"sqlite", "postgresql"}:
        raise SystemExit("Manifesto sem motor de banco reconhecido.")
    if not backup.is_file() or digest(backup) != manifest.get("sha256"):
        raise SystemExit("Backup inexistente ou hash inválido.")
    try:
        verify_backup_file(backup, str(engine))
    except RuntimeError as exc:
        raise SystemExit("A verificação do backup falhou.") from exc
    if engine == "sqlite":
        if args.destination is None:
            raise SystemExit("Informe o destino SQLite.")
        args.destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(backup, args.destination)
        output = str(args.destination)
    else:
        target_url = os.environ.get("PDV_RESTORE_DATABASE_URL")
        if not target_url or database_engine(target_url) != "postgresql":
            raise SystemExit("Defina PDV_RESTORE_DATABASE_URL para um banco PostgreSQL isolado.")
        if not args.isolated:
            raise SystemExit("Use --isolated; nunca restaure diretamente no banco em operação.")
        _restore_postgresql(backup, target_url)
        output = "Banco PostgreSQL isolado restaurado"
    if args.restore_images_to:
        _restore_images(manifest, args.manifest.parent, args.restore_images_to)
    print(output)
