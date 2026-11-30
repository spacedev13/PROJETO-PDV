from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, tzinfo
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pdv.models import (
    AuditLog,
    DiningTable,
    KitchenStation,
    KitchenTicket,
    KitchenTicketItem,
    Notification,
    OptionGroup,
    Order,
    OrderEvent,
    OrderIdempotencyKey,
    OrderItem,
    OrderItemOption,
    OutboxEvent,
    Printer,
    PrintJob,
    Product,
    ProductGroup,
    ProductOption,
    ProductOptionGroup,
    Restaurant,
    StationPrinter,
    TableAssignment,
    TableSession,
    User,
    utcnow,
)
from pdv.schemas import CreateOrderCommand
from pdv.security import Principal

STATUS_LABELS = {
    "OPEN": "Em atendimento",
    "CLOSED": "Encerrado",
    "RECEIVED": "Recebido",
    "PREPARING": "Em preparo",
    "READY": "Pronto",
    "DELIVERED": "Entregue",
    "CANCELLED": "Cancelado",
    "PENDING": "Pendente",
    "SENT": "Enviado",
    "FAILED": "Falhou",
    "UNCERTAIN": "Incerto",
}


def status_label(status: str) -> str:
    return STATUS_LABELS.get(status, status)


def restaurant_timezone(db: Session, restaurant_id: str) -> tzinfo:
    restaurant = db.get(Restaurant, restaurant_id)
    try:
        return ZoneInfo(restaurant.timezone if restaurant else "UTC")
    except ZoneInfoNotFoundError:
        return UTC


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class DomainError(Exception):
    def __init__(
        self, status_code: int, code: str, message: str, details: dict[str, Any] | None = None
    ):
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(message)


@contextmanager
def atomic(db: Session) -> Iterator[None]:
    """Serializa comandos de escrita no SQLite sem manter I/O externo na transação."""
    if db.in_transaction():
        db.rollback()
    db.execute(text("BEGIN IMMEDIATE" if db.get_bind().dialect.name == "sqlite" else "BEGIN"))
    try:
        yield
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise DomainError(
            409, "CONCURRENT_WRITE", "A operação conflitou com outra alteração."
        ) from exc
    except Exception:
        db.rollback()
        raise


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return normalized.isoformat().replace("+00:00", "Z")


def audit(
    db: Session,
    principal: Principal | None,
    action: str,
    target_type: str,
    target_id: str,
    request_id: str,
    *,
    reason: str | None = None,
    safe_diff: dict[str, Any] | None = None,
) -> None:
    if principal is None:
        return
    db.add(
        AuditLog(
            restaurant_id=principal.restaurant_id,
            actor_id=principal.user_id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            request_id=request_id,
            reason=reason,
            safe_diff_json=safe_diff or {},
        )
    )


def emit(
    db: Session,
    principal: Principal,
    event_type: str,
    aggregate_type: str,
    aggregate_id: str,
    payload: dict[str, Any],
    dedupe_key: str,
) -> None:
    db.add(
        OutboxEvent(
            restaurant_id=principal.restaurant_id,
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            payload_json=payload,
            dedupe_key=dedupe_key,
        )
    )


def require_permission(principal: Principal, permission: str) -> None:
    if not principal.has(permission):
        raise DomainError(403, "FORBIDDEN", "Você não tem permissão para esta operação.")


def is_manager(principal: Principal) -> bool:
    return principal.has("tables:manage") or principal.has("users:manage")


def active_assignment(db: Session, session_id: str) -> TableAssignment | None:
    return db.scalar(
        select(TableAssignment).where(
            TableAssignment.session_id == session_id, TableAssignment.ended_at.is_(None)
        )
    )


def require_session_scope(
    db: Session, principal: Principal, table_session: TableSession, permission: str
) -> None:
    require_permission(principal, permission)
    if is_manager(principal):
        return
    service_permissions = {
        "tables:view",
        "orders:view",
        "orders:create",
        "orders:deliver",
        "tables:close",
    }
    if permission in service_permissions:
        require_permission(principal, "tables:view")
        return
    assignment = active_assignment(db, table_session.id)
    if assignment is None or assignment.waiter_id != principal.user_id:
        raise DomainError(
            403, "SESSION_SCOPE_DENIED", "A sessão de mesa não está atribuída a você."
        )


def require_station_scope(principal: Principal, station_id: str, permission: str) -> None:
    require_permission(principal, permission)
    if is_manager(principal):
        return
    if principal.station_id != station_id:
        raise DomainError(403, "STATION_SCOPE_DENIED", "Você não tem acesso a este setor.")


def table_payload(db: Session, table: DiningTable) -> dict[str, Any]:
    session = db.scalar(
        select(TableSession).where(TableSession.table_id == table.id, TableSession.state == "OPEN")
    )
    assigned_to = None
    if session:
        assignment = active_assignment(db, session.id)
        if assignment:
            assigned_to = db.get(User, assignment.waiter_id)
    consumption_total_cents = 0
    if session:
        consumption_total_cents = sum(
            db.scalars(
                select(Order.total_cents).where(
                    Order.session_id == session.id,
                    Order.status != "CANCELLED",
                )
            )
        )
    return {
        "id": table.id,
        "label": table.label,
        "active": table.active,
        "sort_order": table.sort_order,
        "version": table.version,
        "open_session": (
            {
                "id": session.id,
                "check_id": session.id,
                "state": session.state,
                "state_label": status_label(session.state),
                "version": session.version,
                "opened_at": iso(session.opened_at),
                "consumption_total_cents": consumption_total_cents,
                "assigned_to": (
                    {"id": assigned_to.id, "display_name": assigned_to.display_name}
                    if assigned_to
                    else None
                ),
            }
            if session
            else None
        ),
    }


def serialize_item(db: Session, item: OrderItem) -> dict[str, Any]:
    options = list(db.scalars(select(OrderItemOption).where(OrderItemOption.item_id == item.id)))
    return {
        "id": item.id,
        "product_id": item.product_id,
        "product_name": item.product_name_snapshot,
        "group_name": item.group_name_snapshot,
        "quantity": item.quantity,
        "unit_price_cents": item.unit_price_cents,
        "options_total_cents": item.options_total_cents,
        "line_total_cents": item.line_total_cents,
        "note": item.note,
        "station_id": item.station_id,
        "status": item.status,
        "status_label": status_label(item.status),
        "version": item.version,
        "received_at": iso(item.received_at),
        "preparing_at": iso(item.preparing_at),
        "ready_at": iso(item.ready_at),
        "delivered_at": iso(item.delivered_at),
        "cancelled_at": iso(item.cancelled_at),
        "options": [
            {
                "id": option.id,
                "option_name": option.option_name_snapshot,
                "group_name": option.group_name_snapshot,
                "quantity": option.quantity,
                "price_delta_cents": option.price_delta_cents,
                "total_delta_cents": option.total_delta_cents,
            }
            for option in options
        ],
    }


def serialize_order(db: Session, order: Order) -> dict[str, Any]:
    items = list(
        db.scalars(
            select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.received_at)
        )
    )
    ticket_ids = list(
        db.scalars(select(KitchenTicket.id).where(KitchenTicket.order_id == order.id))
    )
    return {
        "id": order.id,
        "session_id": order.session_id,
        "check_id": order.session_id,
        "created_by": order.created_by,
        "status": order.status,
        "status_label": status_label(order.status),
        "total_cents": order.total_cents,
        "created_at": iso(order.created_at),
        "version": order.version,
        "items": [serialize_item(db, item) for item in items],
        "ticket_ids": ticket_ids,
    }


def recalculate_ticket(db: Session, ticket: KitchenTicket) -> None:
    items = list(
        db.scalars(
            select(OrderItem)
            .join(KitchenTicketItem, KitchenTicketItem.order_item_id == OrderItem.id)
            .where(KitchenTicketItem.ticket_id == ticket.id)
        )
    )
    states = {item.status for item in items}
    previous = ticket.state
    if states == {"CANCELLED"}:
        ticket.state = "CANCELLED"
    elif states <= {"READY", "DELIVERED", "CANCELLED"}:
        ticket.state = "READY"
        ticket.ready_at = ticket.ready_at or utcnow()
    elif "PREPARING" in states:
        ticket.state = "PREPARING"
        ticket.started_at = ticket.started_at or utcnow()
    else:
        ticket.state = "RECEIVED"
    if ticket.state != previous:
        ticket.version += 1


def recalculate_order(db: Session, order: Order) -> None:
    items = list(db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)))
    active = [item for item in items if item.status != "CANCELLED"]
    previous = order.status
    previous_total = order.total_cents
    order.total_cents = sum(item.line_total_cents for item in active)
    if not active:
        order.status = "CANCELLED"
    elif all(item.status == "DELIVERED" for item in active):
        order.status = "DELIVERED"
    elif all(item.status in {"READY", "DELIVERED"} for item in active):
        order.status = "READY"
    elif any(item.status == "PREPARING" for item in active):
        order.status = "PREPARING"
    else:
        order.status = "RECEIVED"
    if order.status != previous or order.total_cents != previous_total:
        order.version += 1


def open_table_session(
    db: Session, principal: Principal, table_id: str, request_id: str
) -> dict[str, Any]:
    require_permission(principal, "tables:open")
    with atomic(db):
        table = db.get(DiningTable, table_id)
        if table is None or table.restaurant_id != principal.restaurant_id:
            raise DomainError(404, "TABLE_NOT_FOUND", "Mesa não encontrada.")
        if not table.active:
            raise DomainError(409, "TABLE_INACTIVE", "A mesa está inativa.")
        existing = db.scalar(
            select(TableSession).where(
                TableSession.table_id == table.id, TableSession.state == "OPEN"
            )
        )
        if existing:
            raise DomainError(
                409,
                "TABLE_ALREADY_OPEN",
                "A mesa já possui uma sessão aberta.",
                {"session_id": existing.id},
            )
        table_session = TableSession(
            restaurant_id=principal.restaurant_id, table_id=table.id, opened_by=principal.user_id
        )
        db.add(table_session)
        db.flush()
        db.add(
            TableAssignment(
                session_id=table_session.id,
                waiter_id=principal.user_id,
                assigned_by=principal.user_id,
            )
        )
        emit(
            db,
            principal,
            "table.assigned",
            "table_session",
            table_session.id,
            {"table_id": table.id},
            f"assigned:{table_session.id}:1",
        )
        audit(db, principal, "table_session.open", "table_session", table_session.id, request_id)
        return {
            "session_id": table_session.id,
            "check_id": table_session.id,
            "state": "OPEN",
            "state_label": status_label("OPEN"),
            "version": 1,
            "assigned_to": principal.display_name,
        }


def create_check(
    db: Session, principal: Principal, table_label: str, request_id: str
) -> dict[str, Any]:
    """Abre um novo check para uma mesa informada pelo garçom no atendimento."""
    require_permission(principal, "tables:open")
    normalized_label = table_label.strip()
    with atomic(db):
        table = db.scalar(
            select(DiningTable).where(
                DiningTable.restaurant_id == principal.restaurant_id,
                func.lower(DiningTable.label) == normalized_label.lower(),
            )
        )
        if table is None:
            table = DiningTable(
                restaurant_id=principal.restaurant_id,
                label=normalized_label,
                is_dynamic=True,
            )
            db.add(table)
            db.flush()
        elif db.scalar(
            select(TableSession).where(
                TableSession.table_id == table.id, TableSession.state == "OPEN"
            )
        ):
            raise DomainError(409, "TABLE_ALREADY_OPEN", "Esta mesa já possui um check aberto.")
        else:
            table.active = True
            table.is_dynamic = True

        table_session = TableSession(
            restaurant_id=principal.restaurant_id, table_id=table.id, opened_by=principal.user_id
        )
        db.add(table_session)
        db.flush()
        db.add(
            TableAssignment(
                session_id=table_session.id,
                waiter_id=principal.user_id,
                assigned_by=principal.user_id,
            )
        )
        emit(
            db,
            principal,
            "check.opened",
            "table_session",
            table_session.id,
            {"table_id": table.id, "table_label": table.label},
            f"check-opened:{table_session.id}",
        )
        audit(db, principal, "check.open", "table_session", table_session.id, request_id)
        return {
            "session_id": table_session.id,
            "check_id": table_session.id,
            "table_id": table.id,
            "table_label": table.label,
            "state": "OPEN",
            "state_label": status_label("OPEN"),
            "version": table_session.version,
            "assigned_to": principal.display_name,
        }


def transfer_table_session(
    db: Session,
    principal: Principal,
    session_id: str,
    to_user_id: str,
    expected_version: int,
    reason: str,
    request_id: str,
) -> dict[str, Any]:
    require_permission(principal, "tables:transfer")
    with atomic(db):
        table_session = db.get(TableSession, session_id)
        if table_session is None or table_session.restaurant_id != principal.restaurant_id:
            raise DomainError(404, "SESSION_NOT_FOUND", "Sessão não encontrada.")
        if table_session.state != "OPEN":
            raise DomainError(409, "SESSION_CLOSED", "A sessão já foi encerrada.")
        require_session_scope(db, principal, table_session, "tables:transfer")
        if table_session.version != expected_version:
            raise DomainError(
                412,
                "VERSION_MISMATCH",
                "A sessão mudou.",
                {"current_version": table_session.version},
            )
        target = db.get(User, to_user_id)
        if target is None or target.restaurant_id != principal.restaurant_id or not target.active:
            raise DomainError(422, "INVALID_ASSIGNEE", "Responsável de destino inválido.")
        current = active_assignment(db, table_session.id)
        if current:
            current.ended_at = utcnow()
        db.add(
            TableAssignment(
                session_id=table_session.id,
                waiter_id=target.id,
                assigned_by=principal.user_id,
                reason=reason,
            )
        )
        table_session.version += 1
        emit(
            db,
            principal,
            "table.transferred",
            "table_session",
            table_session.id,
            {"to_user_id": target.id},
            f"transfer:{table_session.id}:{table_session.version}",
        )
        audit(
            db,
            principal,
            "table_session.transfer",
            "table_session",
            table_session.id,
            request_id,
            reason=reason,
        )
        return {
            "session_id": table_session.id,
            "assigned_to": {"id": target.id, "display_name": target.display_name},
            "version": table_session.version,
        }


def _request_hash(command: CreateOrderCommand) -> str:
    canonical = json.dumps(
        command.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def create_order(
    db: Session,
    principal: Principal,
    command: CreateOrderCommand,
    idempotency_key: str,
    request_id: str,
) -> tuple[dict[str, Any], int]:
    require_permission(principal, "orders:create")
    request_hash = _request_hash(command)
    with atomic(db):
        if db.get_bind().dialect.name == "postgresql":
            db.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {
                    "key": (
                        f"{principal.restaurant_id}:{principal.user_id}:create_order:{idempotency_key}"
                    )
                },
            )
        prior = db.scalar(
            select(OrderIdempotencyKey).where(
                OrderIdempotencyKey.restaurant_id == principal.restaurant_id,
                OrderIdempotencyKey.actor_id == principal.user_id,
                OrderIdempotencyKey.operation == "create_order",
                OrderIdempotencyKey.key == idempotency_key,
            )
        )
        if prior:
            if prior.request_hash != request_hash:
                raise DomainError(
                    409, "IDEMPOTENCY_KEY_REUSED", "A chave foi usada com outro pedido."
                )
            return prior.response_json, prior.http_status
        table_session = db.get(TableSession, command.session_id)
        if table_session is None or table_session.restaurant_id != principal.restaurant_id:
            raise DomainError(404, "SESSION_NOT_FOUND", "Sessão não encontrada.")
        require_session_scope(db, principal, table_session, "orders:create")
        if table_session.state != "OPEN":
            raise DomainError(409, "SESSION_CLOSED", "A sessão está encerrada.")
        order = Order(
            restaurant_id=principal.restaurant_id,
            session_id=table_session.id,
            created_by=principal.user_id,
            total_cents=0,
        )
        db.add(order)
        db.flush()
        preparation_started_at = utcnow()
        items_by_station: dict[str, list[OrderItem]] = defaultdict(list)
        item_printers: dict[str, str | None] = {}
        for line in command.items:
            product = db.get(Product, line.product_id)
            if (
                product is None
                or product.restaurant_id != principal.restaurant_id
                or not product.active
            ):
                raise DomainError(
                    422,
                    "PRODUCT_UNAVAILABLE",
                    "Produto inválido ou indisponível.",
                    {"product_id": line.product_id},
                )
            if product.availability != "ACTIVE":
                raise DomainError(
                    409,
                    "PRODUCT_UNAVAILABLE",
                    "Produto esgotado ou oculto.",
                    {"product_id": product.id},
                )
            group = db.get(ProductGroup, product.group_id)
            if group is None:
                raise DomainError(409, "PRODUCT_CONFIGURATION_INVALID", "Produto sem grupo válido.")
            link_rows = list(
                db.scalars(
                    select(ProductOptionGroup).where(ProductOptionGroup.product_id == product.id)
                )
            )
            links = {link.option_group_id: link for link in link_rows}
            selected_by_group: dict[str, list[tuple[ProductOption, int]]] = defaultdict(list)
            for selection in line.options:
                option = db.get(ProductOption, selection.option_id)
                if option is None or not option.active:
                    raise DomainError(
                        422, "INVALID_OPTION", "Opção inválida.", {"option_id": selection.option_id}
                    )
                if option.option_group_id not in links:
                    raise DomainError(422, "OPTION_NOT_ALLOWED", "Opção não pertence ao produto.")
                selected_by_group[option.option_group_id].append((option, selection.quantity))
            options_total = 0
            option_rows: list[tuple[ProductOption, OptionGroup, int]] = []
            for group_id, link in links.items():
                option_group = db.get(OptionGroup, group_id)
                if option_group is None or not option_group.active:
                    raise DomainError(
                        409, "OPTION_GROUP_UNAVAILABLE", "Grupo de opções indisponível."
                    )
                chosen = selected_by_group.get(group_id, [])
                count = sum(quantity for _, quantity in chosen)
                min_select = (
                    link.min_override if link.min_override is not None else option_group.min_select
                )
                max_select = (
                    link.max_override if link.max_override is not None else option_group.max_select
                )
                if count < min_select or count > max_select:
                    raise DomainError(
                        422,
                        "INVALID_OPTION_COUNT",
                        "Quantidade de opções inválida.",
                        {"group_id": group_id},
                    )
                if not option_group.allow_quantity and any(quantity != 1 for _, quantity in chosen):
                    raise DomainError(
                        422, "OPTION_QUANTITY_NOT_ALLOWED", "Grupo não permite quantidade de opção."
                    )
                for option, quantity in chosen:
                    options_total += option.price_delta_cents * quantity
                    option_rows.append((option, option_group, quantity))
            unit_total = product.price_cents + options_total
            if unit_total < 0:
                raise DomainError(
                    422, "NEGATIVE_ITEM_TOTAL", "O total unitário não pode ser negativo."
                )
            item = OrderItem(
                order_id=order.id,
                product_id=product.id,
                product_name_snapshot=product.name,
                group_name_snapshot=group.name,
                fiscal_snapshot_json={
                    "ncm": product.ncm,
                    "cfop": product.cfop,
                    "cst_csosn": product.cst_csosn,
                    "origin": product.fiscal_origin,
                    "unit": product.fiscal_unit,
                    "cest": product.cest,
                },
                quantity=line.quantity,
                unit_price_cents=product.price_cents,
                options_total_cents=options_total,
                line_total_cents=unit_total * line.quantity,
                note=line.note,
                station_id=product.station_id,
                status="PREPARING",
                preparing_at=preparation_started_at,
            )
            db.add(item)
            db.flush()
            for option, option_group, quantity in option_rows:
                db.add(
                    OrderItemOption(
                        item_id=item.id,
                        option_id=option.id,
                        group_name_snapshot=option_group.name,
                        option_name_snapshot=option.name,
                        quantity=quantity,
                        price_delta_cents=option.price_delta_cents,
                        total_delta_cents=option.price_delta_cents * quantity,
                    )
                )
            order.total_cents += item.line_total_cents
            items_by_station[item.station_id].append(item)
            item_printers[item.id] = product.printer_id
        ticket_ids: list[str] = []
        for station_id, station_items in items_by_station.items():
            ticket = KitchenTicket(
                order_id=order.id,
                station_id=station_id,
                state="PREPARING",
                started_at=preparation_started_at,
            )
            db.add(ticket)
            db.flush()
            ticket_ids.append(ticket.id)
            for item in station_items:
                db.add(KitchenTicketItem(ticket_id=ticket.id, order_item_id=item.id))
            db.add(
                OrderEvent(
                    restaurant_id=principal.restaurant_id,
                    order_id=order.id,
                    ticket_id=ticket.id,
                    event_type="kitchen.ticket_created",
                    new_state="PREPARING",
                    actor_id=principal.user_id,
                )
            )
            emit(
                db,
                principal,
                "kitchen.ticket_created",
                "kitchen_ticket",
                ticket.id,
                {"order_id": order.id, "station_id": station_id},
                f"ticket:{ticket.id}",
            )
            jobs_by_printer: dict[str, list[OrderItem]] = defaultdict(list)
            default_items: list[OrderItem] = []
            for item in station_items:
                item_printer = item_printers.get(item.id)
                if item_printer:
                    jobs_by_printer[item_printer].append(item)
                else:
                    default_items.append(item)
            for route in db.scalars(
                select(StationPrinter).where(
                    StationPrinter.station_id == station_id, StationPrinter.active.is_(True)
                )
            ):
                if default_items:
                    jobs_by_printer[route.printer_id].extend(default_items)
            for printer_id, printable_items in jobs_by_printer.items():
                printer = db.get(Printer, printer_id)
                if printer is None or not printer.active:
                    continue
                db.add(
                    PrintJob(
                        restaurant_id=principal.restaurant_id,
                        ticket_id=ticket.id,
                        printer_id=printer_id,
                        payload_snapshot_json={
                            "ticket_id": ticket.id,
                            "order_id": order.id,
                            "items": [
                                f"{item.product_name_snapshot} x{item.quantity}"
                                for item in printable_items
                            ],
                        },
                        dedupe_key=f"{ticket.id}:{printer_id}:v2",
                    )
                )
        recalculate_order(db, order)
        db.add(
            OrderEvent(
                restaurant_id=principal.restaurant_id,
                order_id=order.id,
                event_type="order.preparing",
                old_state="RECEIVED",
                new_state="PREPARING",
                actor_id=principal.user_id,
            )
        )
        emit(
            db,
            principal,
            "order.created",
            "order",
            order.id,
            {"session_id": table_session.id, "total_cents": order.total_cents},
            f"order:{order.id}",
        )
        response = serialize_order(db, order)
        db.add(
            OrderIdempotencyKey(
                restaurant_id=principal.restaurant_id,
                actor_id=principal.user_id,
                key=idempotency_key,
                request_hash=request_hash,
                resource_id=order.id,
                http_status=201,
                response_json=response,
            )
        )
        audit(
            db,
            principal,
            "order.create",
            "order",
            order.id,
            request_id,
            safe_diff={"total_cents": order.total_cents, "tickets": ticket_ids},
        )
        return response, 201


def ticket_payload(db: Session, ticket: KitchenTicket) -> dict[str, Any]:
    order = db.get(Order, ticket.order_id)
    if order is None:
        raise DomainError(500, "DATA_INTEGRITY", "Pedido do ticket não encontrado.")
    table_session = db.get(TableSession, order.session_id)
    table = db.get(DiningTable, table_session.table_id) if table_session else None
    item_rows = list(
        db.scalars(
            select(OrderItem)
            .join(KitchenTicketItem, KitchenTicketItem.order_item_id == OrderItem.id)
            .where(KitchenTicketItem.ticket_id == ticket.id)
        )
    )
    return {
        "id": ticket.id,
        "order_id": order.id,
        "station_id": ticket.station_id,
        "state": ticket.state,
        "state_label": status_label(ticket.state),
        "version": ticket.version,
        "created_at": iso(ticket.created_at),
        "started_at": iso(ticket.started_at),
        "table_label": table.label if table else "?",
        "items": [serialize_item(db, item) for item in item_rows],
    }


def start_ticket(
    db: Session,
    principal: Principal,
    ticket_id: str,
    expected_version: int,
    command_id: str,
    request_id: str,
) -> dict[str, Any]:
    with atomic(db):
        prior = db.scalar(select(OrderEvent).where(OrderEvent.command_id == command_id))
        if prior:
            ticket = db.get(KitchenTicket, ticket_id)
            if ticket is None:
                raise DomainError(
                    409, "COMMAND_REPLAY_INVALID", "Comando não corresponde ao ticket."
                )
            return ticket_payload(db, ticket)
        ticket = db.get(KitchenTicket, ticket_id)
        if ticket is None:
            raise DomainError(404, "TICKET_NOT_FOUND", "Ticket não encontrado.")
        require_station_scope(principal, ticket.station_id, "kitchen:update")
        if ticket.version != expected_version:
            raise DomainError(
                412, "VERSION_MISMATCH", "O ticket mudou.", {"current_version": ticket.version}
            )
        if ticket.state not in {"RECEIVED", "PREPARING"}:
            raise DomainError(409, "CONFLICT_STATE", "O ticket não pode mais ser iniciado.")
        for item in db.scalars(
            select(OrderItem)
            .join(KitchenTicketItem)
            .where(KitchenTicketItem.ticket_id == ticket.id, OrderItem.status == "RECEIVED")
        ):
            item.status = "PREPARING"
            item.preparing_at = utcnow()
            item.version += 1
        old_state = ticket.state
        recalculate_ticket(db, ticket)
        order = db.get(Order, ticket.order_id)
        if order:
            recalculate_order(db, order)
            db.add(
                OrderEvent(
                    restaurant_id=principal.restaurant_id,
                    order_id=order.id,
                    ticket_id=ticket.id,
                    event_type="kitchen.ticket_started",
                    old_state=old_state,
                    new_state=ticket.state,
                    actor_id=principal.user_id,
                    command_id=command_id,
                )
            )
            emit(
                db,
                principal,
                "order.preparing",
                "order",
                order.id,
                {"ticket_id": ticket.id},
                f"start:{ticket.id}:{ticket.version}",
            )
        audit(db, principal, "ticket.start", "kitchen_ticket", ticket.id, request_id)
        return ticket_payload(db, ticket)


def _notify_ready(db: Session, principal: Principal, order: Order, item: OrderItem) -> None:
    assignment = active_assignment(db, order.session_id)
    if assignment is None or item.ready_at is None:
        return
    timestamp = iso(item.ready_at)
    dedupe = f"ready:{item.id}:{timestamp}:{assignment.waiter_id}"
    existing = db.scalar(select(Notification.id).where(Notification.dedupe_key == dedupe))
    if existing:
        return
    db.add(
        Notification(
            recipient_id=assignment.waiter_id,
            order_id=order.id,
            item_id=item.id,
            type="ITEM_READY",
            payload_json={"item_name": item.product_name_snapshot, "order_id": order.id},
            dedupe_key=dedupe,
        )
    )
    emit(
        db,
        principal,
        "order.ready",
        "order_item",
        item.id,
        {"order_id": order.id, "recipient_id": assignment.waiter_id},
        dedupe,
    )


def ready_ticket_item(
    db: Session,
    principal: Principal,
    ticket_id: str,
    item_id: str,
    expected_version: int,
    command_id: str,
    request_id: str,
) -> dict[str, Any]:
    with atomic(db):
        prior = db.scalar(select(OrderEvent).where(OrderEvent.command_id == command_id))
        ticket = db.get(KitchenTicket, ticket_id)
        if ticket is None:
            raise DomainError(404, "TICKET_NOT_FOUND", "Ticket não encontrado.")
        if prior:
            return ticket_payload(db, ticket)
        require_station_scope(principal, ticket.station_id, "kitchen:update")
        item = db.get(OrderItem, item_id)
        linked = db.get(KitchenTicketItem, {"ticket_id": ticket_id, "order_item_id": item_id})
        if item is None or linked is None:
            raise DomainError(404, "TICKET_ITEM_NOT_FOUND", "Item não pertence ao ticket.")
        if item.version != expected_version:
            raise DomainError(
                412, "VERSION_MISMATCH", "O item mudou.", {"current_version": item.version}
            )
        if item.status not in {"RECEIVED", "PREPARING"}:
            raise DomainError(
                409,
                "CONFLICT_STATE",
                "O item não pode ser concluído.",
                {"current_status": item.status},
            )
        old_state = item.status
        item.status = "READY"
        item.preparing_at = item.preparing_at or item.received_at
        item.ready_at = utcnow()
        item.version += 1
        recalculate_ticket(db, ticket)
        order = db.get(Order, ticket.order_id)
        if order:
            recalculate_order(db, order)
            _notify_ready(db, principal, order, item)
            db.add(
                OrderEvent(
                    restaurant_id=principal.restaurant_id,
                    order_id=order.id,
                    item_id=item.id,
                    ticket_id=ticket.id,
                    event_type="kitchen.item_ready",
                    old_state=old_state,
                    new_state="READY",
                    actor_id=principal.user_id,
                    command_id=command_id,
                )
            )
        audit(db, principal, "ticket.item_ready", "order_item", item.id, request_id)
        return ticket_payload(db, ticket)


def deliver_item(
    db: Session,
    principal: Principal,
    order_id: str,
    item_id: str,
    expected_version: int,
    request_id: str,
) -> dict[str, Any]:
    with atomic(db):
        order = db.get(Order, order_id)
        item = db.get(OrderItem, item_id)
        if order is None or item is None or item.order_id != order.id:
            raise DomainError(404, "ORDER_ITEM_NOT_FOUND", "Item do pedido não encontrado.")
        table_session = db.get(TableSession, order.session_id)
        if table_session is None:
            raise DomainError(409, "DATA_INTEGRITY", "Pedido sem sessão.")
        require_session_scope(db, principal, table_session, "orders:deliver")
        if item.version != expected_version:
            raise DomainError(
                412, "VERSION_MISMATCH", "O item mudou.", {"current_version": item.version}
            )
        if item.status != "READY":
            raise DomainError(409, "CONFLICT_STATE", "Somente item pronto pode ser entregue.")
        item.status = "DELIVERED"
        item.delivered_at = utcnow()
        item.version += 1
        ticket = db.scalar(
            select(KitchenTicket)
            .join(KitchenTicketItem)
            .where(KitchenTicketItem.order_item_id == item.id)
        )
        if ticket:
            recalculate_ticket(db, ticket)
        recalculate_order(db, order)
        db.add(
            OrderEvent(
                restaurant_id=principal.restaurant_id,
                order_id=order.id,
                item_id=item.id,
                ticket_id=ticket.id if ticket else None,
                event_type="order.delivered",
                old_state="READY",
                new_state="DELIVERED",
                actor_id=principal.user_id,
            )
        )
        emit(
            db,
            principal,
            "order.delivered",
            "order_item",
            item.id,
            {"order_id": order.id},
            f"deliver:{item.id}:{item.version}",
        )
        audit(db, principal, "order_item.deliver", "order_item", item.id, request_id)
        return serialize_order(db, order)


def cancel_item(
    db: Session,
    principal: Principal,
    order_id: str,
    item_id: str,
    expected_version: int,
    reason: str,
    request_id: str,
) -> dict[str, Any]:
    require_permission(principal, "orders:cancel")
    if principal.role_code != "waiter_leader":
        raise DomainError(
            403,
            "WAITER_LEADER_REQUIRED",
            "O cancelamento de item é exclusivo do Garçom Líder.",
        )
    with atomic(db):
        order = db.get(Order, order_id)
        item = db.get(OrderItem, item_id)
        if order is None or item is None or item.order_id != order.id:
            raise DomainError(404, "ORDER_ITEM_NOT_FOUND", "Item do pedido não encontrado.")
        table_session = db.get(TableSession, order.session_id)
        if table_session is None or table_session.restaurant_id != principal.restaurant_id:
            raise DomainError(404, "SESSION_NOT_FOUND", "Check não encontrado.")
        # O Garçom Líder pode cancelar em qualquer mesa do mesmo restaurante.
        # A autorização por perfil foi validada antes da transação; exigir a
        # atribuição da mesa aqui impediria o apoio operacional entre garçons.
        if item.version != expected_version:
            raise DomainError(
                412, "VERSION_MISMATCH", "O item mudou.", {"current_version": item.version}
            )
        if item.status == "DELIVERED":
            raise DomainError(409, "CONFLICT_STATE", "Item entregue não pode ser cancelado.")
        if item.status == "CANCELLED":
            return serialize_order(db, order)
        old_state = item.status
        item.status = "CANCELLED"
        item.cancelled_at = utcnow()
        item.version += 1
        ticket = db.scalar(
            select(KitchenTicket)
            .join(KitchenTicketItem)
            .where(KitchenTicketItem.order_item_id == item.id)
        )
        if ticket:
            recalculate_ticket(db, ticket)
        recalculate_order(db, order)
        db.add(
            OrderEvent(
                restaurant_id=principal.restaurant_id,
                order_id=order.id,
                item_id=item.id,
                ticket_id=ticket.id if ticket else None,
                event_type="order.cancelled",
                old_state=old_state,
                new_state="CANCELLED",
                actor_id=principal.user_id,
                metadata_json={"reason": reason},
            )
        )
        emit(
            db,
            principal,
            "order.cancelled",
            "order_item",
            item.id,
            {"order_id": order.id},
            f"cancel:{item.id}:{item.version}",
        )
        audit(db, principal, "order_item.cancel", "order_item", item.id, request_id, reason=reason)
        return serialize_order(db, order)


def overview(db: Session, principal: Principal, report_date: date | None = None) -> dict[str, Any]:
    require_permission(principal, "reports:view")
    selected_date = report_date or datetime.now(UTC).date()
    orders = list(db.scalars(select(Order).where(Order.restaurant_id == principal.restaurant_id)))
    items = list(
        db.scalars(
            select(OrderItem)
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.restaurant_id == principal.restaurant_id)
        )
    )
    current_orders = [order for order in orders if order.created_at.date() == selected_date]
    current_items = [item for item in items if item.received_at.date() == selected_date]
    completed = [
        (item.ready_at - item.received_at).total_seconds()
        for item in current_items
        if item.ready_at and item.ready_at >= item.received_at
    ]
    completed.sort()

    def percentile(percent: float) -> float | None:
        if not completed:
            return None
        position = (len(completed) - 1) * percent
        low, high = int(position), min(int(position) + 1, len(completed) - 1)
        return completed[low] + (completed[high] - completed[low]) * (position - low)

    return {
        "definition_version": "v1",
        "timezone": "UTC",
        "report_date": selected_date.isoformat(),
        "sample_size": len(completed),
        "excluded_count": len(current_items) - len(completed),
        "orders_registered": len(current_orders),
        "registered_value_cents": sum(
            order.total_cents for order in current_orders if order.status != "CANCELLED"
        ),
        "cancellation_rate": (
            sum(item.status == "CANCELLED" for item in current_items) / len(current_items)
            if current_items
            else 0
        ),
        "kitchen_cycle_seconds": {
            "average": sum(completed) / len(completed) if completed else None,
            "p50": percentile(0.50),
            "p90": percentile(0.90),
            "p95": percentile(0.95),
        },
    }


def productivity_report(
    db: Session, principal: Principal, report_date: date | None = None
) -> dict[str, Any]:
    """Indicadores operacionais possíveis sem folha, pagamentos ou estoque.

    Os rótulos deixam claro que se tratam de pedidos registrados, não de receita recebida.
    """
    require_permission(principal, "reports:view")
    timezone = restaurant_timezone(db, principal.restaurant_id)
    selected_date = report_date or datetime.now(timezone).date()
    orders = [
        order
        for order in db.scalars(select(Order).where(Order.restaurant_id == principal.restaurant_id))
        if as_utc(order.created_at).astimezone(timezone).date() == selected_date
    ]
    order_ids = [order.id for order in orders]
    items = (
        list(db.scalars(select(OrderItem).where(OrderItem.order_id.in_(order_ids))))
        if order_ids
        else []
    )
    sessions = [
        session
        for session in db.scalars(
            select(TableSession).where(TableSession.restaurant_id == principal.restaurant_id)
        )
        if as_utc(session.opened_at).astimezone(timezone).date() == selected_date
    ]
    active_items = [item for item in items if item.status != "CANCELLED"]
    product_mix: dict[tuple[str, str], dict[str, int]] = {}
    for item in active_items:
        key = (item.group_name_snapshot, item.product_name_snapshot)
        row = product_mix.setdefault(
            key,
            {"quantity": 0, "registered_value_cents": 0},
        )
        row["quantity"] += item.quantity
        row["registered_value_cents"] += item.line_total_cents
    waiter_rows: dict[str, dict[str, Any]] = {}
    for order in orders:
        user = db.get(User, order.created_by)
        row = waiter_rows.setdefault(
            order.created_by,
            {
                "user_id": order.created_by,
                "name": user.display_name if user else "Usuário removido",
                "orders_registered": 0,
                "registered_value_cents": 0,
                "items_delivered": 0,
            },
        )
        row["orders_registered"] += 1
        if order.status != "CANCELLED":
            row["registered_value_cents"] += order.total_cents
    for item in active_items:
        if item.delivered_at:
            item_order = next(
                (candidate for candidate in orders if candidate.id == item.order_id), None
            )
            if item_order and item_order.created_by in waiter_rows:
                waiter_rows[item_order.created_by]["items_delivered"] += item.quantity
    station_rows: dict[str, dict[str, Any]] = {}
    for item in items:
        station = db.get(KitchenStation, item.station_id)
        row = station_rows.setdefault(
            item.station_id,
            {
                "station_id": item.station_id,
                "station_name": station.name if station else "Setor removido",
                "items": 0,
                "cancelled_items": 0,
                "cycle_seconds": [],
            },
        )
        row["items"] += item.quantity
        if item.status == "CANCELLED":
            row["cancelled_items"] += item.quantity
        if item.ready_at and item.ready_at >= item.received_at:
            cycles = cast(list[float], row["cycle_seconds"])
            cycles.append((item.ready_at - item.received_at).total_seconds())

    def median(values: list[float]) -> float | None:
        if not values:
            return None
        ordered = sorted(values)
        position = (len(ordered) - 1) * 0.5
        lower, upper = int(position), min(int(position) + 1, len(ordered) - 1)
        return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)

    table_cycles = [
        (as_utc(session.closed_at) - as_utc(session.opened_at)).total_seconds()
        for session in sessions
        if session.closed_at and as_utc(session.closed_at) >= as_utc(session.opened_at)
    ]
    return {
        "definition_version": "v1",
        "report_date": selected_date.isoformat(),
        "summary": {
            "checks_opened": len(sessions),
            "checks_closed": sum(session.state == "CLOSED" for session in sessions),
            "average_check_cents": (
                sum(order.total_cents for order in orders if order.status != "CANCELLED")
                // len(orders)
                if orders
                else 0
            ),
            "median_table_cycle_seconds": median(table_cycles),
        },
        "product_mix": [
            {"group_name": group, "product_name": product, **row}
            for (group, product), row in sorted(
                product_mix.items(),
                key=lambda item: item[1]["registered_value_cents"],
                reverse=True,
            )
        ],
        "waiters": sorted(
            waiter_rows.values(), key=lambda row: row["registered_value_cents"], reverse=True
        ),
        "kitchen": [
            {
                "station_id": row["station_id"],
                "station_name": row["station_name"],
                "items": row["items"],
                "cancellation_rate": row["cancelled_items"] / row["items"] if row["items"] else 0,
                "median_cycle_seconds": median(row["cycle_seconds"]),
            }
            for row in station_rows.values()
        ],
    }


def check_history_list(
    db: Session, principal: Principal, report_date: date | None = None
) -> list[dict[str, Any]]:
    """Lista checks por data de abertura, ordenados pelo identificador do check."""
    require_permission(principal, "reports:view")
    timezone = restaurant_timezone(db, principal.restaurant_id)
    selected_date = report_date or datetime.now(timezone).date()
    sessions = list(
        db.scalars(
            select(TableSession)
            .where(TableSession.restaurant_id == principal.restaurant_id)
            .order_by(TableSession.id)
        )
    )
    sessions = [
        session
        for session in sessions
        if as_utc(session.opened_at).astimezone(timezone).date() == selected_date
    ]
    result: list[dict[str, Any]] = []
    for session in sessions:
        table = db.get(DiningTable, session.table_id)
        orders = list(db.scalars(select(Order).where(Order.session_id == session.id)))
        items = list(
            db.scalars(
                select(OrderItem)
                .join(Order, Order.id == OrderItem.order_id)
                .where(Order.session_id == session.id)
            )
        )
        result.append(
            {
                "check_id": session.id,
                "table_label": table.label if table else "?",
                "state": session.state,
                "state_label": status_label(session.state),
                "opened_at": iso(session.opened_at),
                "closed_at": iso(session.closed_at),
                "total_cents": sum(
                    order.total_cents for order in orders if order.status != "CANCELLED"
                ),
                "orders_count": len(orders),
                "items_count": len(items),
                "cancelled_items_count": sum(item.status == "CANCELLED" for item in items),
            }
        )
    return result


def check_history_detail(db: Session, principal: Principal, check_id: str) -> dict[str, Any]:
    require_permission(principal, "reports:view")
    table_session = db.get(TableSession, check_id)
    if table_session is None or table_session.restaurant_id != principal.restaurant_id:
        raise DomainError(404, "CHECK_NOT_FOUND", "Check não encontrado.")
    table = db.get(DiningTable, table_session.table_id)
    orders = list(
        db.scalars(select(Order).where(Order.session_id == check_id).order_by(Order.created_at))
    )
    order_ids = [order.id for order in orders]
    item_ids = [
        item.id
        for order in orders
        for item in db.scalars(select(OrderItem).where(OrderItem.order_id == order.id))
    ]
    timeline: list[dict[str, Any]] = []
    if order_ids:
        for event in db.scalars(
            select(OrderEvent)
            .where(OrderEvent.order_id.in_(order_ids))
            .order_by(OrderEvent.occurred_at)
        ):
            actor = db.get(User, event.actor_id) if event.actor_id else None
            timeline.append(
                {
                    "id": event.id,
                    "at": iso(event.occurred_at),
                    "type": event.event_type,
                    "description": {
                        "order.created": "Pedido lançado",
                        "kitchen.ticket_started": "Preparo iniciado",
                        "kitchen.item_ready": "Item pronto",
                        "order.delivered": "Item entregue",
                        "order.cancelled": "Item cancelado",
                    }.get(event.event_type, event.event_type),
                    "old_state_label": status_label(event.old_state) if event.old_state else None,
                    "new_state_label": status_label(event.new_state) if event.new_state else None,
                    "actor": actor.display_name if actor else None,
                    "reason": event.metadata_json.get("reason"),
                }
            )
    target_ids = [check_id, *order_ids, *item_ids]
    for record in db.scalars(
        select(AuditLog)
        .where(
            AuditLog.restaurant_id == principal.restaurant_id, AuditLog.target_id.in_(target_ids)
        )
        .order_by(AuditLog.at)
    ):
        actor = db.get(User, record.actor_id) if record.actor_id else None
        timeline.append(
            {
                "id": record.id,
                "at": iso(record.at),
                "type": record.action,
                "description": {
                    "check.open": "Check aberto",
                    "table_session.open": "Check aberto",
                    "table_session.close": "Check encerrado",
                    "table_session.transfer": "Responsável alterado",
                    "order_item.cancel": "Item cancelado",
                }.get(record.action, record.action),
                "actor": actor.display_name if actor else None,
                "reason": record.reason,
            }
        )
    timeline.sort(key=lambda event: event["at"] or "")
    return {
        "check_id": check_id,
        "table_label": table.label if table else "?",
        "state": table_session.state,
        "state_label": status_label(table_session.state),
        "opened_at": iso(table_session.opened_at),
        "closed_at": iso(table_session.closed_at),
        "orders": [serialize_order(db, order) for order in orders],
        "events": timeline,
    }
