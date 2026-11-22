from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from pdv.config import settings
from pdv.db import get_db
from pdv.main import app
from pdv.models import Base, KitchenStation, Restaurant, Role, User
from pdv.security import ROLE_PRESETS, hash_password


@pytest.fixture()
def client(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient]:
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    engine = create_engine(
        f"sqlite:///{tmp_path / 'pdv-test.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    restaurant = Restaurant(name="Teste", timezone="America/Fortaleza")
    db.add(restaurant)
    db.flush()
    station = KitchenStation(restaurant_id=restaurant.id, code="COZINHA", name="Cozinha")
    db.add(station)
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
            username="admin",
            display_name="Administrador",
            password_hash=hash_password("senha-segura"),
        )
    )
    db.commit()
    db.close()

    def override_db() -> Generator[Session]:
        request_db = factory()
        try:
            yield request_db
        finally:
            request_db.close()

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def login(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "senha-segura"}
    )
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["data"]["csrf_token"]}


def login_as(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["data"]["csrf_token"]}


def test_order_flow_is_idempotent_and_server_priced(client: TestClient) -> None:
    headers = login(client)
    group = client.post("/api/v1/product-groups", headers=headers, json={"name": "Pratos"})
    assert group.status_code == 201
    station = client.get("/api/v1/stations", headers=headers).json()["data"][0]
    product = client.post(
        "/api/v1/products",
        headers=headers,
        json={
            "name": "Prato feito",
            "price_cents": 2590,
            "group_id": group.json()["data"]["id"],
            "station_id": station["id"],
            "option_groups": [],
        },
    )
    assert product.status_code == 201
    assert client.get(
        f"/api/v1/products?available_only=true&group_id={group.json()['data']['id']}",
        headers=headers,
    ).json()["data"][0]["id"] == product.json()["data"]["id"]
    assert client.get("/api/v1/products?group_id=grp_ausente", headers=headers).status_code == 422
    table = client.post("/api/v1/tables", headers=headers, json={"label": "12"})
    assert table.status_code == 201
    opened = client.post(f"/api/v1/tables/{table.json()['data']['id']}/sessions", headers=headers)
    assert opened.status_code == 201
    session_id = opened.json()["data"]["session_id"]
    payload = {
        "session_id": session_id,
        "items": [{"product_id": product.json()["data"]["id"], "quantity": 2, "options": []}],
    }
    order_headers = {**headers, "Idempotency-Key": "order-intention-001"}
    first = client.post("/api/v1/orders", headers=order_headers, json=payload)
    second = client.post("/api/v1/orders", headers=order_headers, json=payload)
    assert first.status_code == second.status_code == 201
    assert first.json()["data"]["id"] == second.json()["data"]["id"]
    assert first.json()["data"]["total_cents"] == 5180
    assert first.json()["data"]["status"] == "PREPARING"
    listed_tables = client.get("/api/v1/tables", headers=headers).json()["data"]
    open_table = next(item for item in listed_tables if item["id"] == table.json()["data"]["id"])
    assert open_table["open_session"]["consumption_total_cents"] == 5180
    report_date = datetime.now(UTC).date().isoformat()
    report = client.get(
        f"/api/v1/analytics/overview?report_date={report_date}", headers=headers
    )
    assert report.status_code == 200
    assert report.json()["data"]["report_date"] == report_date
    assert report.json()["data"]["orders_registered"] == 1
    assert (
        client.post(
            f"/api/v1/tables/{table.json()['data']['id']}/sessions", headers=headers
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/v1/orders", headers=headers, json={**payload, "unit_price": 1}
        ).status_code
        == 422
    )

    ticket = client.get("/api/v1/kitchen/tickets", headers=headers).json()["data"][0]
    assert ticket["state"] == "PREPARING"
    assert ticket["started_at"] is not None
    item = ticket["items"][0]
    assert item["status"] == "PREPARING"
    assert item["preparing_at"] is not None
    ready = client.post(
        f"/api/v1/kitchen/tickets/{ticket['id']}/items/{item['id']}/ready",
        headers=headers,
        json={
            "expected_version": item["version"],
            "command_id": "ready-command-001",
            "confirmed": True,
        },
    )
    assert ready.status_code == 200
    item = ready.json()["data"]["items"][0]
    notifications = client.get("/api/v1/notifications?unread_only=true", headers=headers)
    assert notifications.status_code == 200
    assert notifications.json()["data"][0]["table_label"] == "12"
    delivered = client.post(
        f"/api/v1/orders/{first.json()['data']['id']}/items/{item['id']}/deliver",
        headers=headers,
        json={"expected_version": item["version"]},
    )
    assert delivered.status_code == 200
    assert delivered.json()["data"]["status"] == "DELIVERED"
    current_session = client.get(
        f"/api/v1/table-sessions/{session_id}", headers=headers
    ).json()["data"]
    closed = client.post(
        f"/api/v1/table-sessions/{session_id}/close",
        headers=headers,
        json={"expected_version": current_session["version"]},
    )
    assert closed.status_code == 200
    assert closed.json()["data"]["state"] == "CLOSED"


def test_mutations_require_csrf(client: TestClient) -> None:
    login(client)
    response = client.post("/api/v1/tables", json={"label": "sem-csrf"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CSRF_INVALID"


def test_table_total_accumulates_all_open_session_orders(client: TestClient) -> None:
    headers = login(client)
    group = client.post("/api/v1/product-groups", headers=headers, json={"name": "Lanches"})
    station = client.get("/api/v1/stations", headers=headers).json()["data"][0]
    product = client.post(
        "/api/v1/products",
        headers=headers,
        json={
            "name": "Sanduíche",
            "price_cents": 1000,
            "group_id": group.json()["data"]["id"],
            "station_id": station["id"],
            "option_groups": [],
        },
    ).json()["data"]
    table = client.post("/api/v1/tables", headers=headers, json={"label": "30"}).json()["data"]
    session = client.post(f"/api/v1/tables/{table['id']}/sessions", headers=headers).json()["data"]
    for key, quantity in (("table-total-order-1", 2), ("table-total-order-2", 3)):
        response = client.post(
            "/api/v1/orders",
            headers={**headers, "Idempotency-Key": key},
            json={
                "session_id": session["session_id"],
                "items": [{"product_id": product["id"], "quantity": quantity, "options": []}],
            },
        )
        assert response.status_code == 201
    listed_tables = client.get("/api/v1/tables", headers=headers).json()["data"]
    listed_table = next(item for item in listed_tables if item["id"] == table["id"])
    assert listed_table["open_session"]["consumption_total_cents"] == 5000


def test_default_local_origin_with_port_is_allowed(client: TestClient) -> None:
    headers = {**login(client), "Origin": "http://127.0.0.1:8080"}
    response = client.post("/api/v1/tables", headers=headers, json={"label": "origem-local"})
    assert response.status_code == 201


def test_untrusted_origin_is_rejected_even_with_csrf(client: TestClient) -> None:
    headers = {**login(client), "Origin": "https://attacker.invalid"}
    response = client.post("/api/v1/tables", headers=headers, json={"label": "origem-externa"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ORIGIN_FORBIDDEN"


def test_login_rate_limit_is_persisted(client: TestClient) -> None:
    for _ in range(5):
        response = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "senha-incorreta"},
        )
        assert response.status_code == 401
    blocked = client.post(
        "/api/v1/auth/login",
        json={"username": "admin", "password": "senha-incorreta"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "LOGIN_RATE_LIMITED"


def test_user_reset_deactivation_and_soft_delete_revoke_access(client: TestClient) -> None:
    headers = login(client)
    role = client.get("/api/v1/roles", headers=headers).json()["data"][0]
    created = client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "username": "operador",
            "display_name": "Operador",
            "password": "senha-inicial",
            "role_id": role["id"],
        },
    )
    assert created.status_code == 201
    user_id = created.json()["data"]["id"]
    reset = client.post(
        f"/api/v1/users/{user_id}/password-reset",
        headers=headers,
        json={"password": "senha-nova-segura"},
    )
    assert reset.status_code == 200
    assert reset.json()["data"]["credential_version"] == 2
    deactivated = client.patch(
        f"/api/v1/users/{user_id}", headers=headers, json={"active": False}
    )
    assert deactivated.status_code == 200
    assert not deactivated.json()["data"]["active"]
    deleted = client.delete(f"/api/v1/users/{user_id}", headers=headers)
    assert deleted.status_code == 204
    users = client.get("/api/v1/users", headers=headers).json()["data"]
    assert user_id not in {user["id"] for user in users}


def test_waiter_can_close_its_own_table_session(client: TestClient) -> None:
    admin_headers = login(client)
    roles = client.get("/api/v1/roles", headers=admin_headers).json()["data"]
    waiter_role = next(role for role in roles if role["code"] == "waiter")
    manager_role = next(role for role in roles if role["code"] == "manager")
    assert "tables:close" in waiter_role["permissions"]
    assert "tables:close" in manager_role["permissions"]
    created = client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "username": "garcom",
            "display_name": "Garçom",
            "password": "senha-garcom",
            "role_id": waiter_role["id"],
        },
    )
    assert created.status_code == 201
    table = client.post("/api/v1/tables", headers=admin_headers, json={"label": "20"})
    assert table.status_code == 201
    other_table = client.post("/api/v1/tables", headers=admin_headers, json={"label": "21"})
    assert other_table.status_code == 201
    other_session = client.post(
        f"/api/v1/tables/{other_table.json()['data']['id']}/sessions", headers=admin_headers
    )
    assert other_session.status_code == 201
    client.post("/api/v1/auth/logout", headers=admin_headers)
    waiter_headers = login_as(client, "garcom", "senha-garcom")
    opened = client.post(
        f"/api/v1/tables/{table.json()['data']['id']}/sessions", headers=waiter_headers
    )
    assert opened.status_code == 201
    session_id = opened.json()["data"]["session_id"]
    table_session = client.get(
        f"/api/v1/table-sessions/{session_id}", headers=waiter_headers
    ).json()["data"]
    closed = client.post(
        f"/api/v1/table-sessions/{session_id}/close",
        headers=waiter_headers,
        json={"expected_version": table_session["version"]},
    )
    assert closed.status_code == 200
    assert closed.json()["data"]["state"] == "CLOSED"
    viewed_other_table = client.get(
        f"/api/v1/table-sessions/{other_session.json()['data']['session_id']}",
        headers=waiter_headers,
    )
    assert viewed_other_table.status_code == 200


def test_product_image_edit_and_soft_delete(client: TestClient) -> None:
    headers = login(client)
    group = client.post("/api/v1/product-groups", headers=headers, json={"name": "Bebidas"})
    assert group.status_code == 201
    station = client.get("/api/v1/stations", headers=headers).json()["data"][0]
    created = client.post(
        "/api/v1/products",
        headers=headers,
        json={
            "name": "Suco de laranja",
            "price_cents": 1200,
            "group_id": group.json()["data"]["id"],
            "station_id": station["id"],
            "option_groups": [],
        },
    )
    assert created.status_code == 201
    product = created.json()["data"]
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    uploaded = client.put(
        f"/api/v1/products/{product['id']}/image",
        headers=headers,
        data={"expected_version": str(product["version"])},
        files={"image": ("suco.png", png, "image/png")},
    )
    assert uploaded.status_code == 200
    product = uploaded.json()["data"]
    assert product["image_url"]
    image = client.get(product["image_url"], headers=headers)
    assert image.status_code == 200
    assert image.content == png
    assert image.headers["content-type"] == "image/png"

    updated = client.patch(
        f"/api/v1/products/{product['id']}",
        headers=headers,
        json={
            "name": "Suco de laranja natural",
            "price_cents": 1350,
            "group_id": product["group_id"],
            "station_id": product["station_id"],
            "availability": "SOLD_OUT",
            "expected_version": product["version"],
        },
    )
    assert updated.status_code == 200
    product = updated.json()["data"]
    assert product["name"] == "Suco de laranja natural"
    assert product["price_cents"] == 1350
    assert product["availability"] == "SOLD_OUT"

    invalid_image = client.put(
        f"/api/v1/products/{product['id']}/image",
        headers=headers,
        data={"expected_version": str(product["version"])},
        files={"image": ("arquivo.txt", b"nao-e-imagem", "text/plain")},
    )
    assert invalid_image.status_code == 422
    assert invalid_image.json()["error"]["code"] == "INVALID_PRODUCT_IMAGE"

    deleted = client.request(
        "DELETE",
        f"/api/v1/products/{product['id']}",
        headers=headers,
        json={"expected_version": product["version"]},
    )
    assert deleted.status_code == 204
    available = client.get("/api/v1/products?available_only=true", headers=headers).json()["data"]
    assert product["id"] not in {item["id"] for item in available}
    assert client.get(product["image_url"], headers=headers).status_code == 404
