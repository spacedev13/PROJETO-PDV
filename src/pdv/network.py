from __future__ import annotations

import ipaddress

from sqlalchemy import select

from pdv.config import settings
from pdv.db import SessionLocal
from pdv.models import AllowedDevice


def is_loopback_or_test(host: str | None) -> bool:
    if host in {None, "testclient"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def trusted_proxy(host: str | None) -> bool:
    """Aceita cabeçalhos encaminhados somente de redes explicitamente confiáveis."""
    if not host:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    for candidate in settings.trusted_proxy_ips.split(","):
        try:
            if address in ipaddress.ip_network(candidate.strip(), strict=False):
                return True
        except ValueError:
            continue
    return False


def forwarded_client_ip(host: str | None, forwarded_for: str | None) -> str | None:
    """Resolve IP do cliente sem aceitar spoofing direto de X-Forwarded-For."""
    if not trusted_proxy(host) or not forwarded_for:
        return host
    candidate = forwarded_for.split(",", 1)[0].strip()
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return host


def device_allowed(host: str | None) -> bool:
    """Nunca confia em X-Forwarded-For: o servidor não está atrás de proxy confiável."""
    if is_loopback_or_test(host):
        return True
    try:
        normalized = str(ipaddress.ip_address(host or ""))
    except ValueError:
        return False
    db = SessionLocal()
    try:
        return (
            db.scalar(
                select(AllowedDevice.id).where(
                    AllowedDevice.ip_address == normalized, AllowedDevice.active.is_(True)
                )
            )
            is not None
        )
    finally:
        db.close()
