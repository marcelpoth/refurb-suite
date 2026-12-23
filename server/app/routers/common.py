from __future__ import annotations

from fastapi import Header, HTTPException

from ..config import settings
from ..models import Device
from ..services import pipeline


def require_agent_token(x_agent_token: str | None = Header(default=None)) -> None:
    if settings.agent_token and x_agent_token != settings.agent_token:
        raise HTTPException(status_code=401, detail="bad or missing X-Agent-Token")


def device_dict(dev: Device, full: bool = False) -> dict:
    d = {
        "asset_tag": dev.asset_tag, "serial": dev.serial, "manufacturer": dev.manufacturer, "model": dev.model,
        "product_name": dev.product_name, "chassis": dev.chassis, "status": dev.status, "grade": dev.grade,
        "grade_suggested": dev.grade_suggested, "lot": dev.lot, "purchase_price": dev.purchase_price,
        "sale_price": dev.sale_price, "cpu": dev.cpu, "ram_total_mb": dev.ram_total_mb,
        "storage_summary": dev.storage_summary, "gpu": dev.gpu, "screen": dev.screen,
        "battery_health": dev.battery_health, "has_tpm2": dev.has_tpm2, "win11_capable": dev.win11_capable,
        "oem_key_present": dev.oem_key_present, "windows_plan": dev.windows_plan, "windows_edition": dev.windows_edition,
        "windows_activation": dev.windows_activation, "medusa_product_id": dev.medusa_product_id,
        "created_at": dev.created_at, "updated_at": dev.updated_at, "last_seen_at": dev.last_seen_at,
        "report_url": dev.report_url,
    }
    if full:
        d["notes"] = dev.notes
        d["components"] = [{"id": c.id, "kind": c.kind, "vendor": c.vendor, "model": c.model, "serial": c.serial,
                            "size": c.size, "slot": c.slot, "health": c.health, "attributes": c.attributes}
                           for c in dev.components]
        d["wipes"] = [{"id": w.id, "drive_serial": w.drive_serial, "drive_model": w.drive_model, "status": w.status,
                       "method": w.method, "finished_at": w.finished_at, "source": w.source,
                       "has_pdf": bool(w.pdf_path)} for w in dev.wipes]
        d["tests"] = [{"id": t.id, "kind": t.kind, "status": t.status, "summary": t.summary,
                       "finished_at": t.finished_at, "created_at": t.created_at, "results": t.results} for t in dev.tests]
        d["events"] = [{"from": e.from_status, "to": e.to_status, "note": e.note, "actor": e.actor, "at": e.at}
                       for e in sorted(dev.events, key=lambda e: (e.at, e.id))]
        d["hardware"] = dev.hardware  # raw agent report, for troubleshooting
        d["plan"] = pipeline.summary(dev)
    return d
