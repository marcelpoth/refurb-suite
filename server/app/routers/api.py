"""JSON API: used by the Linux bench agent, the ShredOS post-wipe hook, WinPE and the Windows audit script."""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import STATUSES, Device, TestRun, WipeRecord, utcnow
from ..schemas import DeployPlan, DeviceCreate, DeviceUpdate, InventoryReport, StatusChange, TestReport, WindowsStatus
from ..services import devices as devsvc
from ..services import grading, medusa, wipe_import
from .common import device_dict, require_agent_token

router = APIRouter(prefix="/api")
agent_router = APIRouter(prefix="/api", dependencies=[Depends(require_agent_token)])


@router.get("/health")
def health():
    return {"ok": True, "company": settings.company_name, "time": utcnow()}


# ---------------------------------------------------------------- devices
@router.get("/devices")
def list_devices(db: Session = Depends(get_db), status: str | None = None, q: str | None = None,
                 lot: str | None = None, limit: int = 500):
    stmt = select(Device).order_by(Device.updated_at.desc()).limit(limit)
    if status:
        stmt = stmt.where(Device.status == status)
    if lot:
        stmt = stmt.where(Device.lot == lot)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Device.asset_tag.ilike(like) | Device.serial.ilike(like) | Device.model.ilike(like)
                          | Device.manufacturer.ilike(like) | Device.cpu.ilike(like))
    return [device_dict(d) for d in db.scalars(stmt)]


@router.post("/devices", status_code=201)
def create_device(body: DeviceCreate, db: Session = Depends(get_db)):
    if body.asset_tag and devsvc.get_by_tag(db, body.asset_tag):
        raise HTTPException(409, "asset tag already exists")
    dev = devsvc.create(db, actor="api", **body.model_dump())
    db.commit()
    return device_dict(dev, full=True)


@router.get("/devices/by-serial/{serial}")
def device_by_serial(serial: str, db: Session = Depends(get_db)):
    dev = devsvc.get_by_serial(db, serial)
    if not dev:
        raise HTTPException(404, "no device with that serial")
    return device_dict(dev, full=True)


@router.get("/devices/{tag}")
def get_device(tag: str, db: Session = Depends(get_db)):
    dev = devsvc.get_by_tag(db, tag)
    if not dev:
        raise HTTPException(404, "unknown asset tag")
    return device_dict(dev, full=True)


@router.patch("/devices/{tag}")
def update_device(tag: str, body: DeviceUpdate, db: Session = Depends(get_db)):
    dev = devsvc.get_by_tag(db, tag)
    if not dev:
        raise HTTPException(404, "unknown asset tag")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(dev, k, v)
    grading.refresh_suggestion(dev)
    db.commit()
    return device_dict(dev, full=True)


@router.post("/devices/{tag}/status")
def change_status(tag: str, body: StatusChange, db: Session = Depends(get_db)):
    if body.status not in STATUSES:
        raise HTTPException(400, f"status must be one of {STATUSES}")
    dev = devsvc.get_by_tag(db, tag)
    if not dev:
        raise HTTPException(404, "unknown asset tag")
    devsvc.set_status(db, dev, body.status, body.note, body.actor or "api")
    db.commit()
    return device_dict(dev)


@router.post("/devices/{tag}/medusa-draft")
def medusa_draft(tag: str, db: Session = Depends(get_db)):
    dev = devsvc.get_by_tag(db, tag)
    if not dev:
        raise HTTPException(404, "unknown asset tag")
    if not medusa.enabled():
        raise HTTPException(503, "Medusa export not configured")
    try:
        result = medusa.create_draft(dev)
    except Exception as exc:
        raise HTTPException(502, f"Medusa error: {exc}") from exc
    devsvc.set_status(db, dev, "listed", note=f"Draft product {result['id']} created in Medusa", actor="api")
    db.commit()
    return result


# ---------------------------------------------------------------- agent ingest
@agent_router.post("/ingest/inventory")
def ingest_inventory(report: InventoryReport, db: Session = Depends(get_db)):
    dev, created = devsvc.apply_inventory(db, report)
    db.commit()
    return {"asset_tag": dev.asset_tag, "created": created, "status": dev.status,
            "grade_suggested": dev.grade_suggested, "device": device_dict(dev)}


@agent_router.post("/ingest/test")
def ingest_test(report: TestReport, db: Session = Depends(get_db)):
    dev = devsvc.find(db, report.asset_tag, report.serial)
    if not dev:
        raise HTTPException(404, "unknown device: run inventory first or give an asset tag")
    run = TestRun(device_id=dev.id, kind=report.kind, status=report.status, started_at=report.started_at,
                  finished_at=report.finished_at or (utcnow() if report.status != "running" else None),
                  summary=report.summary, results_json=json.dumps(report.results, ensure_ascii=False, default=str))
    db.add(run)
    db.flush()
    db.refresh(dev)
    if report.status == "fail":
        devsvc.set_status(db, dev, "needs_repair", note=f"{report.kind} failed: {report.summary or ''}", actor="agent")
    elif report.status == "pass" and dev.status in ("inventoried", "wiped", "received", "needs_repair"):
        kinds_passed = {t.kind for t in dev.tests if t.status == "pass"} | {report.kind}
        if {"burnin", "functional"} <= kinds_passed:
            devsvc.set_status(db, dev, "tested", note="Burn-in and functional tests passed", actor="agent")
    grading.refresh_suggestion(dev)
    db.commit()
    return {"id": run.id, "asset_tag": dev.asset_tag, "status": dev.status, "grade_suggested": dev.grade_suggested}


@agent_router.put("/ingest/wipe-file")
@agent_router.post("/ingest/wipe-file")
async def ingest_wipe_file(request: Request, db: Session = Depends(get_db),
                           x_filename: str = Header(default="nwipe-upload.txt"),
                           x_system_serial: str | None = Header(default=None),
                           x_drive_serial: str | None = Header(default=None),
                           x_asset_tag: str | None = Header(default=None)):
    """Raw-body upload: works with busybox wget --post-file, which ShredOS has."""
    body = await request.body()
    if not body:
        raise HTTPException(400, "empty body")
    stored = wipe_import.store_file(body, x_filename)
    records = wipe_import.import_file(db, stored, source="post_wipe", system_serial=x_system_serial,
                                      drive_serial_hint=x_drive_serial, asset_tag=x_asset_tag)
    db.commit()
    return {"stored": stored.name, "records": [{"id": r.id, "drive_serial": r.drive_serial, "status": r.status,
                                                "matched_device": r.device.asset_tag if r.device else None} for r in records]}


@agent_router.post("/ingest/wipe-files")
async def ingest_wipe_files(files: list[UploadFile] = File(...), system_serial: str | None = Form(default=None),
                            asset_tag: str | None = Form(default=None), db: Session = Depends(get_db)):
    out = []
    for f in files:
        data = await f.read()
        stored = wipe_import.store_file(data, f.filename or "upload")
        for r in wipe_import.import_file(db, stored, source="upload", system_serial=system_serial, asset_tag=asset_tag):
            out.append({"id": r.id, "file": stored.name, "drive_serial": r.drive_serial, "status": r.status,
                        "matched_device": r.device.asset_tag if r.device else None})
    db.commit()
    return {"records": out}


@agent_router.post("/incoming/scan")
def scan_incoming(db: Session = Depends(get_db)):
    return {"imported": wipe_import.scan_incoming(db)}


@agent_router.post("/ingest/windows")
def ingest_windows(body: WindowsStatus, db: Session = Depends(get_db)):
    dev = devsvc.find(db, body.asset_tag, body.serial)
    if not dev:
        raise HTTPException(404, "unknown device")
    if body.edition:
        dev.windows_edition = body.edition
    if body.activation:
        dev.windows_activation = body.activation
    status_map = {"sealed": "pass", "failed": "fail"}
    run = TestRun(device_id=dev.id, kind=f"windows_{body.stage}", status=status_map.get(body.stage, "pass"),
                  finished_at=utcnow(), summary=f"Windows stage {body.stage}",
                  results_json=json.dumps(body.details, ensure_ascii=False, default=str))
    db.add(run)
    if body.stage == "sealed":
        dev.windows_installed_at = utcnow()
        devsvc.set_status(db, dev, "os_installed", note=f"Windows 11 {dev.windows_edition or ''} sealed, activation: {body.activation}", actor="winpe")
    elif body.stage == "failed":
        devsvc.set_status(db, dev, "needs_repair", note=f"Windows install failed: {body.details.get('error', '')}", actor="winpe")
    db.commit()
    return {"asset_tag": dev.asset_tag, "status": dev.status}


def _driver_folder(dev: Device) -> str | None:
    if not dev.manufacturer:
        return None
    vendor = dev.manufacturer.split()[0]
    model = dev.product_name or dev.model or "generic"
    return f"{re.sub(r'[^A-Za-z0-9]+', '_', vendor)}/{re.sub(r'[^A-Za-z0-9]+', '_', model)}".strip("_")


@agent_router.get("/deploy/plan", response_model=DeployPlan)
def deploy_plan(serial: str | None = None, asset_tag: str | None = None, force: bool = False,
                db: Session = Depends(get_db)):
    dev = devsvc.find(db, asset_tag, serial)
    if not dev:
        raise HTTPException(404, "unknown device: run the inventory boot entry first")
    plan = dev.windows_plan
    if plan == "none" and dev.oem_key_present:
        plan = "oem"
    proceed, reason = True, None
    if plan not in ("oem", "purchased"):
        proceed, reason = False, f"windows plan is '{plan}'; set it to oem or purchased in the inventory"
    elif dev.win11_capable is False and not force:
        proceed, reason = False, "machine does not meet Windows 11 requirements"
    elif dev.status in ("received", "needs_repair", "scrapped", "sold") and not force:
        proceed, reason = False, f"device status is '{dev.status}'; test it first or pass force=1"
    elif plan == "purchased" and not dev.windows_product_key:
        proceed, reason = False, "plan is 'purchased' but no product key entered"
    edition = dev.windows_edition or (None if plan == "oem" else settings.windows_default_edition)
    db.add(TestRun(device_id=dev.id, kind="windows_plan_requested", status="pass", finished_at=utcnow(),
                   summary=f"WinPE asked for plan: proceed={proceed} {reason or ''}"))
    db.commit()
    return DeployPlan(asset_tag=dev.asset_tag, hostname=dev.asset_tag.replace("-", ""), manufacturer=dev.manufacturer,
                      product_name=dev.product_name, plan=plan, edition=edition,
                      product_key=dev.windows_product_key if plan == "purchased" else None,
                      driver_folder=_driver_folder(dev), locale=settings.windows_locale, timezone=settings.windows_timezone,
                      company_name=settings.company_name, support_url=settings.support_url, proceed=proceed, reason=reason)


# ---------------------------------------------------------------- wipes
@router.get("/wipes/unmatched")
def unmatched_wipes(db: Session = Depends(get_db)):
    rows = db.scalars(select(WipeRecord).where(WipeRecord.device_id.is_(None)).order_by(WipeRecord.created_at.desc()))
    return [{"id": w.id, "drive_serial": w.drive_serial, "drive_model": w.drive_model, "status": w.status,
             "system_serial": w.system_serial, "created_at": w.created_at, "source": w.source} for w in rows]


@router.delete("/wipes/{wipe_id}")
def delete_wipe(wipe_id: int, db: Session = Depends(get_db)):
    w = db.get(WipeRecord, wipe_id)
    if not w:
        raise HTTPException(404, "wipe record not found")
    dev = w.device
    db.delete(w)
    db.flush()
    if dev:
        db.refresh(dev)
        devsvc.recompute_wipe_status(db, dev)
    db.commit()
    return {"deleted": wipe_id}


@router.post("/wipes/{wipe_id}/link")
def link_wipe(wipe_id: int, asset_tag: str = Query(...), component_id: int | None = None, db: Session = Depends(get_db)):
    w = db.get(WipeRecord, wipe_id)
    dev = devsvc.get_by_tag(db, asset_tag)
    if not w or not dev:
        raise HTTPException(404, "wipe record or device not found")
    w.device_id = dev.id
    if component_id and any(c.id == component_id for c in dev.components):
        w.component_id = component_id
    elif w.drive_serial:
        for c in dev.disks:
            if c.serial and c.serial.lower() == w.drive_serial.lower():
                w.component_id = c.id
    db.flush()
    db.refresh(dev)
    devsvc.recompute_wipe_status(db, dev)
    db.commit()
    return {"ok": True, "asset_tag": dev.asset_tag, "status": dev.status}
