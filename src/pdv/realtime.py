from __future__ import annotations

import asyncio
from datetime import timedelta

from escpos.printer import Network  # type: ignore[import-untyped]
from fastapi import WebSocket
from sqlalchemy import select

from pdv.db import SessionLocal
from pdv.models import OutboxEvent, Printer, PrintJob, utcnow


class RealtimeHub:
    """Canal efêmero: o cliente sempre reconcilia por HTTP após receber um sinal."""

    def __init__(self) -> None:
        self._clients: dict[WebSocket, str] = {}

    async def connect(self, websocket: WebSocket, restaurant_id: str) -> None:
        await websocket.accept()
        self._clients[websocket] = restaurant_id

    def disconnect(self, websocket: WebSocket) -> None:
        self._clients.pop(websocket, None)

    async def signal_refresh(self, event_type: str, restaurant_id: str) -> None:
        dead: list[WebSocket] = []
        for client, client_restaurant_id in self._clients.items():
            if client_restaurant_id != restaurant_id:
                continue
            try:
                await client.send_json({"type": "refresh", "event_type": event_type})
            except Exception:
                dead.append(client)
        for client in dead:
            self.disconnect(client)


hub = RealtimeHub()


async def process_outbox_once() -> int:
    """Reivindica um evento persistido, notifica clientes e conclui o lease.

    O broadcast é deliberadamente somente um aviso; falhas não afetam a verdade no banco.
    """
    db = SessionLocal()
    try:
        now = utcnow()
        statement = (
            select(OutboxEvent)
            .where(
                OutboxEvent.status.in_(["PENDING", "CLAIMED"]),
                OutboxEvent.next_attempt_at <= now,
                (OutboxEvent.lease_until.is_(None) | (OutboxEvent.lease_until < now)),
            )
            .order_by(OutboxEvent.created_at)
            .limit(1)
        )
        if db.get_bind().dialect.name == "postgresql":
            statement = statement.with_for_update(skip_locked=True)
        event = db.scalar(statement)
        if event is None:
            return 0
        event.status = "CLAIMED"
        event.lease_owner = "web-process"
        event.lease_until = now + timedelta(seconds=30)
        event.attempts += 1
        db.commit()
        try:
            await hub.signal_refresh(event.event_type, event.restaurant_id)
            event.status = "PROCESSED"
            event.processed_at = utcnow()
            event.lease_until = None
            db.commit()
        except Exception as exc:
            event.status = "PENDING"
            event.lease_until = None
            event.last_error = type(exc).__name__
            event.next_attempt_at = utcnow() + timedelta(
                seconds=min(60, 2 ** min(event.attempts, 6))
            )
            db.commit()
        return 1
    finally:
        db.close()


def _send_escpos(host: str, port: int, timeout_ms: int, payload: dict[str, object]) -> None:
    """Adaptador isolado para a impressora TCP/IP; nunca é chamado em uma transação SQL."""
    printer = Network(host=host, port=port, timeout=timeout_ms / 1000)
    printer.open()
    try:
        items = payload.get("items", [])
        lines = "\n".join(f"- {item}" for item in items) if isinstance(items, list) else ""
        printer.set(align="center", bold=True)
        printer.text("COMANDA\n")
        printer.set(align="left", bold=False)
        printer.text(f"Pedido: {payload.get('order_id', '')}\n")
        printer.text(f"Ticket: {payload.get('ticket_id', '')}\n")
        printer.text(f"{lines}\n\n")
        printer.cut()
    finally:
        printer.close()


async def process_print_jobs_once() -> int:
    """Executa no máximo um job, com lease persistido e estado UNCERTAIN após timeout de envio."""
    db = SessionLocal()
    job_id: str | None = None
    try:
        now = utcnow()
        statement = (
            select(PrintJob)
            .where(
                PrintJob.status.in_(["PENDING", "CLAIMED"]),
                PrintJob.next_attempt_at <= now,
                (PrintJob.lease_until.is_(None) | (PrintJob.lease_until < now)),
            )
            .order_by(PrintJob.created_at)
            .limit(1)
        )
        if db.get_bind().dialect.name == "postgresql":
            statement = statement.with_for_update(skip_locked=True)
        job = db.scalar(statement)
        if job is None:
            return 0
        printer = db.get(Printer, job.printer_id)
        if printer is None or not printer.active:
            job.status = "FAILED"
            job.last_error = "Impressora inativa ou removida"
            db.commit()
            return 1
        job.status = "CLAIMED"
        job.lease_until = now + timedelta(seconds=30)
        job.attempts += 1
        job_id = job.id
        printer_config = (printer.host, printer.port, printer.timeout_ms)
        payload = job.payload_snapshot_json
        db.commit()
    finally:
        db.close()

    if job_id is None:
        return 0
    uncertain = False
    error: str | None = None
    try:
        await asyncio.to_thread(_send_escpos, *printer_config, payload)
    except TimeoutError:
        uncertain = True
        error = "Timeout após tentativa de envio; impressão física incerta"
    except Exception as exc:
        error = type(exc).__name__

    db = SessionLocal()
    try:
        job = db.get(PrintJob, job_id)
        if job is None:
            return 0
        job.lease_until = None
        if error is None:
            job.status = "SENT"
            job.sent_at = utcnow()
        elif uncertain:
            job.status = "UNCERTAIN"
            job.last_error = error
        elif job.attempts >= 3:
            job.status = "FAILED"
            job.last_error = error
        else:
            job.status = "PENDING"
            job.last_error = error
            job.next_attempt_at = utcnow() + timedelta(seconds=2**job.attempts)
        db.commit()
        return 1
    finally:
        db.close()


async def outbox_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        await process_outbox_once()
        await process_print_jobs_once()
        try:
            await asyncio.wait_for(stop.wait(), timeout=0.5)
        except TimeoutError:
            pass
