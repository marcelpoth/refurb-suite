"""Refurb Suite inventory server."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import Base, SessionLocal, engine
from .routers import api, ui
from .services import wipe_import

log = logging.getLogger("refurb")


async def incoming_loop() -> None:
    while True:
        await asyncio.sleep(settings.incoming_scan_interval)
        try:
            with SessionLocal() as db:
                n = wipe_import.scan_incoming(db)
                if n:
                    log.info("imported %d files from incoming", n)
        except Exception:  # keep the loop alive whatever happens
            log.exception("incoming scan failed")


def migrate(engine) -> None:
    """Tiny in-place migrations for columns create_all cannot change on an existing database."""
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as conn:
        # components.size was INTEGER (32-bit) in the first release: a disk size in bytes overflows it
        conn.exec_driver_sql("ALTER TABLE components ALTER COLUMN size TYPE BIGINT")
        conn.exec_driver_sql("ALTER TABLE devices ADD COLUMN IF NOT EXISTS plan_json TEXT")
        conn.exec_driver_sql("ALTER TABLE devices ADD COLUMN IF NOT EXISTS medusa_po_item_id VARCHAR(64)")
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_devices_medusa_po_item_id ON devices (medusa_po_item_id)")
        conn.exec_driver_sql("ALTER TABLE devices ADD COLUMN IF NOT EXISTS report_token VARCHAR(32)")
        conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS ix_devices_report_token ON devices (report_token)")


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    migrate(engine)
    task = asyncio.create_task(incoming_loop()) if settings.incoming_scan_interval > 0 else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="Refurb Suite", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(Path(__file__).resolve().parent / "static")), name="static")
app.include_router(api.router)
app.include_router(api.agent_router)
app.include_router(ui.router)
