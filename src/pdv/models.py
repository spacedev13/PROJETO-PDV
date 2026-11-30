from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import JSON


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


JsonDocument = JSON().with_variant(JSONB, "postgresql")


class Base(DeclarativeBase):
    pass


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("rst"))
    name: Mapped[str] = mapped_column(String(120))
    timezone: Mapped[str] = mapped_column(String(64), default="America/Fortaleza")
    currency: Mapped[str] = mapped_column(String(3), default="BRL")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (UniqueConstraint("restaurant_id", "code", name="uq_role_code"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("rol"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(80))
    permissions: Mapped[list[str]] = mapped_column(JsonDocument, default=list)
    station_id: Mapped[str | None] = mapped_column(ForeignKey("kitchen_stations.id"), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("restaurant_id", "username", name="uq_user_username"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("usr"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    role_id: Mapped[str] = mapped_column(ForeignKey("roles.id", ondelete="RESTRICT"))
    username: Mapped[str] = mapped_column(String(64))
    display_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    credential_version: Mapped[int] = mapped_column(Integer, default=1)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("ses"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    csrf_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    credential_version: Mapped[int] = mapped_column(Integer)


class LoginAttempt(Base):
    __tablename__ = "login_attempts"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("lat"))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class KitchenStation(Base):
    __tablename__ = "kitchen_stations"
    __table_args__ = (UniqueConstraint("restaurant_id", "code", name="uq_station_code"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("stn"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(80))
    target_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Printer(Base):
    __tablename__ = "printers"
    __table_args__ = (UniqueConstraint("restaurant_id", "name", name="uq_printer_name"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("prt"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(80))
    host: Mapped[str] = mapped_column(String(255))
    port: Mapped[int] = mapped_column(Integer, default=9100)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    timeout_ms: Mapped[int] = mapped_column(Integer, default=3000)


class AllowedDevice(Base):
    """Dispositivo explicitamente autorizado a acessar esta instalação pela LAN."""

    __tablename__ = "allowed_devices"
    __table_args__ = (UniqueConstraint("restaurant_id", "ip_address", name="uq_allowed_device_ip"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("dev"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    label: Mapped[str] = mapped_column(String(80))
    ip_address: Mapped[str] = mapped_column(String(45))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class StationPrinter(Base):
    __tablename__ = "station_printers"
    __table_args__ = (
        UniqueConstraint("station_id", "printer_id", "kind", name="uq_station_printer"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("spr"))
    station_id: Mapped[str] = mapped_column(ForeignKey("kitchen_stations.id", ondelete="RESTRICT"))
    printer_id: Mapped[str] = mapped_column(ForeignKey("printers.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(20), default="TICKET")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class ProductGroup(Base):
    __tablename__ = "product_groups"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("grp"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("product_groups.id", ondelete="RESTRICT")
    )
    name: Mapped[str] = mapped_column(String(100))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


Index(
    "uq_root_group_name",
    ProductGroup.restaurant_id,
    ProductGroup.name,
    unique=True,
    sqlite_where=ProductGroup.parent_id.is_(None),
    postgresql_where=ProductGroup.parent_id.is_(None),
)
Index(
    "uq_child_group_name",
    ProductGroup.restaurant_id,
    ProductGroup.parent_id,
    ProductGroup.name,
    unique=True,
    sqlite_where=ProductGroup.parent_id.is_not(None),
    postgresql_where=ProductGroup.parent_id.is_not(None),
)


class OptionGroup(Base):
    __tablename__ = "option_groups"
    __table_args__ = (UniqueConstraint("restaurant_id", "name", name="uq_option_group_name"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("opg"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(80))
    min_select: Mapped[int] = mapped_column(Integer, default=0)
    max_select: Mapped[int] = mapped_column(Integer, default=1)
    allow_quantity: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class ProductOption(Base):
    __tablename__ = "product_options"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("opt"))
    option_group_id: Mapped[str] = mapped_column(
        ForeignKey("option_groups.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(80))
    price_delta_cents: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("prd"))
    restaurant_id: Mapped[str] = mapped_column(
        ForeignKey("restaurants.id", ondelete="RESTRICT"), index=True
    )
    group_id: Mapped[str] = mapped_column(ForeignKey("product_groups.id", ondelete="RESTRICT"))
    station_id: Mapped[str] = mapped_column(ForeignKey("kitchen_stations.id", ondelete="RESTRICT"))
    # Rota opcional por item. Quando ausente, usa as rotas ativas do setor.
    printer_id: Mapped[str | None] = mapped_column(
        ForeignKey("printers.id", ondelete="RESTRICT"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(500))
    image_path: Mapped[str | None] = mapped_column(String(255))
    price_cents: Mapped[int] = mapped_column(Integer)
    availability: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    unavailable_reason: Mapped[str | None] = mapped_column(String(160))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    # Dados fiscais são opcionais enquanto o módulo NFC-e está desativado.
    # A ativação valida a existência desses snapshots para cada item vendido.
    ncm: Mapped[str | None] = mapped_column(String(8), nullable=True)
    cfop: Mapped[str | None] = mapped_column(String(4), nullable=True)
    cst_csosn: Mapped[str | None] = mapped_column(String(3), nullable=True)
    fiscal_origin: Mapped[str] = mapped_column(String(1), default="0")
    fiscal_unit: Mapped[str] = mapped_column(String(6), default="UN")
    cest: Mapped[str | None] = mapped_column(String(7), nullable=True)


Index(
    "ix_product_catalog",
    Product.restaurant_id,
    Product.group_id,
    Product.availability,
    Product.sort_order,
)


class ProductOptionGroup(Base):
    __tablename__ = "product_option_groups"
    __table_args__ = (
        UniqueConstraint("product_id", "option_group_id", name="uq_product_option_group"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("pog"))
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"))
    option_group_id: Mapped[str] = mapped_column(
        ForeignKey("option_groups.id", ondelete="RESTRICT")
    )
    min_override: Mapped[int | None] = mapped_column(Integer)
    max_override: Mapped[int | None] = mapped_column(Integer)


class DiningTable(Base):
    __tablename__ = "dining_tables"
    __table_args__ = (UniqueConstraint("restaurant_id", "label", name="uq_table_label"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("tbl"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    label: Mapped[str] = mapped_column(String(30))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Mesas criadas no momento do atendimento deixam de aparecer ao fechar o check.
    # A entidade permanece para preservar o histórico do atendimento.
    is_dynamic: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)


class TableSession(Base):
    __tablename__ = "table_sessions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("tsn"))
    restaurant_id: Mapped[str] = mapped_column(
        ForeignKey("restaurants.id", ondelete="RESTRICT"), index=True
    )
    table_id: Mapped[str] = mapped_column(ForeignKey("dining_tables.id", ondelete="RESTRICT"))
    state: Mapped[str] = mapped_column(String(12), default="OPEN")
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    opened_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    closed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    version: Mapped[int] = mapped_column(Integer, default=1)


Index(
    "ux_open_session_per_table",
    TableSession.table_id,
    unique=True,
    sqlite_where=TableSession.state == "OPEN",
    postgresql_where=TableSession.state == "OPEN",
)


class TableAssignment(Base):
    __tablename__ = "table_assignments"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("asn"))
    session_id: Mapped[str] = mapped_column(ForeignKey("table_sessions.id", ondelete="RESTRICT"))
    waiter_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assigned_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    reason: Mapped[str | None] = mapped_column(String(300))


Index(
    "ux_active_assignment",
    TableAssignment.session_id,
    unique=True,
    sqlite_where=TableAssignment.ended_at.is_(None),
    postgresql_where=TableAssignment.ended_at.is_(None),
)


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("ord"))
    restaurant_id: Mapped[str] = mapped_column(
        ForeignKey("restaurants.id", ondelete="RESTRICT"), index=True
    )
    session_id: Mapped[str] = mapped_column(
        ForeignKey("table_sessions.id", ondelete="RESTRICT"), index=True
    )
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(16), default="RECEIVED")
    total_cents: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("itm"))
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"), index=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"))
    product_name_snapshot: Mapped[str] = mapped_column(String(120))
    group_name_snapshot: Mapped[str] = mapped_column(String(100))
    # Fiscal attributes must be frozen with the sale.  Catalog changes cannot
    # silently alter the tax identity of a historical check.
    fiscal_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JsonDocument, default=dict)
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_cents: Mapped[int] = mapped_column(Integer)
    options_total_cents: Mapped[int] = mapped_column(Integer, default=0)
    line_total_cents: Mapped[int] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(500))
    station_id: Mapped[str] = mapped_column(
        ForeignKey("kitchen_stations.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="RECEIVED")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    preparing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)


class OrderItemOption(Base):
    __tablename__ = "order_item_options"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("iop"))
    item_id: Mapped[str] = mapped_column(
        ForeignKey("order_items.id", ondelete="RESTRICT"), index=True
    )
    option_id: Mapped[str | None] = mapped_column(
        ForeignKey("product_options.id", ondelete="RESTRICT")
    )
    group_name_snapshot: Mapped[str] = mapped_column(String(80))
    option_name_snapshot: Mapped[str] = mapped_column(String(80))
    quantity: Mapped[int] = mapped_column(Integer)
    price_delta_cents: Mapped[int] = mapped_column(Integer)
    total_delta_cents: Mapped[int] = mapped_column(Integer)


class OrderEvent(Base):
    __tablename__ = "order_events"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("oev"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"), index=True)
    item_id: Mapped[str | None] = mapped_column(ForeignKey("order_items.id", ondelete="RESTRICT"))
    ticket_id: Mapped[str | None] = mapped_column(
        ForeignKey("kitchen_tickets.id", ondelete="RESTRICT")
    )
    event_type: Mapped[str] = mapped_column(String(80))
    old_state: Mapped[str | None] = mapped_column(String(16))
    new_state: Mapped[str | None] = mapped_column(String(16))
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JsonDocument, default=dict)
    command_id: Mapped[str | None] = mapped_column(String(100), unique=True)


class OrderIdempotencyKey(Base):
    __tablename__ = "order_idempotency_keys"
    __table_args__ = (
        UniqueConstraint(
            "restaurant_id", "actor_id", "operation", "key", name="uq_order_idempotency"
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("idem"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    actor_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    operation: Mapped[str] = mapped_column(String(40), default="create_order")
    key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[str | None] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"))
    http_status: Mapped[int] = mapped_column(Integer)
    response_json: Mapped[dict[str, Any]] = mapped_column(JsonDocument)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class KitchenTicket(Base):
    __tablename__ = "kitchen_tickets"
    __table_args__ = (UniqueConstraint("order_id", "station_id", name="uq_ticket_per_station"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("tkt"))
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"), index=True)
    station_id: Mapped[str] = mapped_column(
        ForeignKey("kitchen_stations.id", ondelete="RESTRICT"), index=True
    )
    state: Mapped[str] = mapped_column(String(16), default="RECEIVED")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)


class KitchenTicketItem(Base):
    __tablename__ = "kitchen_ticket_items"
    __table_args__ = (
        UniqueConstraint("ticket_id", "order_item_id", name="uq_ticket_item"),
        UniqueConstraint("order_item_id", name="uq_order_item_ticket"),
    )

    ticket_id: Mapped[str] = mapped_column(
        ForeignKey("kitchen_tickets.id", ondelete="RESTRICT"), primary_key=True
    )
    order_item_id: Mapped[str] = mapped_column(
        ForeignKey("order_items.id", ondelete="RESTRICT"), primary_key=True
    )


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("ntf"))
    recipient_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"))
    item_id: Mapped[str | None] = mapped_column(ForeignKey("order_items.id", ondelete="RESTRICT"))
    type: Mapped[str] = mapped_column(String(50))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JsonDocument)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)


class OutboxEvent(Base):
    __tablename__ = "outbox_events"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("evt"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    event_type: Mapped[str] = mapped_column(String(80))
    aggregate_type: Mapped[str] = mapped_column(String(40))
    aggregate_id: Mapped[str] = mapped_column(String(40))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JsonDocument)
    status: Mapped[str] = mapped_column(String(12), default="PENDING", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    lease_owner: Mapped[str | None] = mapped_column(String(80))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)


class PrintJob(Base):
    __tablename__ = "print_jobs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("prj"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    ticket_id: Mapped[str | None] = mapped_column(
        ForeignKey("kitchen_tickets.id", ondelete="RESTRICT")
    )
    printer_id: Mapped[str] = mapped_column(ForeignKey("printers.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(30), default="TICKET")
    status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    payload_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JsonDocument)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    original_job_id: Mapped[str | None] = mapped_column(
        ForeignKey("print_jobs.id", ondelete="RESTRICT")
    )
    reprint_reason: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)


class BackupRecord(Base):
    __tablename__ = "backup_records"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("bkp"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    database_file: Mapped[str] = mapped_column(String(255))
    manifest_file: Mapped[str] = mapped_column(String(255))
    database_engine: Mapped[str] = mapped_column(String(20), default="sqlite")
    sha256: Mapped[str] = mapped_column(String(64))
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FiscalSettings(Base):
    """Configuração não sigilosa da NFC-e por instalação.

    Certificado A1, senha, CSC e CSRT nunca são persistidos nesta tabela: eles
    devem ser injetados no processo por armazenamento de segredo/ACL.
    """

    __tablename__ = "fiscal_settings"
    __table_args__ = (UniqueConstraint("restaurant_id", name="uq_fiscal_settings_restaurant"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("fsc"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    environment: Mapped[str] = mapped_column(String(20), default="HOMOLOGACAO")
    state_code: Mapped[str] = mapped_column(String(2), default="CE")
    cnpj: Mapped[str | None] = mapped_column(String(14), nullable=True)
    state_registration: Mapped[str | None] = mapped_column(String(20), nullable=True)
    legal_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    trade_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    municipality_code: Mapped[str | None] = mapped_column(String(7), nullable=True)
    address_json: Mapped[dict[str, Any]] = mapped_column(JsonDocument, default=dict)
    tax_regime: Mapped[str | None] = mapped_column(String(4), nullable=True)
    series: Mapped[int] = mapped_column(Integer, default=1)
    next_number: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class FiscalDocument(Base):
    """Trilha fiscal imutável para uma NFC-e e seus eventos."""

    __tablename__ = "fiscal_documents"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "series", "number", name="uq_nfce_series_number"),
        UniqueConstraint("session_id", name="uq_nfce_session"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("nfc"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    session_id: Mapped[str] = mapped_column(ForeignKey("table_sessions.id", ondelete="RESTRICT"))
    environment: Mapped[str] = mapped_column(String(20))
    series: Mapped[int] = mapped_column(Integer)
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), default="DRAFT", index=True)
    total_cents: Mapped[int] = mapped_column(Integer)
    access_key: Mapped[str | None] = mapped_column(String(44), unique=True, nullable=True)
    authorization_protocol: Mapped[str | None] = mapped_column(String(30), nullable=True)
    xml_unsigned: Mapped[str] = mapped_column(Text)
    xml_authorized: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cancellation_protocol: Mapped[str | None] = mapped_column(String(30), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("aud"))
    restaurant_id: Mapped[str] = mapped_column(
        ForeignKey("restaurants.id", ondelete="RESTRICT"), index=True
    )
    actor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    action: Mapped[str] = mapped_column(String(100))
    target_type: Mapped[str] = mapped_column(String(40))
    target_id: Mapped[str] = mapped_column(String(40))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    result: Mapped[str] = mapped_column(String(20), default="SUCCESS")
    reason: Mapped[str | None] = mapped_column(String(300))
    request_id: Mapped[str] = mapped_column(String(50))
    safe_diff_json: Mapped[dict[str, Any]] = mapped_column(JsonDocument, default=dict)
