from __future__ import annotations

import ipaddress
from datetime import UTC, date, datetime
from typing import Annotated, Any, cast
from urllib.parse import urlsplit

from fastapi import APIRouter, Cookie, Depends, File, Form, Header, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pdv.backup import create_backup, sha256, verify_backup_file
from pdv.config import settings
from pdv.connectivity import internet_available
from pdv.db import get_db
from pdv.fiscal import build_draft, fiscal_readiness, require_transmission_enabled
from pdv.media import (
    delete_product_image,
    image_media_type,
    product_image_file,
    save_product_image,
)
from pdv.models import (
    AllowedDevice,
    AuditLog,
    AuthSession,
    BackupRecord,
    DiningTable,
    FiscalDocument,
    FiscalSettings,
    KitchenStation,
    KitchenTicket,
    Notification,
    OptionGroup,
    Order,
    OrderItem,
    Printer,
    PrintJob,
    Product,
    ProductGroup,
    ProductOption,
    ProductOptionGroup,
    Role,
    StationPrinter,
    TableSession,
    User,
    new_id,
    utcnow,
)
from pdv.schemas import (
    CancelCommand,
    CheckCommand,
    CreateOrderCommand,
    DeviceCommand,
    FiscalCancellationCommand,
    FiscalSettingsCommand,
    GroupCommand,
    KitchenCommand,
    LoginCommand,
    OptionGroupCommand,
    PasswordResetCommand,
    PrinterCommand,
    ProductCommand,
    ProductPatch,
    ReprintCommand,
    RoleCommand,
    StationCommand,
    StationPrinterCommand,
    TableCommand,
    TransferCommand,
    UserCommand,
    UserPatch,
    VersionCommand,
)
from pdv.security import (
    ALL_PERMISSIONS,
    Principal,
    authenticate,
    create_session,
    hash_password,
    login_allowed,
    login_rate_key,
    record_login_failure,
    reset_login_failures,
    revoke_user_sessions,
    valid_csrf,
    verify_password,
)
from pdv.services import (
    DomainError,
    atomic,
    audit,
    cancel_item,
    check_history_detail,
    check_history_list,
    create_check,
    create_order,
    deliver_item,
    open_table_session,
    overview,
    productivity_report,
    ready_ticket_item,
    require_permission,
    require_session_scope,
    require_station_scope,
    serialize_order,
    start_ticket,
    table_payload,
    ticket_payload,
    transfer_table_session,
)

router = APIRouter(prefix="/api/v1")
Db = Annotated[Session, Depends(get_db)]


def envelope(request: Request, data: Any, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        content={"data": data, "request_id": request.state.request_id}, status_code=status_code
    )


def request_id(request: Request) -> str:
    return cast(str, request.state.request_id)


def principal_from_request(
    request: Request,
    db: Db,
    session_cookie: Annotated[str | None, Cookie(alias=settings.cookie_name)] = None,
) -> Principal:
    principal = authenticate(db, session_cookie)
    db.rollback()  # a autenticação é somente leitura; comandos começam uma UoW explícita.
    if principal is None:
        raise DomainError(401, "UNAUTHENTICATED", "Sessão inválida ou expirada.")
    return principal


PrincipalDep = Annotated[Principal, Depends(principal_from_request)]


def csrf(request: Request, principal: PrincipalDep) -> None:
    origin = request.headers.get("origin")
    if origin and not origin_allowed(origin):
        raise DomainError(403, "ORIGIN_FORBIDDEN", "Origem não autorizada.")
    if not valid_csrf(principal, request.headers.get("x-csrf-token")):
        raise DomainError(403, "CSRF_INVALID", "Token CSRF inválido.")


def require_admin(principal: Principal) -> None:
    if principal.role_code != "admin":
        raise DomainError(403, "ADMIN_REQUIRED", "Esta operação é exclusiva de administrador.")


def origin_allowed(origin: str) -> bool:
    normalized = origin.rstrip("/")
    if normalized in settings.origin_set:
        return True
    parsed = urlsplit(normalized)
    host = parsed.hostname
    return parsed.scheme == "http" and host is not None and _private_or_loopback(host)


def role_payload(role: Role) -> dict[str, Any]:
    return {
        "id": role.id,
        "code": role.code,
        "name": role.name,
        "permissions": role.permissions,
        "station_id": role.station_id,
        "active": role.active,
    }


def user_payload(db: Session, user: User) -> dict[str, Any]:
    role = db.get(Role, user.role_id)
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "active": user.active,
        "role": role_payload(role) if role else None,
        "credential_version": user.credential_version,
    }


def is_active_admin(db: Session, user: User, role: Role | None = None) -> bool:
    role = role or db.get(Role, user.role_id)
    return bool(
        user.active
        and user.deleted_at is None
        and role
        and role.active
        and "users:manage" in role.permissions
    )


def ensure_active_admin_remains(
    db: Session,
    user: User,
    *,
    next_active: bool,
    next_role: Role | None,
) -> None:
    keeps_admin_access = bool(next_active and next_role and "users:manage" in next_role.permissions)
    if not is_active_admin(db, user) or keeps_admin_access:
        return
    remaining = db.scalars(
        select(User).where(
            User.restaurant_id == user.restaurant_id,
            User.id != user.id,
            User.active.is_(True),
            User.deleted_at.is_(None),
        )
    )
    if any(is_active_admin(db, candidate) for candidate in remaining):
        return
    raise DomainError(409, "LAST_ADMIN", "O último administrador ativo não pode ser removido.")


def product_payload(db: Session, product: Product) -> dict[str, Any]:
    group = db.get(ProductGroup, product.group_id)
    options: list[dict[str, Any]] = []
    for link in db.scalars(
        select(ProductOptionGroup).where(ProductOptionGroup.product_id == product.id)
    ):
        option_group = db.get(OptionGroup, link.option_group_id)
        if option_group is None:
            continue
        options.append(
            {
                "id": option_group.id,
                "name": option_group.name,
                "min_select": link.min_override
                if link.min_override is not None
                else option_group.min_select,
                "max_select": link.max_override
                if link.max_override is not None
                else option_group.max_select,
                "allow_quantity": option_group.allow_quantity,
                "options": [
                    {"id": opt.id, "name": opt.name, "price_delta_cents": opt.price_delta_cents}
                    for opt in db.scalars(
                        select(ProductOption).where(
                            ProductOption.option_group_id == option_group.id,
                            ProductOption.active.is_(True),
                        )
                    )
                ],
            }
        )
    printer = db.get(Printer, product.printer_id) if product.printer_id else None
    return {
        "id": product.id,
        "group_id": product.group_id,
        "group_name": group.name if group else "",
        "station_id": product.station_id,
        "printer_id": product.printer_id,
        "printer_name": printer.name if printer else None,
        "name": product.name,
        "description": product.description,
        "image_url": f"/api/v1/products/{product.id}/image?v={product.version}"
        if product.active and product.image_path
        else None,
        "price_cents": product.price_cents,
        "availability": product.availability,
        "ncm": product.ncm,
        "cfop": product.cfop,
        "cst_csosn": product.cst_csosn,
        "fiscal_origin": product.fiscal_origin,
        "fiscal_unit": product.fiscal_unit,
        "cest": product.cest,
        "unavailable_reason": product.unavailable_reason,
        "active": product.active,
        "version": product.version,
        "option_groups": options,
    }


@router.post("/auth/login")
def login(request: Request, command: LoginCommand, db: Db) -> Response:
    client_host = request.client.host if request.client else "unknown"
    rate_key = login_rate_key(command.username, client_host)
    if not login_allowed(db, rate_key):
        db.rollback()
        raise DomainError(
            429, "LOGIN_RATE_LIMITED", "Muitas tentativas. Tente novamente mais tarde."
        )
    user = db.scalar(select(User).where(User.username == command.username))
    if user is None or not user.active or not verify_password(command.password, user.password_hash):
        record_login_failure(db, rate_key)
        db.commit()
        raise DomainError(401, "INVALID_CREDENTIALS", "Credenciais inválidas.")
    with atomic(db):
        user = db.get(User, user.id)
        if user is None:
            raise DomainError(401, "INVALID_CREDENTIALS", "Credenciais inválidas.")
        reset_login_failures(db, rate_key)
        session, raw_token, csrf_token = create_session(db, user)
        db.add(
            AuditLog(
                restaurant_id=user.restaurant_id,
                actor_id=user.id,
                action="auth.login",
                target_type="user",
                target_id=user.id,
                request_id=request_id(request),
                safe_diff_json={},
            )
        )
        payload = {
            "user": user_payload(db, user),
            "permissions": user_payload(db, user)["role"]["permissions"],
            "csrf_token": csrf_token,
            "session_expires_at": session.expires_at.isoformat(),
        }
    response = envelope(request, payload)
    response.set_cookie(
        key=settings.cookie_name,
        value=raw_token,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        max_age=settings.session_absolute_hours * 3600,
        path="/",
    )
    response.set_cookie(
        key="pdv_csrf",
        value=csrf_token,
        httponly=False,
        secure=settings.secure_cookies,
        samesite="lax",
        max_age=settings.session_absolute_hours * 3600,
        path="/",
    )
    return response


@router.post("/auth/logout", status_code=204)
def logout(request: Request, principal: PrincipalDep, db: Db) -> Response:
    csrf(request, principal)
    with atomic(db):
        session = db.get(AuthSession, principal.session_id)
        if session:
            session.revoked_at = utcnow()
        audit(
            db, principal, "auth.logout", "auth_session", principal.session_id, request_id(request)
        )
    response = Response(status_code=204)
    response.delete_cookie(settings.cookie_name, path="/")
    response.delete_cookie("pdv_csrf", path="/")
    return response


@router.get("/auth/me")
def me(request: Request, principal: PrincipalDep, db: Db) -> Response:
    user = db.get(User, principal.user_id)
    if user is None:
        raise DomainError(401, "UNAUTHENTICATED", "Sessão inválida ou expirada.")
    return envelope(
        request, {"user": user_payload(db, user), "permissions": sorted(principal.permissions)}
    )


@router.get("/permissions")
def list_permissions(request: Request, principal: PrincipalDep) -> Response:
    require_permission(principal, "roles:manage")
    return envelope(request, sorted(ALL_PERMISSIONS))


@router.get("/roles")
def list_roles(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_permission(principal, "roles:manage")
    roles = db.scalars(
        select(Role).where(Role.restaurant_id == principal.restaurant_id).order_by(Role.name)
    )
    return envelope(request, [role_payload(role) for role in roles])


@router.post("/roles", status_code=201)
def create_role(
    request: Request, command: RoleCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "roles:manage")
    if not set(command.permissions).issubset(ALL_PERMISSIONS):
        raise DomainError(422, "UNKNOWN_PERMISSION", "A role contém uma permissão desconhecida.")
    with atomic(db):
        if command.station_id and db.get(KitchenStation, command.station_id) is None:
            raise DomainError(422, "INVALID_STATION", "Setor inválido.")
        role = Role(restaurant_id=principal.restaurant_id, **command.model_dump())
        db.add(role)
        db.flush()
        audit(db, principal, "role.create", "role", role.id, request_id(request))
        payload = role_payload(role)
    return envelope(request, payload, 201)


@router.get("/users")
def list_users(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_permission(principal, "users:manage")
    users = db.scalars(
        select(User)
        .where(User.restaurant_id == principal.restaurant_id, User.deleted_at.is_(None))
        .order_by(User.display_name)
    )
    return envelope(request, [user_payload(db, user) for user in users])


@router.post("/users", status_code=201)
def create_user(
    request: Request, command: UserCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "users:manage")
    with atomic(db):
        role = db.get(Role, command.role_id)
        if role is None or role.restaurant_id != principal.restaurant_id or not role.active:
            raise DomainError(422, "INVALID_ROLE", "Role inválida.")
        user = User(
            restaurant_id=principal.restaurant_id,
            role_id=role.id,
            username=command.username.lower(),
            display_name=command.display_name,
            password_hash=hash_password(command.password),
        )
        db.add(user)
        try:
            db.flush()
        except IntegrityError as exc:
            raise DomainError(409, "USERNAME_CONFLICT", "Usuário já existe.") from exc
        audit(db, principal, "user.create", "user", user.id, request_id(request))
        payload = user_payload(db, user)
    return envelope(request, payload, 201)


@router.patch("/users/{user_id}")
def patch_user(
    request: Request, user_id: str, command: UserPatch, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "users:manage")
    with atomic(db):
        user = db.get(User, user_id)
        if (
            user is None
            or user.restaurant_id != principal.restaurant_id
            or user.deleted_at is not None
        ):
            raise DomainError(404, "USER_NOT_FOUND", "Usuário não encontrado.")
        role_changed = bool(command.role_id and command.role_id != user.role_id)
        if command.role_id:
            role = db.get(Role, command.role_id)
            if role is None or role.restaurant_id != principal.restaurant_id or not role.active:
                raise DomainError(422, "INVALID_ROLE", "Role inválida.")
        else:
            role = db.get(Role, user.role_id)
        if role is None:
            raise DomainError(409, "DATA_INTEGRITY", "Usuário sem perfil válido.")
        next_active = command.active if command.active is not None else user.active
        if not next_active and user.id == principal.user_id:
            raise DomainError(
                409, "SELF_DEACTIVATION", "Você não pode desativar sua própria conta."
            )
        ensure_active_admin_remains(db, user, next_active=next_active, next_role=role)
        if command.role_id:
            user.role_id = role.id
        if command.display_name is not None:
            user.display_name = command.display_name
        if command.active is not None:
            user.active = command.active
        if command.active is not None or role_changed:
            user.credential_version += 1
            revoke_user_sessions(db, user.id)
        audit(
            db,
            principal,
            "user.update",
            "user",
            user.id,
            request_id(request),
            safe_diff={"active": user.active, "role_id": user.role_id},
        )
        payload = user_payload(db, user)
    return envelope(request, payload)


@router.post("/users/{user_id}/password-reset")
def reset_user_password(
    request: Request,
    user_id: str,
    command: PasswordResetCommand,
    principal: PrincipalDep,
    db: Db,
) -> Response:
    csrf(request, principal)
    require_permission(principal, "users:manage")
    with atomic(db):
        user = db.get(User, user_id)
        if (
            user is None
            or user.restaurant_id != principal.restaurant_id
            or user.deleted_at is not None
        ):
            raise DomainError(404, "USER_NOT_FOUND", "Usuário não encontrado.")
        user.password_hash = hash_password(command.password)
        user.credential_version += 1
        revoke_user_sessions(db, user.id)
        audit(
            db,
            principal,
            "user.password_reset",
            "user",
            user.id,
            request_id(request),
            safe_diff={"credential_version": user.credential_version},
        )
        payload = user_payload(db, user)
    return envelope(request, payload)


@router.delete("/users/{user_id}", status_code=204)
def delete_user(request: Request, user_id: str, principal: PrincipalDep, db: Db) -> Response:
    csrf(request, principal)
    require_permission(principal, "users:manage")
    with atomic(db):
        user = db.get(User, user_id)
        if (
            user is None
            or user.restaurant_id != principal.restaurant_id
            or user.deleted_at is not None
        ):
            raise DomainError(404, "USER_NOT_FOUND", "Usuário não encontrado.")
        if user.id == principal.user_id:
            raise DomainError(409, "SELF_DELETION", "Você não pode excluir sua própria conta.")
        ensure_active_admin_remains(db, user, next_active=False, next_role=None)
        user.active = False
        user.deleted_at = utcnow()
        user.credential_version += 1
        revoke_user_sessions(db, user.id)
        audit(db, principal, "user.delete", "user", user.id, request_id(request))
    return Response(status_code=204)


@router.get("/stations")
def list_stations(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_permission(principal, "products:read")
    rows = db.scalars(
        select(KitchenStation)
        .where(KitchenStation.restaurant_id == principal.restaurant_id)
        .order_by(KitchenStation.name)
    )
    return envelope(
        request,
        [
            {
                "id": row.id,
                "code": row.code,
                "name": row.name,
                "target_seconds": row.target_seconds,
                "active": row.active,
            }
            for row in rows
        ],
    )


@router.post("/stations", status_code=201)
def create_station(
    request: Request, command: StationCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "tables:manage")
    with atomic(db):
        station = KitchenStation(restaurant_id=principal.restaurant_id, **command.model_dump())
        db.add(station)
        try:
            db.flush()
        except IntegrityError as exc:
            raise DomainError(409, "STATION_CONFLICT", "Código de setor já existe.") from exc
        audit(db, principal, "station.create", "station", station.id, request_id(request))
        payload = {
            "id": station.id,
            "code": station.code,
            "name": station.name,
            "target_seconds": station.target_seconds,
            "active": station.active,
        }
    return envelope(request, payload, 201)


@router.get("/product-groups")
def list_groups(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_permission(principal, "products:read")
    groups = db.scalars(
        select(ProductGroup)
        .where(ProductGroup.restaurant_id == principal.restaurant_id)
        .order_by(ProductGroup.sort_order, ProductGroup.name)
    )
    return envelope(
        request,
        [
            {
                "id": group.id,
                "name": group.name,
                "parent_id": group.parent_id,
                "active": group.active,
                "sort_order": group.sort_order,
            }
            for group in groups
        ],
    )


@router.post("/product-groups", status_code=201)
def create_group(
    request: Request, command: GroupCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "products:create")
    with atomic(db):
        if command.parent_id:
            parent = db.get(ProductGroup, command.parent_id)
            if (
                parent is None
                or parent.restaurant_id != principal.restaurant_id
                or parent.parent_id is not None
            ):
                raise DomainError(422, "INVALID_PARENT_GROUP", "Grupo pai inválido.")
        group = ProductGroup(restaurant_id=principal.restaurant_id, **command.model_dump())
        db.add(group)
        try:
            db.flush()
        except IntegrityError as exc:
            raise DomainError(409, "GROUP_CONFLICT", "Grupo duplicado.") from exc
        audit(db, principal, "product_group.create", "product_group", group.id, request_id(request))
        payload = {
            "id": group.id,
            "name": group.name,
            "parent_id": group.parent_id,
            "active": group.active,
            "sort_order": group.sort_order,
        }
    return envelope(request, payload, 201)


@router.get("/option-groups")
def list_option_groups(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_permission(principal, "products:read")
    groups = db.scalars(
        select(OptionGroup)
        .where(OptionGroup.restaurant_id == principal.restaurant_id)
        .order_by(OptionGroup.name)
    )
    return envelope(
        request,
        [
            {
                "id": group.id,
                "name": group.name,
                "min_select": group.min_select,
                "max_select": group.max_select,
                "allow_quantity": group.allow_quantity,
                "active": group.active,
                "options": [
                    {
                        "id": option.id,
                        "name": option.name,
                        "price_delta_cents": option.price_delta_cents,
                        "active": option.active,
                    }
                    for option in db.scalars(
                        select(ProductOption).where(ProductOption.option_group_id == group.id)
                    )
                ],
            }
            for group in groups
        ],
    )


@router.post("/option-groups", status_code=201)
def create_option_group(
    request: Request, command: OptionGroupCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "products:create")
    with atomic(db):
        group = OptionGroup(
            restaurant_id=principal.restaurant_id,
            name=command.name,
            min_select=command.min_select,
            max_select=command.max_select,
            allow_quantity=command.allow_quantity,
        )
        db.add(group)
        db.flush()
        for option in command.options:
            db.add(ProductOption(option_group_id=group.id, **option.model_dump()))
        audit(db, principal, "option_group.create", "option_group", group.id, request_id(request))
        payload = {"id": group.id, "name": group.name}
    return envelope(request, payload, 201)


@router.get("/products")
def list_products(
    request: Request,
    principal: PrincipalDep,
    db: Db,
    available_only: bool = False,
    group_id: str | None = None,
) -> Response:
    require_permission(principal, "products:read")
    statement = select(Product).where(Product.restaurant_id == principal.restaurant_id)
    if group_id:
        group = db.get(ProductGroup, group_id)
        if group is None or group.restaurant_id != principal.restaurant_id:
            raise DomainError(422, "INVALID_PRODUCT_GROUP", "Grupo de produtos inválido.")
        statement = statement.where(Product.group_id == group_id)
    if available_only:
        statement = statement.where(Product.active.is_(True), Product.availability == "ACTIVE")
    products = db.scalars(statement.order_by(Product.name))
    return envelope(request, [product_payload(db, product) for product in products])


@router.post("/products", status_code=201)
def create_product(
    request: Request, command: ProductCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "products:create")
    with atomic(db):
        group = db.get(ProductGroup, command.group_id)
        station = db.get(KitchenStation, command.station_id)
        if (
            not group
            or group.restaurant_id != principal.restaurant_id
            or not station
            or station.restaurant_id != principal.restaurant_id
        ):
            raise DomainError(422, "INVALID_PRODUCT_REFERENCE", "Grupo ou setor inválido.")
        if command.printer_id:
            printer = db.get(Printer, command.printer_id)
            if (
                printer is None
                or printer.restaurant_id != principal.restaurant_id
                or not printer.active
            ):
                raise DomainError(422, "INVALID_PRINTER", "Impressora do item inválida.")
        product = Product(
            restaurant_id=principal.restaurant_id, **command.model_dump(exclude={"option_groups"})
        )
        db.add(product)
        db.flush()
        for link in command.option_groups:
            option_group = db.get(OptionGroup, link.option_group_id)
            if option_group is None or option_group.restaurant_id != principal.restaurant_id:
                raise DomainError(422, "INVALID_OPTION_GROUP", "Grupo de opção inválido.")
            db.add(ProductOptionGroup(product_id=product.id, **link.model_dump()))
        audit(
            db,
            principal,
            "product.create",
            "product",
            product.id,
            request_id(request),
            safe_diff={"price_cents": product.price_cents},
        )
        payload = product_payload(db, product)
    return envelope(request, payload, 201)


@router.patch("/products/{product_id}")
def patch_product(
    request: Request, product_id: str, command: ProductPatch, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "products:update")
    with atomic(db):
        product = db.get(Product, product_id)
        if product is None or product.restaurant_id != principal.restaurant_id:
            raise DomainError(404, "PRODUCT_NOT_FOUND", "Produto não encontrado.")
        if product.version != command.expected_version:
            raise DomainError(
                412, "VERSION_MISMATCH", "O produto mudou.", {"current_version": product.version}
            )
        if command.group_id:
            group = db.get(ProductGroup, command.group_id)
            if group is None or group.restaurant_id != principal.restaurant_id:
                raise DomainError(422, "INVALID_PRODUCT_GROUP", "Grupo de produtos inválido.")
        if command.station_id:
            station = db.get(KitchenStation, command.station_id)
            if station is None or station.restaurant_id != principal.restaurant_id:
                raise DomainError(422, "INVALID_KITCHEN_STATION", "Setor de cozinha inválido.")
        if command.printer_id:
            printer = db.get(Printer, command.printer_id)
            if (
                printer is None
                or printer.restaurant_id != principal.restaurant_id
                or not printer.active
            ):
                raise DomainError(422, "INVALID_PRINTER", "Impressora do item inválida.")
        for field, value in command.model_dump(
            exclude={"expected_version"}, exclude_unset=True
        ).items():
            setattr(product, field, value)
        product.version += 1
        audit(
            db,
            principal,
            "product.update",
            "product",
            product.id,
            request_id(request),
            safe_diff={"price_cents": product.price_cents, "availability": product.availability},
        )
        payload = product_payload(db, product)
    return envelope(request, payload)


@router.put("/products/{product_id}/image")
async def upload_product_image(
    request: Request,
    product_id: str,
    image: Annotated[UploadFile, File(...)],
    expected_version: Annotated[int, Form(ge=1)],
    principal: PrincipalDep,
    db: Db,
) -> Response:
    csrf(request, principal)
    require_permission(principal, "products:update")
    product = db.get(Product, product_id)
    if product is None or product.restaurant_id != principal.restaurant_id or not product.active:
        raise DomainError(404, "PRODUCT_NOT_FOUND", "Produto não encontrado.")
    if product.version != expected_version:
        raise DomainError(
            412, "VERSION_MISMATCH", "O produto mudou.", {"current_version": product.version}
        )

    image_chunks: list[bytes] = []
    image_size = 0
    while chunk := await image.read(64 * 1024):
        image_size += len(chunk)
        if image_size > settings.product_image_max_bytes:
            raise DomainError(413, "PRODUCT_IMAGE_TOO_LARGE", "A imagem deve ter no máximo 5 MB.")
        image_chunks.append(chunk)
    new_image_path = save_product_image(product.id, b"".join(image_chunks), image.content_type)
    previous_image_path: str | None = None
    try:
        with atomic(db):
            product = db.get(Product, product_id)
            if (
                product is None
                or product.restaurant_id != principal.restaurant_id
                or not product.active
            ):
                raise DomainError(404, "PRODUCT_NOT_FOUND", "Produto não encontrado.")
            if product.version != expected_version:
                raise DomainError(
                    412,
                    "VERSION_MISMATCH",
                    "O produto mudou.",
                    {"current_version": product.version},
                )
            previous_image_path = product.image_path
            product.image_path = new_image_path
            product.version += 1
            audit(
                db,
                principal,
                "product.image_update",
                "product",
                product.id,
                request_id(request),
                safe_diff={"image_changed": True},
            )
            payload = product_payload(db, product)
    except Exception:
        delete_product_image(new_image_path)
        raise
    delete_product_image(previous_image_path)
    return envelope(request, payload)


@router.get("/products/{product_id}/image")
def get_product_image(
    request: Request, product_id: str, principal: PrincipalDep, db: Db
) -> FileResponse:
    require_permission(principal, "products:read")
    product = db.get(Product, product_id)
    if product is None or product.restaurant_id != principal.restaurant_id or not product.active:
        raise DomainError(404, "PRODUCT_IMAGE_NOT_FOUND", "Imagem do produto não encontrada.")
    image_file = product_image_file(product.image_path)
    if image_file is None:
        raise DomainError(404, "PRODUCT_IMAGE_NOT_FOUND", "Imagem do produto não encontrada.")
    return FileResponse(
        image_file,
        media_type=image_media_type(image_file.name),
        headers={"Cache-Control": "private, no-store"},
    )


@router.delete("/products/{product_id}", status_code=204)
def delete_product(
    request: Request, product_id: str, command: VersionCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "products:update")
    image_path: str | None = None
    with atomic(db):
        product = db.get(Product, product_id)
        if product is None or product.restaurant_id != principal.restaurant_id:
            raise DomainError(404, "PRODUCT_NOT_FOUND", "Produto não encontrado.")
        if product.version != command.expected_version:
            raise DomainError(
                412, "VERSION_MISMATCH", "O produto mudou.", {"current_version": product.version}
            )
        image_path = product.image_path
        product.image_path = None
        product.active = False
        product.availability = "HIDDEN"
        product.unavailable_reason = None
        product.version += 1
        audit(
            db,
            principal,
            "product.delete",
            "product",
            product.id,
            request_id(request),
            safe_diff={"active": False},
        )
    delete_product_image(image_path)
    return Response(status_code=204)


@router.get("/tables")
def list_tables(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_permission(principal, "tables:view")
    tables = db.scalars(
        select(DiningTable)
        .where(DiningTable.restaurant_id == principal.restaurant_id)
        .order_by(DiningTable.sort_order, DiningTable.label)
    )
    return envelope(request, [table_payload(db, table) for table in tables])


@router.post("/tables", status_code=201)
def create_table(
    request: Request, command: TableCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "tables:manage")
    with atomic(db):
        table = DiningTable(restaurant_id=principal.restaurant_id, **command.model_dump())
        db.add(table)
        try:
            db.flush()
        except IntegrityError as exc:
            raise DomainError(409, "TABLE_CONFLICT", "Etiqueta da mesa já existe.") from exc
        audit(db, principal, "table.create", "table", table.id, request_id(request))
        payload = table_payload(db, table)
    return envelope(request, payload, 201)


@router.post("/tables/{table_id}/sessions", status_code=201)
def create_table_session(
    request: Request, table_id: str, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    return envelope(request, open_table_session(db, principal, table_id, request_id(request)), 201)


@router.get("/checks/active")
def list_active_checks(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_permission(principal, "tables:view")
    tables = db.scalars(
        select(DiningTable)
        .join(TableSession, TableSession.table_id == DiningTable.id)
        .where(
            DiningTable.restaurant_id == principal.restaurant_id,
            TableSession.state == "OPEN",
        )
        .order_by(TableSession.opened_at)
    )
    return envelope(request, [table_payload(db, table) for table in tables])


@router.post("/checks", status_code=201)
def create_check_endpoint(
    request: Request, command: CheckCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    return envelope(
        request,
        create_check(db, principal, command.table_label, request_id(request)),
        201,
    )


@router.get("/table-sessions/{session_id}")
def get_table_session(
    request: Request, session_id: str, principal: PrincipalDep, db: Db
) -> Response:
    table_session = db.get(TableSession, session_id)
    if table_session is None or table_session.restaurant_id != principal.restaurant_id:
        raise DomainError(404, "SESSION_NOT_FOUND", "Sessão não encontrada.")
    require_session_scope(db, principal, table_session, "tables:view")
    table = db.get(DiningTable, table_session.table_id)
    orders = db.scalars(
        select(Order).where(Order.session_id == session_id).order_by(Order.created_at.desc())
    )
    return envelope(
        request,
        {
            "id": table_session.id,
            "check_id": table_session.id,
            "table_label": table.label if table else "?",
            "state": table_session.state,
            "state_label": "Em atendimento" if table_session.state == "OPEN" else "Encerrado",
            "version": table_session.version,
            "orders": [serialize_order(db, order) for order in orders],
        },
    )


@router.post("/table-sessions/{session_id}/transfer")
def transfer_session(
    request: Request, session_id: str, command: TransferCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    data = transfer_table_session(
        db,
        principal,
        session_id,
        command.to_user_id,
        command.expected_version,
        command.reason,
        request_id(request),
    )
    return envelope(request, data)


@router.get("/table-sessions/{session_id}/assignees")
def transfer_assignees(
    request: Request, session_id: str, principal: PrincipalDep, db: Db
) -> Response:
    table_session = db.get(TableSession, session_id)
    if table_session is None or table_session.restaurant_id != principal.restaurant_id:
        raise DomainError(404, "SESSION_NOT_FOUND", "Sessão não encontrada.")
    require_session_scope(db, principal, table_session, "tables:transfer")
    users = db.scalars(
        select(User).where(
            User.restaurant_id == principal.restaurant_id,
            User.active.is_(True),
            User.deleted_at.is_(None),
        ).order_by(User.display_name)
    )
    eligible = [
        user_payload(db, user)
        for user in users
        if (role := db.get(Role, user.role_id)) and "tables:view" in role.permissions
    ]
    return envelope(request, eligible)


@router.post("/table-sessions/{session_id}/close")
def close_session(
    request: Request, session_id: str, command: VersionCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "tables:close")
    if not internet_available():
        raise DomainError(
            409,
            "INTERNET_REQUIRED",
            "O fechamento exige conexão com a internet para a comunicação fiscal.",
        )
    with atomic(db):
        table_session = db.get(TableSession, session_id)
        if table_session is None or table_session.restaurant_id != principal.restaurant_id:
            raise DomainError(404, "SESSION_NOT_FOUND", "Sessão não encontrada.")
        require_session_scope(db, principal, table_session, "tables:close")
        if table_session.version != command.expected_version:
            raise DomainError(412, "VERSION_MISMATCH", "A sessão mudou.")
        pending = db.scalar(
            select(Order.id)
            .join(OrderItem)
            .where(
                Order.session_id == session_id,
                OrderItem.status.not_in(["DELIVERED", "CANCELLED"]),
            )
        )
        if pending:
            raise DomainError(409, "PENDING_ITEMS", "Existem itens pendentes na sessão.")
        table_session.state = "CLOSED"
        table_session.closed_at = utcnow()
        table_session.closed_by = principal.user_id
        table_session.version += 1
        table = db.get(DiningTable, table_session.table_id)
        if table and table.is_dynamic:
            table.active = False
        audit(
            db,
            principal,
            "table_session.close",
            "table_session",
            table_session.id,
            request_id(request),
        )
        payload = {
            "id": table_session.id,
            "check_id": table_session.id,
            "state": table_session.state,
            "state_label": "Encerrado",
            "version": table_session.version,
        }
    return envelope(request, payload)


@router.get("/orders")
def list_orders(
    request: Request,
    principal: PrincipalDep,
    db: Db,
    session_id: str | None = None,
    limit: int = 30,
) -> Response:
    require_permission(principal, "orders:view")
    limit = min(max(limit, 1), 100)
    statement = (
        select(Order)
        .where(Order.restaurant_id == principal.restaurant_id)
        .order_by(Order.created_at.desc())
        .limit(limit)
    )
    if session_id:
        table_session = db.get(TableSession, session_id)
        if table_session is None:
            raise DomainError(404, "SESSION_NOT_FOUND", "Sessão não encontrada.")
        require_session_scope(db, principal, table_session, "orders:view")
        statement = statement.where(Order.session_id == session_id)
    elif not principal.has("tables:manage"):
        statement = statement.where(Order.created_by == principal.user_id)
    return envelope(
        request,
        {"data": [serialize_order(db, row) for row in db.scalars(statement)], "next_cursor": None},
    )


@router.post("/orders", status_code=201)
def post_order(
    request: Request,
    command: CreateOrderCommand,
    principal: PrincipalDep,
    db: Db,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    csrf(request, principal)
    if not idempotency_key or not 8 <= len(idempotency_key) <= 128:
        raise DomainError(422, "IDEMPOTENCY_KEY_REQUIRED", "Idempotency-Key válida é obrigatória.")
    data, response_status = create_order(
        db, principal, command, idempotency_key, request_id(request)
    )
    return envelope(request, data, response_status)


@router.get("/orders/{order_id}")
def get_order(request: Request, order_id: str, principal: PrincipalDep, db: Db) -> Response:
    require_permission(principal, "orders:view")
    order = db.get(Order, order_id)
    if order is None or order.restaurant_id != principal.restaurant_id:
        raise DomainError(404, "ORDER_NOT_FOUND", "Pedido não encontrado.")
    table_session = db.get(TableSession, order.session_id)
    if table_session is None:
        raise DomainError(404, "ORDER_NOT_FOUND", "Pedido não encontrado.")
    require_session_scope(db, principal, table_session, "orders:view")
    return envelope(request, serialize_order(db, order))


@router.post("/orders/{order_id}/items/{item_id}/cancel")
def post_cancel(
    request: Request,
    order_id: str,
    item_id: str,
    command: CancelCommand,
    principal: PrincipalDep,
    db: Db,
) -> Response:
    csrf(request, principal)
    return envelope(
        request,
        cancel_item(
            db,
            principal,
            order_id,
            item_id,
            command.expected_version,
            command.reason,
            request_id(request),
        ),
    )


@router.post("/orders/{order_id}/items/{item_id}/deliver")
def post_deliver(
    request: Request,
    order_id: str,
    item_id: str,
    command: VersionCommand,
    principal: PrincipalDep,
    db: Db,
) -> Response:
    csrf(request, principal)
    return envelope(
        request,
        deliver_item(
            db, principal, order_id, item_id, command.expected_version, request_id(request)
        ),
    )


@router.get("/kitchen/tickets")
def list_tickets(
    request: Request, principal: PrincipalDep, db: Db, station_id: str | None = None
) -> Response:
    require_permission(principal, "kitchen:view")
    statement = select(KitchenTicket).order_by(KitchenTicket.created_at)
    if station_id:
        require_station_scope(principal, station_id, "kitchen:view")
        statement = statement.where(KitchenTicket.station_id == station_id)
    elif not principal.has("tables:manage"):
        if not principal.station_id:
            raise DomainError(403, "STATION_SCOPE_DENIED", "Setor não atribuído.")
        statement = statement.where(KitchenTicket.station_id == principal.station_id)
    return envelope(request, [ticket_payload(db, ticket) for ticket in db.scalars(statement)])


@router.post("/kitchen/tickets/{ticket_id}/start")
def post_ticket_start(
    request: Request, ticket_id: str, command: KitchenCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    return envelope(
        request,
        start_ticket(
            db,
            principal,
            ticket_id,
            command.expected_version,
            command.command_id,
            request_id(request),
        ),
    )


@router.post("/kitchen/tickets/{ticket_id}/items/{item_id}/ready")
def post_ticket_item_ready(
    request: Request,
    ticket_id: str,
    item_id: str,
    command: KitchenCommand,
    principal: PrincipalDep,
    db: Db,
) -> Response:
    csrf(request, principal)
    return envelope(
        request,
        ready_ticket_item(
            db,
            principal,
            ticket_id,
            item_id,
            command.expected_version,
            command.command_id,
            request_id(request),
        ),
    )


@router.get("/notifications")
def list_notifications(
    request: Request, principal: PrincipalDep, db: Db, unread_only: bool = False
) -> Response:
    statement = (
        select(Notification)
        .where(Notification.recipient_id == principal.user_id)
        .order_by(Notification.created_at.desc())
    )
    if unread_only:
        statement = statement.where(Notification.read_at.is_(None))
    notifications: list[dict[str, Any]] = []
    for item in db.scalars(statement):
        order = db.get(Order, item.order_id)
        table_session = db.get(TableSession, order.session_id) if order else None
        table = db.get(DiningTable, table_session.table_id) if table_session else None
        notifications.append(
            {
                "id": item.id,
                "type": item.type,
                "order_id": item.order_id,
                "item_id": item.item_id,
                "table_label": table.label if table else None,
                "payload": item.payload_json,
                "created_at": item.created_at.isoformat(),
                "read_at": item.read_at.isoformat() if item.read_at else None,
            }
        )
    return envelope(request, notifications)


@router.post("/notifications/{notification_id}/read", status_code=204)
def read_notification(
    request: Request, notification_id: str, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    with atomic(db):
        notification = db.get(Notification, notification_id)
        if notification is None or notification.recipient_id != principal.user_id:
            raise DomainError(404, "NOTIFICATION_NOT_FOUND", "Notificação não encontrada.")
        notification.read_at = notification.read_at or utcnow()
    return Response(status_code=204)


def _private_or_loopback(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
        return address.is_private or address.is_loopback
    except ValueError:
        return host.endswith(".local") or host == "localhost"


@router.get("/printers")
def list_printers(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_admin(principal)
    printers = db.scalars(
        select(Printer)
        .where(Printer.restaurant_id == principal.restaurant_id)
        .order_by(Printer.name)
    )
    return envelope(
        request,
        [
            {
                "id": printer.id,
                "name": printer.name,
                "host": printer.host,
                "port": printer.port,
                "active": printer.active,
                "timeout_ms": printer.timeout_ms,
            }
            for printer in printers
        ],
    )


@router.get("/printers/selectable")
def list_selectable_printers(request: Request, principal: PrincipalDep, db: Db) -> Response:
    # Retorna somente identificador e nome, necessários para a leitura do
    # catálogo. Endereços e configuração das impressoras continuam restritos
    # aos administradores no endpoint administrativo.
    require_permission(principal, "products:read")
    printers = db.scalars(
        select(Printer)
        .where(Printer.restaurant_id == principal.restaurant_id, Printer.active.is_(True))
        .order_by(Printer.name)
    )
    return envelope(request, [{"id": printer.id, "name": printer.name} for printer in printers])


@router.post("/printers", status_code=201)
def create_printer(
    request: Request, command: PrinterCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_admin(principal)
    if not _private_or_loopback(command.host):
        raise DomainError(
            422, "PRINTER_HOST_FORBIDDEN", "Impressora deve usar endereço local permitido."
        )
    with atomic(db):
        printer = Printer(restaurant_id=principal.restaurant_id, **command.model_dump())
        db.add(printer)
        try:
            db.flush()
        except IntegrityError as exc:
            raise DomainError(409, "PRINTER_CONFLICT", "Impressora já existe.") from exc
        audit(db, principal, "printer.create", "printer", printer.id, request_id(request))
        payload = {
            "id": printer.id,
            "name": printer.name,
            "host": printer.host,
            "port": printer.port,
        }
    return envelope(request, payload, 201)


@router.post("/stations/{station_id}/printer-routes", status_code=201)
def create_station_printer_route(
    request: Request,
    station_id: str,
    command: StationPrinterCommand,
    principal: PrincipalDep,
    db: Db,
) -> Response:
    csrf(request, principal)
    require_admin(principal)
    with atomic(db):
        station = db.get(KitchenStation, station_id)
        printer = db.get(Printer, command.printer_id)
        if (
            station is None
            or station.restaurant_id != principal.restaurant_id
            or printer is None
            or printer.restaurant_id != principal.restaurant_id
        ):
            raise DomainError(422, "INVALID_PRINTER_ROUTE", "Setor ou impressora inválido.")
        route = StationPrinter(station_id=station.id, printer_id=printer.id, kind=command.kind)
        db.add(route)
        try:
            db.flush()
        except IntegrityError as exc:
            raise DomainError(
                409, "PRINTER_ROUTE_CONFLICT", "Rota de impressão já existe."
            ) from exc
        audit(
            db,
            principal,
            "station_printer.create",
            "station_printer",
            route.id,
            request_id(request),
        )
        payload = {
            "id": route.id,
            "station_id": route.station_id,
            "printer_id": route.printer_id,
            "kind": route.kind,
        }
    return envelope(request, payload, 201)


@router.post("/printers/{printer_id}/test", status_code=202)
def test_printer(request: Request, printer_id: str, principal: PrincipalDep, db: Db) -> Response:
    csrf(request, principal)
    require_admin(principal)
    with atomic(db):
        printer = db.get(Printer, printer_id)
        if printer is None or printer.restaurant_id != principal.restaurant_id:
            raise DomainError(404, "PRINTER_NOT_FOUND", "Impressora não encontrada.")
        job = PrintJob(
            restaurant_id=principal.restaurant_id,
            printer_id=printer.id,
            kind="TEST_PAGE",
            payload_snapshot_json={
                "order_id": "TESTE",
                "ticket_id": "TESTE",
                "items": ["Página de teste"],
            },
            dedupe_key=f"printer-test:{printer.id}:{new_id('job')}",
        )
        db.add(job)
        db.flush()
        audit(db, principal, "printer.test", "print_job", job.id, request_id(request))
        payload = {"id": job.id, "status": job.status}
    return envelope(request, payload, 202)


@router.get("/devices")
def list_devices(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_admin(principal)
    devices = db.scalars(
        select(AllowedDevice)
        .where(AllowedDevice.restaurant_id == principal.restaurant_id)
        .order_by(AllowedDevice.label)
    )
    return envelope(
        request,
        [
            {
                "id": device.id,
                "label": device.label,
                "ip_address": device.ip_address,
                "active": device.active,
                "created_at": device.created_at.isoformat(),
            }
            for device in devices
        ],
    )


@router.post("/devices", status_code=201)
def create_device(
    request: Request, command: DeviceCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_admin(principal)
    try:
        address = ipaddress.ip_address(command.ip_address)
    except ValueError as exc:
        raise DomainError(
            422, "INVALID_DEVICE_IP", "Informe um endereço IPv4 ou IPv6 válido."
        ) from exc
    if not address.is_private and not address.is_loopback:
        raise DomainError(
            422, "DEVICE_IP_FORBIDDEN", "Cadastre somente IPs privados da rede local."
        )
    with atomic(db):
        device = AllowedDevice(
            restaurant_id=principal.restaurant_id,
            label=command.label,
            ip_address=str(address),
        )
        db.add(device)
        try:
            db.flush()
        except IntegrityError as exc:
            raise DomainError(409, "DEVICE_CONFLICT", "Este IP já está cadastrado.") from exc
        audit(db, principal, "device.create", "allowed_device", device.id, request_id(request))
        payload = {
            "id": device.id,
            "label": device.label,
            "ip_address": device.ip_address,
            "active": True,
        }
    return envelope(request, payload, 201)


@router.patch("/devices/{device_id}")
def patch_device(request: Request, device_id: str, principal: PrincipalDep, db: Db) -> Response:
    csrf(request, principal)
    require_admin(principal)
    with atomic(db):
        device = db.get(AllowedDevice, device_id)
        if device is None or device.restaurant_id != principal.restaurant_id:
            raise DomainError(404, "DEVICE_NOT_FOUND", "Dispositivo não encontrado.")
        device.active = not device.active
        audit(db, principal, "device.toggle", "allowed_device", device.id, request_id(request))
        payload = {"id": device.id, "active": device.active}
    return envelope(request, payload)


@router.get("/backups")
def list_backups(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_admin(principal)
    rows = db.scalars(
        select(BackupRecord)
        .where(BackupRecord.restaurant_id == principal.restaurant_id)
        .order_by(BackupRecord.created_at.desc())
        .limit(100)
    )
    return envelope(
        request,
        [
            {
                "id": row.id,
                "database_file": row.database_file,
                "manifest_file": row.manifest_file,
                "database_engine": row.database_engine,
                "sha256": row.sha256,
                "verified_at": row.verified_at.isoformat(),
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
    )


@router.post("/backups", status_code=201)
def run_backup(request: Request, principal: PrincipalDep, db: Db) -> Response:
    csrf(request, principal)
    require_admin(principal)
    backup_dir = settings.data_dir / "backups"
    try:
        result = create_backup(backup_dir)
    except RuntimeError as exc:
        raise DomainError(503, "BACKUP_FAILED", str(exc)) from exc
    with atomic(db):
        record = BackupRecord(
            restaurant_id=principal.restaurant_id,
            database_file=result["database"],
            manifest_file=result["manifest"],
            database_engine=result["engine"],
            sha256=result["sha256"],
        )
        db.add(record)
        db.flush()
        audit(db, principal, "backup.create", "backup", record.id, request_id(request))
        payload = {"id": record.id, "database_file": record.database_file, "verified": True}
    return envelope(request, payload, 201)


@router.post("/backups/{backup_id}/verify")
def verify_backup(request: Request, backup_id: str, principal: PrincipalDep, db: Db) -> Response:
    csrf(request, principal)
    require_admin(principal)
    record = db.get(BackupRecord, backup_id)
    if record is None or record.restaurant_id != principal.restaurant_id:
        raise DomainError(404, "BACKUP_NOT_FOUND", "Backup não encontrado.")
    path = settings.data_dir / "backups" / record.database_file
    if not path.is_file() or sha256(path) != record.sha256:
        raise DomainError(409, "BACKUP_INVALID", "Arquivo ausente ou hash inválido.")
    try:
        verify_backup_file(path, record.database_engine)
    except RuntimeError as exc:
        raise DomainError(409, "BACKUP_INVALID", "A verificação de integridade falhou.") from exc
    with atomic(db):
        record.verified_at = datetime.now(UTC)
        audit(db, principal, "backup.verify", "backup", record.id, request_id(request))
    return envelope(request, {"id": record.id, "verified": True})


@router.get("/print-jobs")
def list_print_jobs(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_permission(principal, "printers:view")
    jobs = db.scalars(
        select(PrintJob)
        .where(PrintJob.restaurant_id == principal.restaurant_id)
        .order_by(PrintJob.created_at.desc())
        .limit(100)
    )
    return envelope(
        request,
        [
            {
                "id": job.id,
                "ticket_id": job.ticket_id,
                "status": job.status,
                "attempts": job.attempts,
                "last_error": job.last_error,
                "created_at": job.created_at.isoformat(),
                "original_job_id": job.original_job_id,
            }
            for job in jobs
        ],
    )


@router.post("/print-jobs/{job_id}/retry", status_code=202)
def retry_print_job(
    request: Request, job_id: str, command: ReprintCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "printers:retry")
    with atomic(db):
        job = db.get(PrintJob, job_id)
        if job is None or job.restaurant_id != principal.restaurant_id:
            raise DomainError(404, "PRINT_JOB_NOT_FOUND", "Job de impressão não encontrado.")
        if job.status == "UNCERTAIN":
            raise DomainError(409, "PRINT_UNCERTAIN", "Use reimpressão explícita para job incerto.")
        job.status = "PENDING"
        job.next_attempt_at = utcnow()
        job.last_error = None
        audit(
            db,
            principal,
            "print_job.retry",
            "print_job",
            job.id,
            request_id(request),
            reason=command.reason,
        )
    return envelope(request, {"id": job_id, "status": "PENDING"}, 202)


@router.post("/print-jobs/{job_id}/reprint", status_code=201)
def reprint_job(
    request: Request, job_id: str, command: ReprintCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_permission(principal, "printers:reprint")
    with atomic(db):
        previous = db.get(PrintJob, job_id)
        if previous is None or previous.restaurant_id != principal.restaurant_id:
            raise DomainError(404, "PRINT_JOB_NOT_FOUND", "Job de impressão não encontrado.")
        job = PrintJob(
            restaurant_id=previous.restaurant_id,
            ticket_id=previous.ticket_id,
            printer_id=previous.printer_id,
            kind=previous.kind,
            payload_snapshot_json=previous.payload_snapshot_json,
            original_job_id=previous.id,
            reprint_reason=command.reason,
            dedupe_key=f"reprint:{previous.id}:{new_id('r')}",
        )
        db.add(job)
        db.flush()
        audit(
            db,
            principal,
            "print_job.reprint",
            "print_job",
            job.id,
            request_id(request),
            reason=command.reason,
        )
        payload = {"id": job.id, "status": job.status, "original_job_id": previous.id}
    return envelope(request, payload, 201)


def fiscal_settings_payload(db: Session, restaurant_id: str) -> dict[str, Any]:
    settings_row = db.scalar(
        select(FiscalSettings).where(FiscalSettings.restaurant_id == restaurant_id)
    )
    readiness = fiscal_readiness(db, restaurant_id)
    return {
        "configured": settings_row is not None,
        "enabled": bool(settings_row and settings_row.enabled),
        "environment": settings_row.environment if settings_row else "HOMOLOGACAO",
        "state_code": settings_row.state_code if settings_row else "CE",
        "cnpj": settings_row.cnpj if settings_row else None,
        "state_registration": settings_row.state_registration if settings_row else None,
        "legal_name": settings_row.legal_name if settings_row else None,
        "trade_name": settings_row.trade_name if settings_row else None,
        "municipality_code": settings_row.municipality_code if settings_row else None,
        "address": settings_row.address_json if settings_row else {},
        "tax_regime": settings_row.tax_regime if settings_row else None,
        "series": settings_row.series if settings_row else 1,
        "next_number": settings_row.next_number if settings_row else 1,
        "ready_for_activation": readiness.ready,
        "readiness_issues": readiness.issues,
        "secrets_configured": False,
        "transmission_notice": (
            "Transmissão NFC-e permanece desativada até homologação e ativação controlada."
        ),
    }


def fiscal_document_payload(document: FiscalDocument) -> dict[str, Any]:
    return {
        "id": document.id,
        "check_id": document.session_id,
        "environment": document.environment,
        "series": document.series,
        "number": document.number,
        "status": document.status,
        "total_cents": document.total_cents,
        "access_key": document.access_key,
        "authorization_protocol": document.authorization_protocol,
        "cancellation_reason": document.cancellation_reason,
        "created_at": document.created_at.isoformat(),
        "authorized_at": document.authorized_at.isoformat() if document.authorized_at else None,
        "cancelled_at": document.cancelled_at.isoformat() if document.cancelled_at else None,
    }


@router.get("/fiscal/settings")
def get_fiscal_settings(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_admin(principal)
    return envelope(request, fiscal_settings_payload(db, principal.restaurant_id))


@router.put("/fiscal/settings")
def put_fiscal_settings(
    request: Request, command: FiscalSettingsCommand, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_admin(principal)
    with atomic(db):
        settings_row = db.scalar(
            select(FiscalSettings).where(FiscalSettings.restaurant_id == principal.restaurant_id)
        )
        values = command.model_dump()
        values["address_json"] = values.pop("address")
        if settings_row is None:
            settings_row = FiscalSettings(restaurant_id=principal.restaurant_id, **values)
            db.add(settings_row)
        else:
            for field, value in values.items():
                setattr(settings_row, field, value)
            # Nunca habilitar transmissão por formulário: requer procedimento seguro externo.
            settings_row.enabled = False
        db.flush()
        audit(
            db,
            principal,
            "fiscal.settings_update",
            "fiscal_settings",
            settings_row.id,
            request_id(request),
        )
        payload = fiscal_settings_payload(db, principal.restaurant_id)
    return envelope(request, payload)


@router.get("/fiscal/documents")
def list_fiscal_documents(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_admin(principal)
    rows = db.scalars(
        select(FiscalDocument)
        .where(FiscalDocument.restaurant_id == principal.restaurant_id)
        .order_by(FiscalDocument.created_at.desc())
        .limit(100)
    )
    return envelope(request, [fiscal_document_payload(row) for row in rows])


@router.post("/fiscal/checks/{session_id}/draft", status_code=201)
def create_fiscal_draft(
    request: Request, session_id: str, principal: PrincipalDep, db: Db
) -> Response:
    csrf(request, principal)
    require_admin(principal)
    with atomic(db):
        document = build_draft(db, principal.restaurant_id, session_id)
        audit(
            db,
            principal,
            "fiscal.draft_create",
            "fiscal_document",
            document.id,
            request_id(request),
        )
        payload = fiscal_document_payload(document)
    return envelope(request, payload, 201)


@router.post("/fiscal/documents/{document_id}/authorize")
def authorize_fiscal_document(
    request: Request, document_id: str, principal: PrincipalDep, db: Db
) -> Response:
    """Entrada futura para NFeAutorização; nunca envia enquanto desativado."""
    csrf(request, principal)
    require_admin(principal)
    settings_row = db.scalar(
        select(FiscalSettings).where(FiscalSettings.restaurant_id == principal.restaurant_id)
    )
    require_transmission_enabled(settings_row)
    raise DomainError(501, "FISCAL_GATEWAY_NOT_CONFIGURED", "Gateway fiscal não configurado.")


@router.post("/fiscal/documents/{document_id}/cancel")
def cancel_fiscal_document(
    request: Request,
    document_id: str,
    command: FiscalCancellationCommand,
    principal: PrincipalDep,
    db: Db,
) -> Response:
    """Entrada futura para evento 110111; preserva a trava de transmissão."""
    csrf(request, principal)
    require_admin(principal)
    settings_row = db.scalar(
        select(FiscalSettings).where(FiscalSettings.restaurant_id == principal.restaurant_id)
    )
    require_transmission_enabled(settings_row)
    raise DomainError(501, "FISCAL_GATEWAY_NOT_CONFIGURED", "Gateway fiscal não configurado.")


@router.get("/analytics/overview")
def analytics_overview(
    request: Request, principal: PrincipalDep, db: Db, report_date: date | None = None
) -> Response:
    return envelope(request, overview(db, principal, report_date))


@router.get("/analytics/productivity")
def analytics_productivity(
    request: Request, principal: PrincipalDep, db: Db, report_date: date | None = None
) -> Response:
    return envelope(request, productivity_report(db, principal, report_date))


@router.get("/analytics/checks")
def analytics_checks(
    request: Request, principal: PrincipalDep, db: Db, report_date: date | None = None
) -> Response:
    return envelope(request, check_history_list(db, principal, report_date))


@router.get("/analytics/checks/{check_id}")
def analytics_check_detail(
    request: Request, check_id: str, principal: PrincipalDep, db: Db
) -> Response:
    return envelope(request, check_history_detail(db, principal, check_id))


@router.get("/health/live")
def health_live(request: Request) -> Response:
    return envelope(request, {"status": "live"})


@router.get("/system/connectivity")
def system_connectivity(request: Request, principal: PrincipalDep) -> Response:
    """Expõe separadamente a saúde local e o alcance externo do servidor."""
    return envelope(
        request,
        {
            "server_online": True,
            "internet_online": internet_available(),
        },
    )


@router.get("/health/ready")
def health_ready(request: Request, principal: PrincipalDep, db: Db) -> Response:
    require_permission(principal, "system:diagnose")
    db.execute(select(1))
    return envelope(request, {"status": "ready", "database": "ok"})
