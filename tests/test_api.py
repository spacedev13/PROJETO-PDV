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
from pdv.network import device_allowed, forwarded_client_ip
from pdv.security import ROLE_PRESETS, hash_password


@pytest.fixture()
def client(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient]:
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    engine = create_engine(
        f"sqlite:///{tmp_path / 'pdv-test.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'pdv-test.db'}")
    monkeypatch.setattr("pdv.network.SessionLocal", factory)
    monkeypatch.setattr("pdv.main.SessionLocal", factory)
    monkeypatch.setattr("pdv.api.internet_available", lambda: True)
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
    assert (
        client.get(
            f"/api/v1/products?available_only=true&group_id={group.json()['data']['id']}",
            headers=headers,
        ).json()["data"][0]["id"]
        == product.json()["data"]["id"]
    )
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
    report = client.get(f"/api/v1/analytics/overview?report_date={report_date}", headers=headers)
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
    current_session = client.get(f"/api/v1/table-sessions/{session_id}", headers=headers).json()[
        "data"
    ]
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


def test_private_lan_origin_with_port_is_allowed(client: TestClient) -> None:
    headers = {**login(client), "Origin": "http://192.168.1.24:8080"}
    response = client.post("/api/v1/tables", headers=headers, json={"label": "origem-lan"})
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
    deactivated = client.patch(f"/api/v1/users/{user_id}", headers=headers, json={"active": False})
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


def test_dynamic_check_leader_cancellation_and_history(client: TestClient) -> None:
    admin_headers = login(client)
    roles = client.get("/api/v1/roles", headers=admin_headers).json()["data"]
    leader_role = next(role for role in roles if role["code"] == "waiter_leader")
    waiter_role = next(role for role in roles if role["code"] == "waiter")
    manager_role = next(role for role in roles if role["code"] == "manager")
    kitchen_role = next(role for role in roles if role["code"] == "kitchen")
    assert leader_role["name"] == "Garçom Líder"
    assert set(waiter_role["permissions"]).issubset(leader_role["permissions"])
    assert "products:read" in waiter_role["permissions"]
    assert "products:read" in leader_role["permissions"]
    assert "products:read" in kitchen_role["permissions"]
    assert "orders:cancel" in leader_role["permissions"]
    created_user = client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "username": "lider",
            "display_name": "Garçom Líder",
            "password": "senha-lider-segura",
            "role_id": leader_role["id"],
        },
    )
    assert created_user.status_code == 201
    waiter = client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "username": "garcom-origem",
            "display_name": "Garçom de Origem",
            "password": "senha-garcom-segura",
            "role_id": waiter_role["id"],
        },
    )
    assert waiter.status_code == 201
    manager = client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "username": "gerente",
            "display_name": "Gerente",
            "password": "senha-gerente-segura",
            "role_id": manager_role["id"],
        },
    )
    assert manager.status_code == 201
    group = client.post("/api/v1/product-groups", headers=admin_headers, json={"name": "Teste"})
    station = client.get("/api/v1/stations", headers=admin_headers).json()["data"][0]
    product = client.post(
        "/api/v1/products",
        headers=admin_headers,
        json={
            "name": "Item cancelável",
            "price_cents": 1250,
            "group_id": group.json()["data"]["id"],
            "station_id": station["id"],
            "option_groups": [],
        },
    ).json()["data"]
    client.post("/api/v1/auth/logout", headers=admin_headers)
    waiter_headers = login_as(client, "garcom-origem", "senha-garcom-segura")
    check = client.post("/api/v1/checks", headers=waiter_headers, json={"table_label": "Varanda 1"})
    assert check.status_code == 201
    check_data = check.json()["data"]
    assert check_data["check_id"] == check_data["session_id"]
    assert (
        client.get("/api/v1/checks/active", headers=waiter_headers).json()["data"][0][
            "open_session"
        ]["check_id"]
        == check_data["check_id"]
    )
    assert client.get("/api/v1/printers/selectable", headers=waiter_headers).status_code == 200
    order = client.post(
        "/api/v1/orders",
        headers={**waiter_headers, "Idempotency-Key": "leader-cancel-order-001"},
        json={
            "session_id": check_data["session_id"],
            "items": [{"product_id": product["id"], "quantity": 1, "options": []}],
        },
    )
    assert order.status_code == 201
    item = order.json()["data"]["items"][0]
    client.post("/api/v1/auth/logout", headers=waiter_headers)
    manager_headers = login_as(client, "gerente", "senha-gerente-segura")
    forbidden = client.post(
        f"/api/v1/orders/{order.json()['data']['id']}/items/{item['id']}/cancel",
        headers=manager_headers,
        json={"expected_version": item["version"], "reason": "Sem autorização"},
    )
    assert forbidden.status_code == 403
    client.post("/api/v1/auth/logout", headers=manager_headers)
    leader_headers = login_as(client, "lider", "senha-lider-segura")
    cancelled = client.post(
        f"/api/v1/orders/{order.json()['data']['id']}/items/{item['id']}/cancel",
        headers=leader_headers,
        json={"expected_version": item["version"], "reason": "Pedido informado errado"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["data"]["total_cents"] == 0
    assert cancelled.json()["data"]["items"][0]["status_label"] == "Cancelado"
    client.post("/api/v1/auth/logout", headers=leader_headers)
    admin_headers = login(client)
    ticket = client.get("/api/v1/kitchen/tickets", headers=admin_headers).json()["data"][0]
    assert ticket["state"] == "CANCELLED"
    report_date = datetime.now(UTC).date().isoformat()
    history = client.get(
        f"/api/v1/analytics/checks?report_date={report_date}", headers=admin_headers
    )
    assert history.status_code == 200
    assert history.json()["data"][0]["check_id"] == check_data["check_id"]
    detail = client.get(f"/api/v1/analytics/checks/{check_data['check_id']}", headers=admin_headers)
    assert detail.status_code == 200
    assert any(event["type"] == "order.cancelled" for event in detail.json()["data"]["events"])
    session = client.get(
        f"/api/v1/table-sessions/{check_data['session_id']}", headers=admin_headers
    ).json()["data"]
    closed = client.post(
        f"/api/v1/table-sessions/{check_data['session_id']}/close",
        headers=admin_headers,
        json={"expected_version": session["version"]},
    )
    assert closed.status_code == 200
    assert client.get("/api/v1/checks/active", headers=admin_headers).json()["data"] == []


def test_printers_are_admin_only_and_accept_local_ip(client: TestClient) -> None:
    admin_headers = login(client)
    roles = client.get("/api/v1/roles", headers=admin_headers).json()["data"]
    leader_role = next(role for role in roles if role["code"] == "waiter_leader")
    client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "username": "lider2",
            "display_name": "Líder Dois",
            "password": "senha-lider-segura",
            "role_id": leader_role["id"],
        },
    )
    client.post("/api/v1/auth/logout", headers=admin_headers)
    leader_headers = login_as(client, "lider2", "senha-lider-segura")
    assert client.get("/api/v1/printers", headers=leader_headers).status_code == 403
    assert (
        client.post(
            "/api/v1/printers",
            headers=leader_headers,
            json={"name": "Cozinha", "host": "192.168.1.50"},
        ).status_code
        == 403
    )
    client.post("/api/v1/auth/logout", headers=leader_headers)
    admin_headers = login(client)
    created = client.post(
        "/api/v1/printers",
        headers=admin_headers,
        json={"name": "Cozinha", "host": "192.168.1.50", "port": 9100},
    )
    assert created.status_code == 201
    rejected = client.post(
        "/api/v1/printers",
        headers=admin_headers,
        json={"name": "Externa", "host": "8.8.8.8", "port": 9100},
    )
    assert rejected.status_code == 422


def test_product_printer_device_backup_and_productivity(client: TestClient) -> None:
    headers = login(client)
    with client.websocket_connect("/api/v1/stream") as websocket:
        assert websocket.receive_json()["type"] == "connected"
        websocket.send_json({"type": "ping"})
        assert websocket.receive_json()["type"] == "pong"
    printer = client.post(
        "/api/v1/printers",
        headers=headers,
        json={"name": "Bar", "host": "192.168.1.60", "port": 9100},
    )
    assert printer.status_code == 201
    selectable = client.get("/api/v1/printers/selectable", headers=headers)
    assert selectable.status_code == 200
    assert selectable.json()["data"] == [{"id": printer.json()["data"]["id"], "name": "Bar"}]
    group = client.post("/api/v1/product-groups", headers=headers, json={"name": "Bebidas"})
    station = client.get("/api/v1/stations", headers=headers).json()["data"][0]
    product = client.post(
        "/api/v1/products",
        headers=headers,
        json={
            "name": "Refrigerante",
            "price_cents": 800,
            "group_id": group.json()["data"]["id"],
            "station_id": station["id"],
            "printer_id": printer.json()["data"]["id"],
            "option_groups": [],
        },
    )
    assert product.status_code == 201
    assert product.json()["data"]["printer_name"] == "Bar"
    check = client.post("/api/v1/checks", headers=headers, json={"table_label": "Bar 01"})
    assert check.status_code == 201
    order = client.post(
        "/api/v1/orders",
        headers={**headers, "Idempotency-Key": "product-printer-order-001"},
        json={
            "session_id": check.json()["data"]["session_id"],
            "items": [{"product_id": product.json()["data"]["id"], "quantity": 1, "options": []}],
        },
    )
    assert order.status_code == 201
    jobs = client.get("/api/v1/print-jobs", headers=headers).json()["data"]
    assert any(job["ticket_id"] for job in jobs)

    device = client.post(
        "/api/v1/devices",
        headers=headers,
        json={"label": "Tablet salão", "ip_address": "192.168.1.24"},
    )
    assert device.status_code == 201
    assert device_allowed("192.168.1.24")
    disabled = client.patch(f"/api/v1/devices/{device.json()['data']['id']}", headers=headers)
    assert disabled.status_code == 200
    assert not device_allowed("192.168.1.24")

    backup = client.post("/api/v1/backups", headers=headers, json={})
    assert backup.status_code == 201
    verified = client.post(f"/api/v1/backups/{backup.json()['data']['id']}/verify", headers=headers)
    assert verified.status_code == 200

    report = client.get("/api/v1/analytics/productivity", headers=headers)
    assert report.status_code == 200
    assert report.json()["data"]["product_mix"][0]["product_name"] == "Refrigerante"


def test_connectivity_stations_and_permission_change(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = login(client)
    monkeypatch.setattr("pdv.api.internet_available", lambda: False)
    connectivity = client.get("/api/v1/system/connectivity", headers=headers)
    assert connectivity.status_code == 200
    assert connectivity.json()["data"] == {"server_online": True, "internet_online": False}

    table = client.post("/api/v1/tables", headers=headers, json={"label": "Sem internet"})
    assert table.status_code == 201
    opened = client.post(f"/api/v1/tables/{table.json()['data']['id']}/sessions", headers=headers)
    assert opened.status_code == 201
    blocked_close = client.post(
        f"/api/v1/table-sessions/{opened.json()['data']['session_id']}/close",
        headers=headers,
        json={"expected_version": 1},
    )
    assert blocked_close.status_code == 409
    assert blocked_close.json()["error"]["code"] == "INTERNET_REQUIRED"

    stations = client.get("/api/v1/stations", headers=headers)
    assert stations.status_code == 200
    assert {station["code"] for station in stations.json()["data"]} >= {"COZINHA", "BAR"}

    roles = client.get("/api/v1/roles", headers=headers).json()["data"]
    waiter = next(role for role in roles if role["code"] == "waiter")
    manager = next(role for role in roles if role["code"] == "manager")
    created = client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "username": "perfil-teste",
            "display_name": "Perfil Teste",
            "password": "senha-perfil-segura",
            "role_id": waiter["id"],
        },
    )
    assert created.status_code == 201
    changed = client.patch(
        f"/api/v1/users/{created.json()['data']['id']}",
        headers=headers,
        json={"role_id": manager["id"]},
    )
    assert changed.status_code == 200
    assert changed.json()["data"]["role"]["code"] == "manager"
    assert changed.json()["data"]["credential_version"] == 2


def test_nfce_readiness_creates_draft_without_enabling_transmission(client: TestClient) -> None:
    headers = login(client)
    initial = client.get("/api/v1/fiscal/settings", headers=headers)
    assert initial.status_code == 200
    assert initial.json()["data"]["enabled"] is False
    configuration = client.put(
        "/api/v1/fiscal/settings",
        headers=headers,
        json={
            "environment": "HOMOLOGACAO",
            "state_code": "CE",
            "cnpj": "12345678000190",
            "state_registration": "060000015",
            "legal_name": "Restaurante Teste LTDA",
            "trade_name": "Restaurante Teste",
            "municipality_code": "2304400",
            "tax_regime": "1",
            "series": 1,
            "next_number": 1,
            "address": {"street": "Rua Teste", "number": "1", "zip_code": "60000000"},
        },
    )
    assert configuration.status_code == 200
    assert configuration.json()["data"]["enabled"] is False
    group = client.post("/api/v1/product-groups", headers=headers, json={"name": "Fiscal"})
    station = client.get("/api/v1/stations", headers=headers).json()["data"][0]
    product = client.post(
        "/api/v1/products",
        headers=headers,
        json={
            "name": "Produto fiscal",
            "price_cents": 1290,
            "group_id": group.json()["data"]["id"],
            "station_id": station["id"],
            "option_groups": [],
            "ncm": "21069090",
            "cfop": "5102",
            "cst_csosn": "102",
        },
    )
    check = client.post("/api/v1/checks", headers=headers, json={"table_label": "Fiscal 01"})
    order = client.post(
        "/api/v1/orders",
        headers={**headers, "Idempotency-Key": "nfce-draft-order-001"},
        json={
            "session_id": check.json()["data"]["session_id"],
            "items": [{"product_id": product.json()["data"]["id"], "quantity": 1, "options": []}],
        },
    )
    assert order.status_code == 201
    draft = client.post(
        f"/api/v1/fiscal/checks/{check.json()['data']['session_id']}/draft", headers=headers
    )
    assert draft.status_code == 201
    assert draft.json()["data"]["status"] == "DRAFT"
    blocked = client.post(
        f"/api/v1/fiscal/documents/{draft.json()['data']['id']}/authorize", headers=headers
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "FISCAL_TRANSMISSION_DISABLED"


def test_forwarded_ip_is_accepted_only_from_a_trusted_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "trusted_proxy_ips", "172.16.0.0/12")
    assert forwarded_client_ip("192.168.1.20", "10.0.0.9") == "192.168.1.20"
    assert forwarded_client_ip("172.18.0.3", "192.168.1.20, 172.18.0.3") == "192.168.1.20"
