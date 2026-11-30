"""Preparação segura para NFC-e (modelo 65).

Este módulo não transmite documentos enquanto a integração fiscal estiver
desativada. Ele centraliza validações e snapshots para que a habilitação futura
use uma fronteira única, auditável e testável.
"""

from __future__ import annotations

from dataclasses import dataclass
from xml.etree.ElementTree import Element, SubElement, tostring

from sqlalchemy import select
from sqlalchemy.orm import Session

from pdv.models import FiscalDocument, FiscalSettings, Order, OrderItem, Product, TableSession
from pdv.services import DomainError


@dataclass(frozen=True)
class FiscalReadiness:
    ready: bool
    issues: list[str]


def fiscal_readiness(db: Session, restaurant_id: str) -> FiscalReadiness:
    settings = db.scalar(
        select(FiscalSettings).where(FiscalSettings.restaurant_id == restaurant_id)
    )
    issues: list[str] = []
    if settings is None:
        issues.append("Cadastre os dados não sigilosos do emitente.")
        return FiscalReadiness(False, issues)
    for label, value in (
        ("CNPJ", settings.cnpj),
        ("Inscrição estadual", settings.state_registration),
        ("Razão social", settings.legal_name),
        ("Código IBGE do município", settings.municipality_code),
        ("Regime tributário", settings.tax_regime),
    ):
        if not value:
            issues.append(f"Informe {label}.")
    if not settings.address_json:
        issues.append("Informe o endereço do emitente.")
    products = db.scalars(
        select(Product).where(Product.restaurant_id == restaurant_id, Product.active.is_(True))
    )
    for product in products:
        if not product.ncm or not product.cfop or not product.cst_csosn:
            issues.append(f"Complete NCM, CFOP e CST/CSOSN do item “{product.name}”.")
    # Certificado/CSC são segredos deliberadamente fora do banco.
    return FiscalReadiness(not issues, issues)


def build_draft(db: Session, restaurant_id: str, session_id: str) -> FiscalDocument:
    readiness = fiscal_readiness(db, restaurant_id)
    if not readiness.ready:
        raise DomainError(
            409,
            "FISCAL_CONFIGURATION_INCOMPLETE",
            "Complete a configuraÃ§Ã£o fiscal antes de gerar a minuta NFC-e.",
            {"issues": readiness.issues},
        )
    settings = db.scalar(
        select(FiscalSettings).where(FiscalSettings.restaurant_id == restaurant_id)
    )
    if settings is None:
        raise DomainError(
            409, "FISCAL_CONFIGURATION_INCOMPLETE", "Configure os dados fiscais antes."
        )
    session = db.get(TableSession, session_id)
    if session is None or session.restaurant_id != restaurant_id:
        raise DomainError(404, "CHECK_NOT_FOUND", "Check não encontrado.")
    existing = db.scalar(select(FiscalDocument).where(FiscalDocument.session_id == session.id))
    if existing:
        return existing
    orders = list(db.scalars(select(Order).where(Order.session_id == session.id)))
    items = list(
        db.scalars(
            select(OrderItem)
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.session_id == session.id, OrderItem.status != "CANCELLED")
        )
    )
    if not orders or not items:
        raise DomainError(409, "FISCAL_EMPTY_CHECK", "O check não possui itens faturáveis.")
    missing = [
        item.product_name_snapshot
        for item in items
        if not item.fiscal_snapshot_json.get("ncm")
        or not item.fiscal_snapshot_json.get("cfop")
        or not item.fiscal_snapshot_json.get("cst_csosn")
    ]
    if missing:
        raise DomainError(
            409,
            "FISCAL_PRODUCT_DATA_INCOMPLETE",
            "Itens sem NCM, CFOP ou CST/CSOSN não podem gerar NFC-e.",
            {"products": sorted(set(missing))},
        )
    root = Element("NFe", {"versao": "4.00"})
    info = SubElement(root, "infNFe", {"versao": "4.00"})
    ide = SubElement(info, "ide")
    SubElement(ide, "mod").text = "65"
    SubElement(ide, "serie").text = str(settings.series)
    SubElement(ide, "nNF").text = str(settings.next_number)
    emit = SubElement(info, "emit")
    SubElement(emit, "CNPJ").text = settings.cnpj or ""
    SubElement(emit, "xNome").text = settings.legal_name or ""
    for index, item in enumerate(items, start=1):
        fiscal = item.fiscal_snapshot_json
        det = SubElement(info, "det", {"nItem": str(index)})
        prod = SubElement(det, "prod")
        SubElement(prod, "cProd").text = item.product_id
        SubElement(prod, "xProd").text = item.product_name_snapshot
        SubElement(prod, "NCM").text = fiscal.get("ncm") or ""
        SubElement(prod, "CFOP").text = fiscal.get("cfop") or ""
        SubElement(prod, "uCom").text = fiscal.get("unit") or "UN"
        SubElement(prod, "qCom").text = str(item.quantity)
        SubElement(prod, "vUnCom").text = f"{item.unit_price_cents / 100:.2f}"
        SubElement(prod, "vProd").text = f"{item.line_total_cents / 100:.2f}"
        tax = SubElement(det, "imposto")
        SubElement(tax, "infAdic").text = (
            f"orig={fiscal.get('origin') or '0'}; cst_csosn={fiscal.get('cst_csosn')}"
        )
    total_cents = sum(item.line_total_cents for item in items)
    total = SubElement(info, "total")
    SubElement(total, "vNF").text = f"{total_cents / 100:.2f}"
    document = FiscalDocument(
        restaurant_id=restaurant_id,
        session_id=session.id,
        environment=settings.environment,
        series=settings.series,
        number=settings.next_number,
        total_cents=total_cents,
        status="DRAFT",
        xml_unsigned=tostring(root, encoding="unicode"),
    )
    settings.next_number += 1
    db.add(document)
    db.flush()
    return document


def require_transmission_enabled(settings: FiscalSettings | None) -> None:
    """Barreira deliberada: ativação requer credenciais e homologação externa."""
    if settings is None or not settings.enabled:
        raise DomainError(
            409,
            "FISCAL_TRANSMISSION_DISABLED",
            "Transmissão NFC-e está desativada nesta instalação.",
        )
