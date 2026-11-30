from __future__ import annotations

import os
from collections.abc import Generator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from pdv.config import settings
from pdv.db import get_db
from pdv.main import app
from pdv.models import KitchenStation, Restaurant, Role, User
from pdv.security import ROLE_PRESETS, hash_password


@pytest.fixture()
def postgres_client(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient]:
    database_url = os.environ.get("PDV_TEST_POSTGRES_URL")
    if not database_url:
        pytest.skip("PDV_TEST_POSTGRES_URL não definido")
    engine = create_engine(database_url, pool_pre_ping=True)
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    monkeypatch.setattr(settings, "database_url", database_url)
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr("pdv.network.SessionLocal", factory)
    monkeypatch.setattr("pdv.main.SessionLocal", factory)
    monkeypatch.setattr("pdv.realtime.SessionLocal", factory)
    monkeypatch.setattr("pdv.api.internet_available", lambda: True)

    def override_db() -> Generator[Session]:
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        db = factory()
        try:
            restaurant = Restaurant(name="Teste PostgreSQL", timezone="America/Fortaleza")
            db.add(restaurant)
            db.flush()
            station = KitchenStation(restaurant_id=restaurant.id, code="COZINHA", name="Cozinha")
            db.add(station)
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
                    username="adminpg",
                    display_name="Administrador PostgreSQL",
                    password_hash=hash_password("senha-segura"),
                )
            )
            db.commit()
        finally:
            db.close()
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def login(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login", json={"username": "adminpg", "password": "senha-segura"}
    )
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["data"]["csrf_token"]}


def test_postgresql_end_to_end_order_flow(postgres_client: TestClient) -> None:
    headers = login(postgres_client)
    group = postgres_client.post("/api/v1/product-groups", headers=headers, json={"name": "Pratos"})
    assert group.status_code == 201
    station = postgres_client.get("/api/v1/stations", headers=headers).json()["data"][0]
    product = postgres_client.post(
        "/api/v1/products",
        headers=headers,
        json={
            "name": "Prato PostgreSQL",
            "price_cents": 2590,
            "group_id": group.json()["data"]["id"],
            "station_id": station["id"],
            "option_groups": [],
        },
    )
    assert product.status_code == 201
    check = postgres_client.post("/api/v1/checks", headers=headers, json={"table_label": "PG 01"})
    assert check.status_code == 201
    session_id = check.json()["data"]["session_id"]
    payload = {
        "session_id": session_id,
        "items": [{"product_id": product.json()["data"]["id"], "quantity": 2, "options": []}],
    }
    order_headers = {**headers, "Idempotency-Key": "postgresql-order-001"}
    first = postgres_client.post("/api/v1/orders", headers=order_headers, json=payload)
    second = postgres_client.post("/api/v1/orders", headers=order_headers, json=payload)
    assert first.status_code == second.status_code == 201
    assert first.json()["data"]["id"] == second.json()["data"]["id"]
    ticket = postgres_client.get("/api/v1/kitchen/tickets", headers=headers).json()["data"][0]
    item = ticket["items"][0]
    ready = postgres_client.post(
        f"/api/v1/kitchen/tickets/{ticket['id']}/items/{item['id']}/ready",
        headers=headers,
        json={
            "expected_version": item["version"],
            "command_id": "postgresql-ready-001",
            "confirmed": True,
        },
    )
    assert ready.status_code == 200
    ready_item = ready.json()["data"]["items"][0]
    delivered = postgres_client.post(
        f"/api/v1/orders/{first.json()['data']['id']}/items/{ready_item['id']}/deliver",
        headers=headers,
        json={"expected_version": ready_item["version"]},
    )
    assert delivered.status_code == 200
    session = postgres_client.get(f"/api/v1/table-sessions/{session_id}", headers=headers)
    closed = postgres_client.post(
        f"/api/v1/table-sessions/{session_id}/close",
        headers=headers,
        json={"expected_version": session.json()["data"]["version"]},
    )
    assert closed.status_code == 200
    report_date = datetime.now(UTC).date().isoformat()
    assert (
        postgres_client.get(
            f"/api/v1/analytics/checks?report_date={report_date}", headers=headers
        ).status_code
        == 200
    )
