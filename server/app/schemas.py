"""Request and response bodies for the JSON API used by bench agents and the UI."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ComponentIn(BaseModel):
    kind: str
    vendor: str | None = None
    model: str | None = None
    serial: str | None = None
    size: int | None = None
    slot: str | None = None
    health: dict[str, Any] = Field(default_factory=dict)
    attributes: dict[str, Any] = Field(default_factory=dict)


class BatteryIn(BaseModel):
    design_capacity: int | None = None
    full_capacity: int | None = None
    health_percent: int | None = None
    cycle_count: int | None = None
    unit: str | None = None


class InventoryReport(BaseModel):
    """What the Linux bench agent posts after collecting hardware data."""
    serial: str | None = None
    asset_tag: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    product_name: str | None = None
    chassis: str | None = None
    cpu: str | None = None
    ram_total_mb: int | None = None
    gpu: str | None = None
    screen: str | None = None
    has_tpm2: bool | None = None
    secure_boot: bool | None = None
    win11_capable: bool | None = None
    oem_windows_key: str | None = None
    battery: BatteryIn | None = None
    components: list[ComponentIn] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)
    agent_version: str | None = None


class TestReport(BaseModel):
    """Burn-in, SMART, functional and Windows-side results all use this shape."""
    serial: str | None = None
    asset_tag: str | None = None
    kind: str
    status: str  # pass | fail | running
    started_at: datetime | None = None
    finished_at: datetime | None = None
    summary: str | None = None
    results: dict[str, Any] = Field(default_factory=dict)


class WipeReport(BaseModel):
    """One drive erased by the Alpine agent with the drive's own command (NVMe Sanitize/Format, ATA Secure Erase)."""
    serial: str | None = None          # system serial
    asset_tag: str | None = None
    drive_serial: str | None = None
    drive_model: str | None = None
    drive_size: int | None = None
    device_node: str | None = None     # /dev/nvme0n1
    method: str                        # "NVMe Sanitize (block erase)", "ATA Secure Erase (enhanced)", ...
    verify: str | None = None          # "sampled 66/66 zero", "sampled 66/66 changed (crypto erase)"
    status: str                        # success | failed | skipped
    reason: str | None = None          # why skipped/failed: "frozen", "not supported", ...
    started_at: datetime | None = None
    finished_at: datetime | None = None
    log: str | None = None             # tool output, becomes the stored certificate text


class WindowsStatus(BaseModel):
    serial: str | None = None
    asset_tag: str | None = None
    stage: str  # winpe_start, applied, audit_start, updates_done, sealed
    edition: str | None = None
    activation: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class DeviceCreate(BaseModel):
    asset_tag: str | None = None
    serial: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    chassis: str | None = None
    lot: str | None = None
    purchase_price: float | None = None
    notes: str | None = None


class DeviceUpdate(BaseModel):
    serial: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    product_name: str | None = None
    chassis: str | None = None
    grade: str | None = None
    lot: str | None = None
    purchase_price: float | None = None
    sale_price: float | None = None
    notes: str | None = None
    windows_plan: str | None = None
    windows_edition: str | None = None
    windows_product_key: str | None = None
    screen: str | None = None


class StatusChange(BaseModel):
    status: str
    note: str | None = None
    actor: str | None = None


class DeployPlan(BaseModel):
    """What WinPE asks for before installing Windows."""
    asset_tag: str
    hostname: str
    manufacturer: str | None
    product_name: str | None
    plan: str                 # oem | purchased | linux | none
    edition: str | None       # Home | Pro
    product_key: str | None   # only for plan=purchased; OEM machines activate from firmware
    driver_folder: str | None
    locale: str
    timezone: str
    company_name: str
    support_url: str
    proceed: bool
    reason: str | None = None
