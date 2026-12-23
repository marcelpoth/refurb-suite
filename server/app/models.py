"""Database model. A Device is one machine on the bench; everything else hangs off it."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

STATUSES = [
    "received",      # booked in, nothing done yet
    "wiped",         # all drives have a successful wipe record
    "inventoried",   # specs uploaded by the agent
    "tested",        # burn-in and functional tests passed
    "needs_repair",  # a test failed or a part is missing
    "os_installed",  # Windows or Linux installed and sealed
    "ready",         # graded and priced, ready to list
    "listed",        # draft/product exists in the shop
    "sold",
    "scrapped",
]
GRADES = ["A", "B", "C", "D"]
WINDOWS_PLANS = ["oem", "purchased", "linux", "none"]


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class JsonMixin:
    """Helpers for columns that hold JSON text."""

    @staticmethod
    def _load(raw: str | None) -> dict:
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except ValueError:
            return {}


class Device(Base, JsonMixin):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_tag: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    report_token: Mapped[str | None] = mapped_column(String(32), unique=True, index=True)  # public report URL /r/<token>
    serial: Mapped[str | None] = mapped_column(String(128), index=True)
    manufacturer: Mapped[str | None] = mapped_column(String(128))
    model: Mapped[str | None] = mapped_column(String(128))          # marketing name, e.g. "Latitude 7400"
    product_name: Mapped[str | None] = mapped_column(String(128))   # DMI product name / SKU
    chassis: Mapped[str | None] = mapped_column(String(32))         # laptop, desktop, mini, all-in-one, tablet
    status: Mapped[str] = mapped_column(String(32), default="received", index=True)
    grade: Mapped[str | None] = mapped_column(String(2))
    grade_suggested: Mapped[str | None] = mapped_column(String(2))
    lot: Mapped[str | None] = mapped_column(String(64), index=True)
    purchase_price: Mapped[float | None] = mapped_column(Float)
    sale_price: Mapped[float | None] = mapped_column(Float)
    notes: Mapped[str | None] = mapped_column(Text)

    # Summary spec fields (denormalised for list views; components hold the detail)
    cpu: Mapped[str | None] = mapped_column(String(128))
    ram_total_mb: Mapped[int | None] = mapped_column(Integer)
    storage_summary: Mapped[str | None] = mapped_column(String(128))
    gpu: Mapped[str | None] = mapped_column(String(128))
    screen: Mapped[str | None] = mapped_column(String(64))
    battery_health: Mapped[int | None] = mapped_column(Integer)     # percent of design capacity
    has_tpm2: Mapped[bool | None] = mapped_column(Boolean)
    win11_capable: Mapped[bool | None] = mapped_column(Boolean)
    secure_boot: Mapped[bool | None] = mapped_column(Boolean)

    # Windows licensing / deployment
    oem_key_present: Mapped[bool] = mapped_column(Boolean, default=False)
    oem_windows_key: Mapped[str | None] = mapped_column(String(40))  # from ACPI MSDM table
    windows_plan: Mapped[str] = mapped_column(String(16), default="none")
    windows_edition: Mapped[str | None] = mapped_column(String(32))  # Home / Pro
    windows_product_key: Mapped[str | None] = mapped_column(String(40))  # purchased refurbisher key
    windows_installed_at: Mapped[datetime | None] = mapped_column(DateTime)
    windows_activation: Mapped[str | None] = mapped_column(String(64))

    hardware_json: Mapped[str | None] = mapped_column(Text)        # full raw agent report
    plan_json: Mapped[str | None] = mapped_column(Text)            # bench pipeline state (services/pipeline.py)
    medusa_product_id: Mapped[str | None] = mapped_column(String(64))
    # Medusa purchase order line ("Begagnat inköp") the device was bought on, set by the purchase import
    medusa_po_item_id: Mapped[str | None] = mapped_column(String(64), index=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime)

    components: Mapped[list[Component]] = relationship(back_populates="device", cascade="all, delete-orphan", order_by="Component.kind")
    wipes: Mapped[list[WipeRecord]] = relationship(back_populates="device", order_by="WipeRecord.created_at.desc()")
    tests: Mapped[list[TestRun]] = relationship(back_populates="device", cascade="all, delete-orphan", order_by="TestRun.created_at.desc()")
    events: Mapped[list[StatusEvent]] = relationship(back_populates="device", cascade="all, delete-orphan", order_by="StatusEvent.at.desc()")
    photos: Mapped[list[Photo]] = relationship(back_populates="device", cascade="all, delete-orphan")

    @property
    def hardware(self) -> dict:
        return self._load(self.hardware_json)

    @property
    def disks(self) -> list[Component]:
        return [c for c in self.components if c.kind == "disk"]

    @property
    def report_url(self) -> str | None:
        from .config import settings
        return f"{settings.report_base_url}/r/{self.report_token}" if self.report_token else None

    @property
    def title(self) -> str:
        from .services.devices import clean_manufacturer  # local import: services import models
        vendor = clean_manufacturer(self.manufacturer) or ""
        model = self.model or self.product_name or ""
        if vendor and model.lower().startswith(vendor.lower()):
            vendor = ""
        return " ".join(p for p in (vendor, model) if p) or self.asset_tag


class Component(Base, JsonMixin):
    __tablename__ = "components"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)      # cpu, ram, disk, gpu, battery, display, nic, wlan
    vendor: Mapped[str | None] = mapped_column(String(128))
    model: Mapped[str | None] = mapped_column(String(192))
    serial: Mapped[str | None] = mapped_column(String(128), index=True)
    size: Mapped[int | None] = mapped_column(BigInteger)           # bytes for disks (> 2^31!), MB for RAM, mAh/mWh for battery
    slot: Mapped[str | None] = mapped_column(String(64))
    health_json: Mapped[str | None] = mapped_column(Text)          # SMART summary, battery wear, etc.
    attributes_json: Mapped[str | None] = mapped_column(Text)
    present: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    device: Mapped[Device] = relationship(back_populates="components")
    wipes: Mapped[list[WipeRecord]] = relationship(back_populates="component")

    @property
    def health(self) -> dict:
        return self._load(self.health_json)

    @property
    def attributes(self) -> dict:
        return self._load(self.attributes_json)

    @property
    def size_human(self) -> str:
        if not self.size:
            return ""
        if self.kind == "disk":
            gb = self.size / 1_000_000_000
            return f"{gb:.0f} GB" if gb < 1000 else f"{gb / 1000:.1f} TB"
        if self.kind == "ram":
            return f"{self.size // 1024} GB" if self.size >= 1024 else f"{self.size} MB"
        return str(self.size)


class WipeRecord(Base):
    __tablename__ = "wipe_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), index=True)
    component_id: Mapped[int | None] = mapped_column(ForeignKey("components.id"), index=True)
    drive_serial: Mapped[str | None] = mapped_column(String(128), index=True)
    drive_model: Mapped[str | None] = mapped_column(String(192))
    system_serial: Mapped[str | None] = mapped_column(String(128), index=True)
    method: Mapped[str | None] = mapped_column(String(64))
    rounds: Mapped[int | None] = mapped_column(Integer)
    verify: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="unknown")   # success, failed, unknown
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String(32), default="upload")    # post_wipe, incoming, upload
    pdf_path: Mapped[str | None] = mapped_column(String(512))
    log_path: Mapped[str | None] = mapped_column(String(512))
    summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    device: Mapped[Device | None] = relationship(back_populates="wipes")
    component: Mapped[Component | None] = relationship(back_populates="wipes")


class TestRun(Base, JsonMixin):
    __tablename__ = "test_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)      # burnin, functional, smart, windows_install, windows_audit
    status: Mapped[str] = mapped_column(String(16), default="running")  # pass, fail, running
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    summary: Mapped[str | None] = mapped_column(Text)
    results_json: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    device: Mapped[Device] = relationship(back_populates="tests")

    @property
    def results(self) -> dict:
        return self._load(self.results_json)


class StatusEvent(Base):
    __tablename__ = "status_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str | None] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    device: Mapped[Device] = relationship(back_populates="events")


class Photo(Base):
    __tablename__ = "photos"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    path: Mapped[str] = mapped_column(String(512))
    caption: Mapped[str | None] = mapped_column(String(256))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    device: Mapped[Device] = relationship(back_populates="photos")


class Counter(Base):
    """Single-row table that hands out asset tag numbers."""
    __tablename__ = "counters"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0)
