from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from nicegui import ui


def install_ui(app: FastAPI) -> None:
    static_dir = Path(__file__).parent / "ui_static"
    project_dir = Path(__file__).parents[2]
    app.mount("/assets", StaticFiles(directory=static_dir), name="assets")
    app.mount("/icons", StaticFiles(directory=project_dir / "icons"), name="icons")
    app.mount("/branding", StaticFiles(directory=project_dir / "Images"), name="branding")

    def root() -> None:
        ui.add_head_html(
            '<link rel="icon" type="image/png" href="/branding/SINO%20ANIMADO.png?v=1">'
        )
        ui.add_head_html('<link rel="stylesheet" href="/assets/styles.css">')
        ui.add_head_html('<script defer src="/assets/app.js"></script>')
        ui.html('<main id="app" aria-live="polite"><p class="loading">Carregando PDV…</p></main>')

    ui.run_with(
        app,
        root=root,
        title="PDV Restaurante",
        viewport="width=device-width, initial-scale=1, viewport-fit=cover",
        dark=False,
        tailwind=False,
        show_welcome_message=False,
    )
