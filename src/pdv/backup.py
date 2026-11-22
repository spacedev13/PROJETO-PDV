from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from pdv.config import settings


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1_048_576), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description="Cria backup SQLite consistente e verificado.")
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    if not settings.database_url.startswith("sqlite:///"):
        raise SystemExit("O backup integrado suporta somente SQLite local.")
    database_path = Path(settings.database_url.removeprefix("sqlite:///"))
    if not database_path.exists():
        raise SystemExit("Banco de dados não encontrado.")
    args.destination.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    temporary = args.destination / f"pdv-{stamp}.db.tmp"
    final = args.destination / f"pdv-{stamp}.db"
    source = sqlite3.connect(database_path)
    target = sqlite3.connect(temporary)
    try:
        source.backup(target)
        target.execute("PRAGMA integrity_check").fetchone()
        fk_errors = target.execute("PRAGMA foreign_key_check").fetchall()
        if fk_errors:
            raise RuntimeError("foreign_key_check falhou")
    finally:
        target.close()
        source.close()
    temporary.replace(final)
    manifest = {
        "created_at": datetime.now(UTC).isoformat(),
        "database": final.name,
        "sha256": sha256(final),
        "timezone": "UTC",
        "restore_note": (
            "Restaure somente em ambiente isolado e valide integrity_check antes de produção."
        ),
    }
    (args.destination / f"pdv-{stamp}.manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    print(final)
