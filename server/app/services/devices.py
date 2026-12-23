"""Device lookup, creation and the inventory upsert used by the bench agent."""
from __future__ import annotations

import json
import re
import secrets

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Component, Counter, Device, StatusEvent, utcnow
from ..schemas import InventoryReport
from . import grading

# Serials that firmware vendors put in when they could not be bothered
JUNK_SERIALS = {"", "0", "none", "default string", "to be filled by o.e.m.", "system serial number",
                "not specified", "not applicable", "n/a", "123456789", "serial", "unknown"}


def clean_serial(value: str | None) -> str | None:
    if value is None:
        return None
    v = value.strip()
    return None if v.lower() in JUNK_SERIALS else v


def next_asset_tag(db: Session) -> str:
    counter = db.get(Counter, "asset_tag", with_for_update=not settings.database_url.startswith("sqlite"))
    if counter is None:
        counter = Counter(name="asset_tag", value=0)
        db.add(counter)
        db.flush()
    # Tags can also be given by hand (printed labels): skip any number that is already taken.
    while True:
        counter.value += 1
        tag = f"{settings.asset_prefix}-{counter.value:05d}"
        if db.scalar(select(Device.id).where(Device.asset_tag == tag)) is None:
            break
    db.flush()
    return tag


def normalise_tag(tag: str) -> str:
    """Accept 'yl-12', 'YL00012', '12' and return 'YL-00012'."""
    t = tag.strip().upper()
    m = re.fullmatch(rf"(?:{re.escape(settings.asset_prefix.upper())})?-?0*(\d+)", t)
    if m:
        return f"{settings.asset_prefix}-{int(m.group(1)):05d}"
    return t


def get_by_tag(db: Session, tag: str) -> Device | None:
    return db.scalar(select(Device).where(Device.asset_tag == normalise_tag(tag)))


def new_token() -> str:
    """12 URL-safe characters (about 70 bits): unguessable, short enough for a label QR."""
    return secrets.token_urlsafe(9)


def ensure_token(db: Session, dev: Device) -> str:
    """Devices created before the public report existed get their token on first use."""
    if not dev.report_token:
        dev.report_token = new_token()
        db.flush()
    return dev.report_token


def get_by_token(db: Session, token: str | None) -> Device | None:
    if not token or not re.fullmatch(r"[A-Za-z0-9_-]{8,32}", token):
        return None
    return db.scalar(select(Device).where(Device.report_token == token))


def get_by_serial(db: Session, serial: str | None) -> Device | None:
    serial = clean_serial(serial)
    if not serial:
        return None
    return db.scalar(select(Device).where(func.lower(Device.serial) == serial.lower()))


def find(db: Session, asset_tag: str | None = None, serial: str | None = None) -> Device | None:
    dev = get_by_tag(db, asset_tag) if asset_tag else None
    return dev or get_by_serial(db, serial)


def create(db: Session, *, asset_tag: str | None = None, actor: str | None = None, **fields) -> Device:
    tag = normalise_tag(asset_tag) if asset_tag else next_asset_tag(db)
    fields["serial"] = clean_serial(fields.get("serial"))
    dev = Device(asset_tag=tag, status="received", report_token=new_token(),
                 **{k: v for k, v in fields.items() if v is not None})
    db.add(dev)
    db.flush()
    db.add(StatusEvent(device_id=dev.id, from_status=None, to_status="received", actor=actor, note="Created"))
    return dev


def set_status(db: Session, dev: Device, status: str, note: str | None = None, actor: str | None = None) -> None:
    if dev.status == status:
        return
    db.add(StatusEvent(device_id=dev.id, from_status=dev.status, to_status=status, note=note, actor=actor))
    dev.status = status


def find_component_by_serial(db: Session, serial: str) -> Component | None:
    serial = serial.strip()
    if not serial:
        return None
    return db.scalar(select(Component).where(func.lower(Component.serial) == serial.lower()).order_by(Component.id.desc()))


def _norm_model(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def match_disk(dev: Device, serial: str | None, model: str | None = None) -> Component | None:
    """Find the disk of *dev* a wipe certificate belongs to.

    Exact serial first. Behind some SATA controllers (Dell "RAID on" mode, a few USB bridges) lsblk reports no serial
    and a 16-character model, while nwipe asks the drive itself, so fall back to: a serial-less disk whose model is a
    prefix of the certificate's model (or the reverse), and finally the only disk in the machine if it has no serial.
    """
    disks = dev.disks
    s = (serial or "").strip().lower()
    if s:
        for c in disks:
            if c.serial and c.serial.lower() == s:
                return c
    blank = [c for c in disks if not c.serial]
    m = _norm_model(model)
    if m:
        hits = [c for c in blank if _norm_model(c.model) and (_norm_model(c.model) in m or m in _norm_model(c.model))]
        if len(hits) == 1:
            return hits[0]
    if len(disks) == 1 and not disks[0].serial:
        return disks[0]
    return None


def attach_wipe(db: Session, dev: Device, w, component: Component | None = None) -> Component | None:
    """Point a wipe record at *dev* and, when a disk can be identified, at that disk.
    Fills in what the inventory could not read: the drive serial and the full model name come from the certificate."""
    w.device_id = dev.id
    comp = component or match_disk(dev, w.drive_serial, w.drive_model)
    if comp is None:
        return None
    w.component_id = comp.id
    if not comp.serial and w.drive_serial:
        comp.serial = clean_serial(w.drive_serial)
    if w.drive_model and len(w.drive_model) > len(comp.model or "") and _norm_model(w.drive_model).startswith(_norm_model(comp.model)):
        comp.model = w.drive_model.strip()
    return comp


def relink_wipes(db: Session, dev: Device, actor: str = "system") -> int:
    """Attach this device's loose wipe records to its disks. Returns how many were linked."""
    n = 0
    for w in dev.wipes:
        if w.component_id is None and attach_wipe(db, dev, w) is not None:
            n += 1
    if n:
        db.flush()
        db.expire(dev, ["components", "wipes"])
        recompute_wipe_status(db, dev, actor=actor)
    return n


_VENDOR_MAP = {"hewlett-packard": "HP", "hp inc.": "HP", "hp": "HP", "lenovo": "Lenovo", "dell inc.": "Dell", "dell": "Dell",
               "asustek computer inc.": "ASUS", "asustek": "ASUS", "micro-star international co., ltd.": "MSI",
               "msi": "MSI", "acer": "Acer", "apple inc.": "Apple", "fujitsu": "Fujitsu", "fujitsu client computing limited": "Fujitsu",
               "toshiba": "Toshiba", "dynabook inc.": "Dynabook", "samsung electronics co., ltd.": "Samsung", "microsoft corporation": "Microsoft",
               "gigabyte technology co., ltd.": "Gigabyte", "intel corporation": "Intel", "intel(r) client systems": "Intel",
               "google": "Google", "framework": "Framework", "system76": "System76", "razer": "Razer", "lg electronics": "LG",
               "huawei": "Huawei", "xiaomi": "Xiaomi", "medion": "Medion", "packard bell": "Packard Bell", "sony corporation": "Sony"}


def clean_manufacturer(raw: str | None) -> str | None:
    """'Dell Inc.' -> 'Dell', 'LENOVO' -> 'Lenovo', 'Hewlett-Packard' -> 'HP': what goes on labels and in the shop."""
    if not raw:
        return raw
    key = raw.strip().lower()
    if key in _VENDOR_MAP:
        return _VENDOR_MAP[key]
    cleaned = re.sub(r"\s*,?\s*\b(inc\.?|corporation|corp\.?|co\.?,?\s*ltd\.?|ltd\.?|limited|gmbh|llc|s\.a\.|ag|computer inc\.?)\s*$", "", raw.strip(), flags=re.I).strip(" ,")
    return (cleaned.title() if cleaned.isupper() else cleaned) or raw


def short_cpu(raw: str | None) -> str:
    """'Intel(R) Core(TM) i5-10505 CPU @ 3.20GHz' -> 'i5-10505'; 'AMD Ryzen 5 PRO 4650U with Radeon Graphics' -> 'Ryzen 5 PRO 4650U'."""
    if not raw:
        return ""
    s = re.sub(r"\((R|TM|C)\)", "", raw, flags=re.I)
    s = re.sub(r"\b(\d+(?:st|nd|rd|th) Gen|CPU|Processor|Genuine|Intel|AMD|Core|\d+-Core|Mobile|Technology|Dual|Quad|Hexa|Octa)\b", " ", s, flags=re.I)
    s = re.sub(r"@\s*[\d.]+\s*GHz|\bwith\s+Radeon.*$|\bw/\s*.*$|[\d.]+\s*GHz", " ", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" -,") or raw.strip()


def apply_inventory(db: Session, report: InventoryReport, actor: str = "agent") -> tuple[Device, bool]:
    """Create or update a device from an agent report. Returns (device, created)."""
    dev = find(db, report.asset_tag, report.serial)
    created = False
    if dev is None:
        dev = create(db, asset_tag=report.asset_tag, serial=report.serial, actor=actor)
        created = True

    for field in ("manufacturer", "model", "product_name", "chassis", "cpu", "ram_total_mb", "gpu", "screen",
                  "has_tpm2", "secure_boot", "win11_capable"):
        value = getattr(report, field)
        if value is not None:
            setattr(dev, field, clean_manufacturer(value) if field == "manufacturer" else value)
    if report.serial and not dev.serial:
        dev.serial = clean_serial(report.serial)

    if report.oem_windows_key:
        dev.oem_windows_key = report.oem_windows_key.strip().upper()
        dev.oem_key_present = True
        if dev.windows_plan == "none":
            dev.windows_plan = "oem"
    elif report.raw.get("msdm_checked"):
        dev.oem_key_present = False

    if report.battery and report.battery.health_percent is not None:
        dev.battery_health = report.battery.health_percent

    # Replace components wholesale: the agent sees the truth at boot time.
    # Keep wipe records pointing at old disk rows by re-linking on serial afterwards.
    old_disks = {c.serial.lower(): c for c in dev.components if c.kind == "disk" and c.serial}
    old_wipes = [w for c in dev.components if c.kind == "disk" for w in c.wipes]
    for comp in list(dev.components):
        db.delete(comp)
    db.flush()
    for w in old_wipes:
        w.component_id = None

    disks = []
    for c in report.components:
        comp = Component(device_id=dev.id, kind=c.kind, vendor=c.vendor, model=c.model, serial=clean_serial(c.serial),
                         size=c.size, slot=c.slot, health_json=json.dumps(c.health) if c.health else None,
                         attributes_json=json.dumps(c.attributes) if c.attributes else None)
        db.add(comp)
        if c.kind == "disk":
            disks.append(comp)
    db.flush()

    # Re-attach wipe records to the new component rows
    for comp in disks:
        if comp.serial and comp.serial.lower() in old_disks:
            old = old_disks[comp.serial.lower()]
            for w in list(old.wipes):
                w.component_id = comp.id

    db.flush()
    db.expire(dev, ["components", "wipes"])
    relink_wipes(db, dev, actor=actor)  # serial-less disks, swapped drives: match on model / only disk
    disks = dev.disks

    dev.storage_summary = ", ".join(f"{d.size_human} {('NVMe' if 'nvme' in (d.attributes.get('bus') or '').lower() else d.attributes.get('type') or '')}".strip() for d in disks) or None
    dev.hardware_json = json.dumps(report.model_dump(mode="json"), ensure_ascii=False)
    dev.last_seen_at = utcnow()

    if dev.status == "received":
        set_status(db, dev, "inventoried", note="Inventory received from bench agent", actor=actor)
    elif dev.status == "wiped" and not all(any(w.status == "success" for w in d.wipes) for d in disks):
        # Every later pipeline stage uploads an inventory too; 'wiped' survives that unless a disk without a
        # certificate has appeared (swapped drive).
        set_status(db, dev, "inventoried", note="Inventory received: a disk without wipe certificate is present", actor=actor)
    grading.refresh_suggestion(dev)
    db.flush()
    return dev, created


def recompute_wipe_status(db: Session, dev: Device, actor: str = "system") -> None:
    """Mark the device wiped once every present disk has a successful wipe."""
    disks = dev.disks
    if not disks:
        return
    ok = all(any(w.status == "success" for w in d.wipes) for d in disks)
    if ok and dev.status in ("received", "inventoried"):
        set_status(db, dev, "wiped", note="All drives have a successful wipe certificate", actor=actor)
