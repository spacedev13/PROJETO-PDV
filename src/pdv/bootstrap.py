from __future__ import annotations

import argparse
import getpass
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select

from pdv.config import settings
from pdv.db import SessionLocal
from pdv.models import KitchenStation, Restaurant, Role, User
from pdv.security import ROLE_PRESETS, hash_password


def migrate() -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(config, "head")


def main() -> None:
    parser = argparse.ArgumentParser(description="Inicializa uma instalação local de PDV.")
    parser.add_argument("--restaurant", required=True, help="Nome do restaurante")
    parser.add_argument("--timezone", default="America/Fortaleza")
    parser.add_argument("--admin-username", required=True)
    args = parser.parse_args()
    password = getpass.getpass("Senha inicial do administrador: ")
    if len(password) < 8:
        raise SystemExit("A senha deve ter pelo menos 8 caracteres.")
    migrate()
    db = SessionLocal()
    try:
        if db.scalar(select(Restaurant.id)):
            raise SystemExit(
                "A instalação já foi provisionada; não há senha administrativa padrão."
            )
        restaurant = Restaurant(name=args.restaurant, timezone=args.timezone)
        db.add(restaurant)
        db.flush()
        station = KitchenStation(restaurant_id=restaurant.id, code="COZINHA", name="Cozinha")
        db.add(station)
        db.add(KitchenStation(restaurant_id=restaurant.id, code="BAR", name="Bar"))
        db.flush()
        roles: dict[str, Role] = {}
        for code, (name, permissions) in ROLE_PRESETS.items():
            role = Role(
                restaurant_id=restaurant.id,
                code=code,
                name=name,
                permissions=permissions,
                station_id=station.id if code == "kitchen" else None,
            )
            roles[code] = role
            db.add(role)
        db.flush()
        db.add(
            User(
                restaurant_id=restaurant.id,
                role_id=roles["admin"].id,
                username=args.admin_username.lower(),
                display_name="Administrador",
                password_hash=hash_password(password),
            )
        )
        db.commit()
        print("Instalação provisionada. Inicie com: uv run pdv")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
