"""HTML pages. Mobile-first, works as an installable web app on Android."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlencode

import httpx
import segno
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import GRADES, STATUSES, WINDOWS_PLANS, Device, Photo, WipeRecord, utcnow
from ..services import devices as devsvc
from ..public_text import TEXT as PUBLIC_TEXT
from ..services import datasheet, grading, impact, medusa, pipeline, purchase_import, report, verdict, wipe_import

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))
templates.env.filters.update(short_cpu=devsvc.short_cpu, clean_vendor=devsvc.clean_manufacturer)
templates.env.globals.update(STATUSES=STATUSES, GRADES=GRADES, WINDOWS_PLANS=WINDOWS_PLANS, settings=settings,
                             medusa_enabled=medusa.enabled, PLAN_TITLES=pipeline.PLAN_TITLES)


def render(request: Request, name: str, **ctx) -> HTMLResponse:
    ctx["request"] = request
    ctx.setdefault("flash", request.query_params.get("flash"))
    return templates.TemplateResponse(request, name, ctx)


def _dev_or_404(db: Session, tag: str) -> Device:
    dev = devsvc.get_by_tag(db, tag)
    if not dev:
        raise HTTPException(404, "Unknown asset tag")
    return dev


def qr_svg(data: str, scale: int = 5, border: int = 3) -> str:
    """An <img> with the QR as a data URI: white quiet zone baked in (scannable on any background, also in a phone
    browser's forced dark mode, which leaves images alone but would invert an inline SVG)."""
    uri = segno.make(data, error="m").svg_data_uri(scale=scale, border=border, dark="#000", light="#fff")
    return f'<img class="qr-img" src="{uri}" alt="QR code">'


@router.get("/", response_class=HTMLResponse)
def index(request: Request, db: Session = Depends(get_db), status: str | None = None, q: str | None = None,
          lot: str | None = None):
    stmt = select(Device).order_by(Device.updated_at.desc()).limit(300)
    if status:
        stmt = stmt.where(Device.status == status)
    if lot:
        stmt = stmt.where(Device.lot == lot)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Device.asset_tag.ilike(like) | Device.serial.ilike(like) | Device.model.ilike(like)
                          | Device.manufacturer.ilike(like) | Device.cpu.ilike(like) | Device.lot.ilike(like))
    devices = list(db.scalars(stmt))
    counts = dict(db.execute(select(Device.status, func.count()).group_by(Device.status)).all())
    unmatched = db.scalar(select(func.count()).select_from(WipeRecord).where(WipeRecord.device_id.is_(None)))
    lots = [r[0] for r in db.execute(select(Device.lot).where(Device.lot.isnot(None)).distinct().order_by(Device.lot))]
    halted = [d for d in db.scalars(select(Device).where(Device.plan_json.like('%"state": "halted"%')).order_by(Device.updated_at.desc()).limit(20))]
    return render(request, "index.html", devices=devices, counts=counts, status=status, q=q or "", lot=lot,
                  lots=lots, unmatched=unmatched, halted=halted)


@router.get("/scan", response_class=HTMLResponse)
def scan(request: Request):
    return render(request, "scan.html")


@router.get("/go")
def go(tag: str, db: Session = Depends(get_db)):
    """Target of the QR code and the scanner: resolve whatever was scanned to a device page.
    Labels carry the public report URL (/r/<token>); older labels carry /go?tag=; typing a bare tag works too."""
    m = re.search(r"/r/([A-Za-z0-9_-]{8,32})", tag)
    if m:
        dev = devsvc.get_by_token(db, m.group(1))
        if dev:
            return RedirectResponse(f"/devices/{dev.asset_tag}", status_code=303)
    m = re.search(r"tag=([A-Za-z0-9-]+)", tag)
    tag = m.group(1) if m else tag
    dev = devsvc.get_by_tag(db, tag)
    if dev:
        return RedirectResponse(f"/devices/{dev.asset_tag}", status_code=303)
    return RedirectResponse(f"/devices/new?asset_tag={devsvc.normalise_tag(tag)}", status_code=303)


@router.get("/devices/new", response_class=HTMLResponse)
def new_device_form(request: Request, asset_tag: str | None = None, lot: str | None = None):
    return render(request, "device_form.html", asset_tag=asset_tag or "", lot=lot or "")


@router.post("/devices/new")
def new_device(db: Session = Depends(get_db), asset_tag: str = Form(""), serial: str = Form(""),
               manufacturer: str = Form(""), model: str = Form(""), chassis: str = Form(""), lot: str = Form(""),
               purchase_price: str = Form(""), notes: str = Form(""), count: int = Form(1)):
    if asset_tag and devsvc.get_by_tag(db, asset_tag):
        raise HTTPException(409, "Asset tag already exists")
    created = []
    for _ in range(max(1, min(count, 100))):
        dev = devsvc.create(db, asset_tag=asset_tag or None, serial=serial or None, manufacturer=manufacturer or None,
                            model=model or None, chassis=chassis or None, lot=lot or None,
                            purchase_price=float(purchase_price) if purchase_price else None, notes=notes or None,
                            actor="ui")
        created.append(dev.asset_tag)
        asset_tag = ""
    db.commit()
    if len(created) > 1:
        return RedirectResponse(f"/labels?tags={','.join(created)}", status_code=303)
    return RedirectResponse(f"/devices/{created[0]}?flash=Created", status_code=303)


@router.get("/devices/{tag}", response_class=HTMLResponse)
def device_page(tag: str, request: Request, db: Session = Depends(get_db)):
    dev = _dev_or_404(db, tag)
    if devsvc.relink_wipes(db, dev, actor="portal"):  # certificates that arrived before the disk could be identified
        db.commit()
        db.refresh(dev)
    reasons = grading.refresh_suggestion(dev)
    if not dev.report_token:
        devsvc.ensure_token(db, dev)
        db.commit()
    return render(request, "device.html", dev=dev, grade_reasons=reasons, plan=pipeline.summary(dev),
                  qr=qr_svg(dev.report_url, scale=3), impact=impact.estimate(dev.chassis))


@router.post("/devices/{tag}/plan")
def ui_set_plan(tag: str, db: Session = Depends(get_db), plan: str = Form(...)):
    dev = _dev_or_404(db, tag)
    if plan == "cancel":
        pipeline.cancel(db, dev)
        msg = "Pipeline+cancelled"
    else:
        try:
            pipeline.start(db, dev, plan)
        except ValueError as e:
            raise HTTPException(400, str(e))
        msg = "Pipeline+queued+for+the+next+network+boot"
    db.commit()
    return RedirectResponse(f"/devices/{dev.asset_tag}?flash={msg}", status_code=303)


@router.post("/devices/{tag}/edit")
def edit_device(tag: str, db: Session = Depends(get_db), serial: str = Form(""), manufacturer: str = Form(""),
                model: str = Form(""), chassis: str = Form(""), lot: str = Form(""), purchase_price: str = Form(""),
                sale_price: str = Form(""), grade: str = Form(""), notes: str = Form(""), windows_plan: str = Form("none"),
                windows_edition: str = Form(""), windows_product_key: str = Form(""), screen: str = Form("")):
    dev = _dev_or_404(db, tag)
    dev.serial = devsvc.clean_serial(serial) or dev.serial
    dev.manufacturer, dev.model, dev.chassis = manufacturer or None, model or None, chassis or None
    dev.lot, dev.notes, dev.screen = lot or None, notes or None, screen or None
    dev.purchase_price = float(purchase_price) if purchase_price else None
    dev.sale_price = float(sale_price) if sale_price else None
    dev.grade = grade if grade in GRADES else None
    dev.windows_plan = windows_plan if windows_plan in WINDOWS_PLANS else "none"
    dev.windows_edition = windows_edition or None
    dev.windows_product_key = windows_product_key.strip().upper() or None
    db.commit()
    return RedirectResponse(f"/devices/{dev.asset_tag}?flash=Saved", status_code=303)


@router.post("/devices/{tag}/status")
def ui_status(tag: str, db: Session = Depends(get_db), status: str = Form(...), note: str = Form("")):
    dev = _dev_or_404(db, tag)
    if status in STATUSES:
        devsvc.set_status(db, dev, status, note or None, actor="ui")
        db.commit()
    return RedirectResponse(f"/devices/{dev.asset_tag}", status_code=303)


@router.post("/devices/{tag}/photo")
async def upload_photo(tag: str, db: Session = Depends(get_db), photo: UploadFile = File(...), caption: str = Form("")):
    dev = _dev_or_404(db, tag)
    data = await photo.read()
    ext = Path(photo.filename or "img.jpg").suffix.lower() or ".jpg"
    name = f"{dev.asset_tag}-{utcnow().strftime('%Y%m%d%H%M%S')}{ext}"
    (settings.photos_dir / name).write_bytes(data)
    db.add(Photo(device_id=dev.id, path=name, caption=caption or None))
    db.commit()
    return RedirectResponse(f"/devices/{dev.asset_tag}", status_code=303)


@router.get("/photos/{name}")
def photo(name: str):
    p = settings.photos_dir / Path(name).name
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p)


@router.post("/devices/{tag}/wipe-upload")
async def ui_wipe_upload(tag: str, db: Session = Depends(get_db), files: list[UploadFile] = File(...)):
    dev = _dev_or_404(db, tag)
    for f in files:
        stored = wipe_import.store_file(await f.read(), f.filename or "upload")
        wipe_import.import_file(db, stored, source="upload", asset_tag=dev.asset_tag)
    db.commit()
    return RedirectResponse(f"/devices/{dev.asset_tag}?flash=Certificates+imported", status_code=303)


@router.post("/devices/{tag}/medusa")
def ui_medusa(tag: str, db: Session = Depends(get_db)):
    dev = _dev_or_404(db, tag)
    try:
        result = medusa.create_draft(dev)
    except Exception as exc:
        return RedirectResponse(f"/devices/{dev.asset_tag}?flash=Medusa+error:+{str(exc)[:80]}", status_code=303)
    devsvc.set_status(db, dev, "listed", note=f"Draft product {result['id']} created", actor="ui")
    db.commit()
    return RedirectResponse(f"/devices/{dev.asset_tag}?flash=Draft+created+in+Medusa", status_code=303)


@router.get("/devices/{tag}/report.pdf")
def device_report(tag: str, db: Session = Depends(get_db), lang: str | None = None):
    dev = _dev_or_404(db, tag)
    data, report_id, path = report.build(db, dev, lang=lang, actor="ui")
    return Response(content=data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{report_id}.pdf"'})


@router.get("/devices/{tag}/datasheet.pdf")
def device_datasheet(tag: str, db: Session = Depends(get_db), lang: str | None = None):
    """The customer datasheet, to attach to the order mail."""
    dev = _dev_or_404(db, tag)
    return Response(content=datasheet.build_pdf(dev, lang), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{dev.asset_tag}-datasheet.pdf"'})


@router.get("/devices/{tag}/label", response_class=HTMLResponse)
def label(tag: str, request: Request, db: Session = Depends(get_db)):
    dev = _dev_or_404(db, tag)
    return render(request, "labels.html", items=[(dev, qr_svg(_label_url(db, dev), 4))])


def _label_url(db: Session, dev: Device) -> str:
    """What the label's QR code opens: the public report. A phone camera shows the customer the report; the portal's
    scanner (/scan -> /go) recognises the same URL and opens the device page for the technician."""
    if not dev.report_token:
        devsvc.ensure_token(db, dev)
        db.commit()
    return dev.report_url


@router.get("/labels", response_class=HTMLResponse)
def labels(request: Request, db: Session = Depends(get_db), tags: str = "", lot: str | None = None):
    devs: list[Device] = []
    if tags:
        for t in tags.split(","):
            d = devsvc.get_by_tag(db, t)
            if d:
                devs.append(d)
    elif lot:
        devs = list(db.scalars(select(Device).where(Device.lot == lot).order_by(Device.asset_tag)))
    return render(request, "labels.html", items=[(d, qr_svg(_label_url(db, d), 4)) for d in devs])


# ---------------------------------------------------------------- public report (behind the QR label, no login)
def _public_dev(db: Session, token: str) -> Device:
    dev = devsvc.get_by_token(db, token)
    if not dev:
        raise HTTPException(404, "No report at this address")
    return dev


@router.get("/r/{token}", response_class=HTMLResponse)
def public_report(token: str, request: Request, db: Session = Depends(get_db), lang: str | None = None):
    """The customer datasheet behind the QR label. Same rows as the PDF."""
    dev = _public_dev(db, token)
    f = datasheet.facts(dev, lang or settings.report_language)
    return render(request, "public_report.html", dev=dev, f=f, t=f["t"])


@router.get("/r/{token}/datasheet.pdf")
def public_datasheet_pdf(token: str, db: Session = Depends(get_db), lang: str | None = None):
    dev = _public_dev(db, token)
    return Response(content=datasheet.build_pdf(dev, lang), media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{dev.asset_tag}-datasheet.pdf"'})


@router.get("/r/{token}/certificate/{wipe_id}")
def public_certificate(token: str, wipe_id: int, db: Session = Depends(get_db)):
    dev = _public_dev(db, token)
    w = db.get(WipeRecord, wipe_id)
    if not w or w.device_id != dev.id or w.status != "success" or not (w.pdf_path or w.log_path):
        raise HTTPException(404)
    p = Path(w.pdf_path or w.log_path)
    return FileResponse(p, filename=p.name)


@router.get("/certificates/{wipe_id}")
def certificate(wipe_id: int, db: Session = Depends(get_db)):
    w = db.get(WipeRecord, wipe_id)
    if not w or not (w.pdf_path or w.log_path):
        raise HTTPException(404)
    p = Path(w.pdf_path or w.log_path)
    return FileResponse(p, filename=p.name)


@router.get("/wipes", response_class=HTMLResponse)
def wipes(request: Request, db: Session = Depends(get_db)):
    rows = list(db.scalars(select(WipeRecord).order_by(WipeRecord.created_at.desc()).limit(200)))
    return render(request, "wipes.html", wipes=rows)


@router.post("/wipes/{wipe_id}/link")
def ui_link_wipe(wipe_id: int, db: Session = Depends(get_db), asset_tag: str = Form(...)):
    w = db.get(WipeRecord, wipe_id)
    dev = devsvc.get_by_tag(db, asset_tag)
    if not w or not dev:
        raise HTTPException(404)
    devsvc.attach_wipe(db, dev, w)
    db.flush()
    db.refresh(dev)
    devsvc.recompute_wipe_status(db, dev)
    db.commit()
    return RedirectResponse("/wipes?flash=Linked", status_code=303)


@router.post("/wipes/{wipe_id}/delete")
def ui_delete_wipe(wipe_id: int, db: Session = Depends(get_db)):
    w = db.get(WipeRecord, wipe_id)
    if not w:
        raise HTTPException(404)
    dev = w.device
    db.delete(w)
    db.flush()
    if dev:
        db.refresh(dev)
        devsvc.recompute_wipe_status(db, dev)
    db.commit()
    return RedirectResponse("/wipes?flash=Deleted", status_code=303)


@router.post("/wipes/reparse")
def ui_reparse(db: Session = Depends(get_db)):
    n = 0
    for w in db.scalars(select(WipeRecord)):
        wipe_import.reparse(db, w)
        n += 1
    db.commit()
    return RedirectResponse(f"/wipes?flash=Re-parsed+{n}+records", status_code=303)


@router.post("/wipes/scan")
def ui_scan(db: Session = Depends(get_db)):
    n = wipe_import.scan_incoming(db)
    return RedirectResponse(f"/wipes?flash=Imported+{n}+files", status_code=303)


@router.get("/test", response_class=HTMLResponse)
def test_lookup(request: Request, db: Session = Depends(get_db), serial: str | None = None, tag: str | None = None):
    dev = devsvc.find(db, tag, serial)
    if dev:
        return RedirectResponse(f"/test/{dev.asset_tag}", status_code=303)
    return render(request, "test_lookup.html", serial=serial)


@router.get("/test/{tag}", response_class=HTMLResponse)
def functional_test(tag: str, request: Request, db: Session = Depends(get_db)):
    dev = _dev_or_404(db, tag)
    return render(request, "functional.html", dev=dev)


@router.get("/lots", response_class=HTMLResponse)
def lots(request: Request, db: Session = Depends(get_db)):
    rows = db.execute(
        select(Device.lot, func.count(), func.sum(Device.purchase_price), func.sum(Device.sale_price),
               func.sum(case((Device.status == "sold", 1), else_=0)))
        .where(Device.lot.isnot(None)).group_by(Device.lot).order_by(Device.lot)
    ).all()
    return render(request, "lots.html", rows=rows)


@router.post("/lots/import")
def import_lot(db: Session = Depends(get_db), reference: str = Form("")):
    """Fetch a buyback purchase order from Medusa and book its computers in as a lot."""
    try:
        po = medusa.fetch_purchase_order(reference)
        result = purchase_import.import_purchase_order(db, po, actor="ui")
    except (medusa.PurchaseOrderNotFound, ValueError, RuntimeError) as e:
        db.rollback()
        return RedirectResponse(f"/lots?{urlencode({'flash': str(e)})}", status_code=303)
    except httpx.HTTPError as e:
        db.rollback()
        return RedirectResponse(f"/lots?{urlencode({'flash': f'Medusa could not be reached: {e}'})}", status_code=303)
    db.commit()
    return RedirectResponse(f"/?{urlencode({'lot': result.lot, 'flash': result.summary})}", status_code=303)
