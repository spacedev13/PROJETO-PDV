from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LoginCommand(Command):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=8, max_length=256)


class RoleCommand(Command):
    code: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,39}$")
    name: str = Field(min_length=2, max_length=80)
    permissions: list[str] = Field(min_length=1, max_length=80)
    station_id: str | None = None
    active: bool = True


class UserCommand(Command):
    username: str = Field(pattern=r"^[a-zA-Z0-9._-]{3,64}$")
    display_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=8, max_length=256)
    role_id: str


class UserPatch(Command):
    display_name: str | None = Field(default=None, min_length=2, max_length=120)
    role_id: str | None = None
    active: bool | None = None
    expected_version: int | None = Field(default=None, ge=1)


class PasswordResetCommand(Command):
    password: str = Field(min_length=8, max_length=256)


class StationCommand(Command):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,39}$")
    name: str = Field(min_length=2, max_length=80)
    target_seconds: int | None = Field(default=None, gt=0, le=86_400)


class GroupCommand(Command):
    name: str = Field(min_length=1, max_length=100)
    parent_id: str | None = None
    sort_order: int = Field(default=0, ge=0, le=10_000)
    active: bool = True


class OptionCommand(Command):
    name: str = Field(min_length=1, max_length=80)
    price_delta_cents: int = Field(default=0, ge=-100_000, le=100_000)
    active: bool = True
    sort_order: int = Field(default=0, ge=0, le=10_000)


class OptionGroupCommand(Command):
    name: str = Field(min_length=1, max_length=80)
    min_select: int = Field(default=0, ge=0, le=20)
    max_select: int = Field(default=1, ge=0, le=20)
    allow_quantity: bool = False
    options: list[OptionCommand] = Field(default_factory=list, max_length=50)

    @field_validator("max_select")
    @classmethod
    def max_at_least_min(cls, value: int, info: object) -> int:
        data = getattr(info, "data", {})
        if value < data.get("min_select", 0):
            raise ValueError("max_select deve ser maior ou igual a min_select")
        return value


class ProductOptionGroupCommand(Command):
    option_group_id: str
    min_override: int | None = Field(default=None, ge=0, le=20)
    max_override: int | None = Field(default=None, ge=0, le=20)


class ProductCommand(Command):
    group_id: str
    station_id: str
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    price_cents: int = Field(ge=0, le=10_000_000)
    availability: Literal["ACTIVE", "SOLD_OUT", "HIDDEN"] = "ACTIVE"
    unavailable_reason: str | None = Field(default=None, max_length=160)
    sort_order: int = Field(default=0, ge=0, le=10_000)
    option_groups: list[ProductOptionGroupCommand] = Field(default_factory=list, max_length=20)


class ProductPatch(Command):
    group_id: str | None = None
    station_id: str | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    price_cents: int | None = Field(default=None, ge=0, le=10_000_000)
    availability: Literal["ACTIVE", "SOLD_OUT", "HIDDEN"] | None = None
    unavailable_reason: str | None = Field(default=None, max_length=160)
    active: bool | None = None
    expected_version: int = Field(ge=1)


class TableCommand(Command):
    label: str = Field(min_length=1, max_length=30)
    sort_order: int = Field(default=0, ge=0, le=10_000)


class VersionCommand(Command):
    expected_version: int = Field(ge=1)


class TransferCommand(VersionCommand):
    to_user_id: str
    reason: str = Field(min_length=3, max_length=300)


class OptionSelection(Command):
    option_id: str
    quantity: int = Field(default=1, ge=1, le=20)


class OrderLineCommand(Command):
    product_id: str
    quantity: int = Field(ge=1, le=99)
    note: str | None = Field(default=None, max_length=500)
    options: list[OptionSelection] = Field(default_factory=list, max_length=50)


class CreateOrderCommand(Command):
    session_id: str
    items: list[OrderLineCommand] = Field(min_length=1, max_length=50)


class CancelCommand(VersionCommand):
    reason: str = Field(min_length=3, max_length=300)


class KitchenCommand(VersionCommand):
    command_id: str = Field(min_length=8, max_length=100)
    confirmed: bool = False


class PrinterCommand(Command):
    name: str = Field(min_length=2, max_length=80)
    host: str = Field(min_length=3, max_length=255)
    port: int = Field(default=9100, ge=1, le=65535)
    timeout_ms: int = Field(default=3000, ge=100, le=30_000)


class StationPrinterCommand(Command):
    printer_id: str
    kind: Literal["TICKET", "CONFERENCE"] = "TICKET"


class ReprintCommand(Command):
    reason: str = Field(min_length=3, max_length=300)
