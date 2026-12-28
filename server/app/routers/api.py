"""JSON API: used by the Linux bench agent, the ShredOS post-wipe hook, WinPE and the Windows audit script."""
from __future__ import annotations

import base64
import binascii
import json
import re

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import STATUSES, Device, TestRun, WipeRecord, utcnow
from ..schemas import DeployPlan, DeviceCreate, DeviceUpdate, InventoryReport, StatusChange, TestReport, WindowsStatus, WipeReport
from ..services import devices as devsvc
from ..services import grading, medusa, pipeline, report, tzif, wipe_import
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
    """Raw-body upload for the ShredOS hook. busybox wget --post-file cannot carry NUL bytes, so the hook may
    send the file base64-encoded with Content-Transfer-Encoding: base64."""
    body = await request.body()
    if not body:
        raise HTTPException(400, "empty body")
    if (request.headers.get("content-transfer-encoding") or "").lower() == "base64":
        try:
            body = base64.b64decode(re.sub(rb"\s+", b"", body), validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, "body is not valid base64")
    dupes = wipe_import.find_duplicate(db, body, x_filename)
    if dupes:
        return {"stored": None, "duplicate": True,
                "records": [{"id": r.id, "drive_serial": r.drive_serial, "status": r.status,
                             "matched_device": r.device.asset_tag if r.device else None} for r in dupes]}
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


@agent_router.post("/ingest/wipe")
def ingest_wipe(body: WipeReport, db: Session = Depends(get_db)):
    """A drive erased by the agent's hardware command. Writes a text certificate under data/certificates (so the
    condition report can list and hash it) and a WipeRecord linked to the disk."""
    dev = devsvc.find(db, body.asset_tag, body.serial)
    if not dev:
        raise HTTPException(404, "unknown device: run inventory first")
    rec = wipe_import.record_hardware_wipe(db, dev, body)
    db.commit()
    return {"id": rec.id, "asset_tag": dev.asset_tag, "status": rec.status, "device_status": dev.status,
            "component_id": rec.component_id}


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
    # audit_error: the audit script died with an exception; seal_failed: sysprep did not shut the machine down.
    # Both leave the machine in audit mode and show as failed steps on the device page (status unchanged).
    status_map = {"sealed": "pass", "failed": "fail", "audit_error": "fail", "seal_failed": "fail"}
    run = TestRun(device_id=dev.id, kind=f"windows_{body.stage}", status=status_map.get(body.stage, "pass"),
                  finished_at=utcnow(), summary=f"Windows stage {body.stage}",
                  results_json=json.dumps(body.details, ensure_ascii=False, default=str))
    db.add(run)
    if body.stage == "sealed":
        dev.windows_installed_at = utcnow()
        devsvc.set_status(db, dev, "os_installed", note=f"Windows 11 {dev.windows_edition or ''} sealed, activation: {body.activation}", actor="winpe")
    elif body.stage == "failed":
        devsvc.set_status(db, dev, "needs_repair", note=f"Windows install failed: {body.details.get('error', '')}", actor="winpe")
    # The pipeline's Windows stage is over once Setup is running: from here Windows owns the machine through its
    # reboots and the audit script. 'applied' may never arrive (Setup can reboot before WinPE reports it).
    if body.stage in ("setup_started", "applied", "failed") and pipeline.current_stage(dev) == "windows":
        pipeline.advance(db, dev, "windows", body.stage != "failed", body.details.get("error") if body.stage == "failed" else None)
    db.commit()
    return {"asset_tag": dev.asset_tag, "status": dev.status}


def _driver_folder(dev: Device) -> str | None:
    if not dev.manufacturer:
        return None
    vendor = dev.manufacturer.split()[0]
    model = dev.product_name or dev.model or "generic"
    return f"{re.sub(r'[^A-Za-z0-9]+', '_', vendor)}/{re.sub(r'[^A-Za-z0-9]+', '_', model)}".strip("_")


def windows_preflight(dev: Device, force: bool = False) -> tuple[str, bool, str | None]:
    """Can WinPE install Windows on this device? Returns (plan, proceed, reason)."""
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
    return plan, proceed, reason


# ---------------------------------------------------------------- ShredOS pre-wipe configuration
def _sh_quote(v: str) -> str:
    return "'" + v.replace("'", "'\\''") + "'"


@agent_router.get("/wipe/config.sh", response_class=PlainTextResponse)
def wipe_config_sh(x_system_serial: str | None = Header(default=None), db: Session = Depends(get_db)):
    """Sourced by scripts/pre-wipe.sh inside ShredOS: clock, organisation, customer and asset tag for nwipe's certificate."""
    s = settings
    dev = devsvc.get_by_serial(db, x_system_serial)
    vals = {
        "UTC_NOW": utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        "ASSET_TAG": dev.asset_tag if dev else "",
        "TIMEZONE_NAME": s.timezone,
        "POSIX_TZ": s.posix_tz,
        "BUSINESS_NAME": s.company_name,
        "BUSINESS_ADDRESS": s.company_address,
        "BUSINESS_CONTACT": s.company_contact,
        "BUSINESS_PHONE": s.company_phone,
        "OPERATOR_NAME": s.operator_name,
        "CUSTOMER_NAME": s.customer_name,
        "CUSTOMER_ADDRESS": s.customer_address,
        "CUSTOMER_CONTACT": s.customer_contact,
        "CUSTOMER_PHONE": s.customer_phone,
    }
    # libconfig strings: escape backslash and double quote; values are written verbatim into nwipe.conf
    lines = [f"{k}={_sh_quote(v.replace(chr(92), chr(92) * 2).replace(chr(34), chr(92) + chr(34)))}" for k, v in vals.items()]
    return "\n".join(lines) + "\n"


@agent_router.get("/wipe/localtime")
def wipe_localtime():
    """A zoneinfo (TZif) file for /etc/localtime on ShredOS, built from the configured POSIX TZ rule."""
    from fastapi.responses import Response
    return Response(tzif.build(settings.posix_tz), media_type="application/octet-stream",
                    headers={"Content-Disposition": "attachment; filename=localtime"})


# ---------------------------------------------------------------- bench pipeline (automatic stage sequence)
class PlanAdvance(BaseModel):
    serial: str | None = None
    asset_tag: str | None = None
    stage: str
    ok: bool = True
    reason: str | None = None
    note: str | None = None   # e.g. how the agent armed the next network boot; shown on the device page


@agent_router.get("/boot/next", response_class=PlainTextResponse)
def boot_next(serial: str = "", db: Session = Depends(get_db)):
    """Called by boot.ipxe on every boot: an iPXE snippet that jumps to the pending stage, or just exits."""
    dev = devsvc.get_by_serial(db, serial) if serial else None
    if dev and not pipeline.windows_in_progress(dev) and pipeline.current_stage(dev) == "windows":
        _, proceed, reason = windows_preflight(dev)
        if not proceed:
            pipeline.halt(db, dev, f"Windows install not possible: {reason}")
            db.commit()
    return pipeline.boot_script(dev)


@agent_router.get("/boot/start", response_class=PlainTextResponse)
def boot_start(serial: str, plan: str = pipeline.DEFAULT_PLAN, db: Session = Depends(get_db)):
    """Menu entry: start a pipeline for the machine that is booting, creating its device record if needed."""
    serial = serial.strip()
    if not serial:
        return "#!ipxe\necho This machine reports no system serial; the pipeline cannot track it.\nexit\n"
    dev = devsvc.get_by_serial(db, serial) or devsvc.create(db, serial=serial, actor="ipxe")
    try:
        pipeline.start(db, dev, plan)
    except ValueError as e:
        return f"#!ipxe\necho {e}\nexit\n"
    db.commit()
    return pipeline.boot_script(dev)


@agent_router.get("/boot/cancel", response_class=PlainTextResponse)
def boot_cancel(serial: str = "", db: Session = Depends(get_db)):
    dev = devsvc.get_by_serial(db, serial) if serial else None
    if dev:
        pipeline.cancel(db, dev)
        db.commit()
        return f"#!ipxe\necho Pipeline cancelled for {dev.asset_tag}\nexit\n"
    return "#!ipxe\necho No device with this serial\nexit\n"


@agent_router.post("/plan/advance")
def plan_advance(body: PlanAdvance, db: Session = Depends(get_db)):
    """A stage finished (agent or ShredOS hook). Answers whether the machine should reboot or power off."""
    dev = devsvc.find(db, body.asset_tag, body.serial)
    if not dev:
        raise HTTPException(404, "unknown device")
    res = pipeline.advance(db, dev, body.stage, body.ok, body.reason, body.note)
    db.commit()
    return res


@router.get("/devices/{tag}/report.pdf")
def device_report(tag: str, lang: str | None = None, db: Session = Depends(get_db)):
    """Condition report PDF (specs, erasure proof with certificates appended, tests, photos, history)."""
    dev = devsvc.get_by_tag(db, tag)
    if not dev:
        raise HTTPException(404)
    data, report_id, _ = report.build(db, dev, lang=lang, actor="api")
    from fastapi.responses import Response
    return Response(content=data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{report_id}.pdf"'})


@router.get("/devices/{tag}/plan")
def get_plan(tag: str, db: Session = Depends(get_db)):
    dev = devsvc.get_by_tag(db, tag)
    if not dev:
        raise HTTPException(404)
    return pipeline.summary(dev)


@router.post("/devices/{tag}/plan")
def set_plan(tag: str, plan: str = Query(...), db: Session = Depends(get_db)):
    """Queue a pipeline for the next PXE boot of this device, or plan=cancel to drop it."""
    dev = devsvc.get_by_tag(db, tag)
    if not dev:
        raise HTTPException(404)
    if plan == "cancel":
        pipeline.cancel(db, dev)
    else:
        try:
            pipeline.start(db, dev, plan)
        except ValueError as e:
            raise HTTPException(400, str(e))
    db.commit()
    return pipeline.summary(dev)


@agent_router.get("/deploy/plan", response_model=DeployPlan)
def deploy_plan(serial: str | None = None, asset_tag: str | None = None, force: bool = False,
                db: Session = Depends(get_db)):
    dev = devsvc.find(db, asset_tag, serial)
    if not dev:
        raise HTTPException(404, "unknown device: run the inventory boot entry first")
    plan, proceed, reason = windows_preflight(dev, force)
    edition = dev.windows_edition or (None if plan == "oem" else settings.windows_default_edition)
    db.add(TestRun(device_id=dev.id, kind="windows_plan_requested", status="pass", finished_at=utcnow(),
                   summary=f"WinPE asked for plan: proceed={proceed} {reason or ''}"))
    db.commit()
    # hostname "*": Windows generates DESKTOP-XXXXXXX like a retail install; the asset tag stays off the machine
    return DeployPlan(asset_tag=dev.asset_tag, hostname="*", manufacturer=dev.manufacturer,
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


@router.post("/wipes/reparse")
def reparse_wipes(db: Session = Depends(get_db)):
    """Re-run the certificate parser over every stored file (after a parser fix)."""
    n = 0
    for w in db.scalars(select(WipeRecord)):
        wipe_import.reparse(db, w)
        n += 1
    db.commit()
    return {"reparsed": n}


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
    chosen = next((c for c in dev.components if c.id == component_id), None) if component_id else None
    devsvc.attach_wipe(db, dev, w, component=chosen)
    db.flush()
    db.refresh(dev)
    devsvc.recompute_wipe_status(db, dev)
    db.commit()
    return {"ok": True, "asset_tag": dev.asset_tag, "status": dev.status, "component_id": w.component_id}
