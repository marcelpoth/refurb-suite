"""Create draft products in the Medusa webshop from a graded device.

Uses the Medusa v2 Admin API with a secret API key (Basic auth). Nothing is published:
the product is created with status "draft" so a person can add photos and publish it.
"""
from __future__ import annotations

import base64

import httpx

from ..config import settings
from ..models import Device

GRADE_TEXT = {
    "A": "Mycket gott skick, obetydliga bruksspår.",
    "B": "Gott skick, lättare bruksspår.",
    "C": "Fungerande med tydliga bruksspår.",
    "D": "Fungerande, slitet skick. Säljs i befintligt skick.",
}


def enabled() -> bool:
    return bool(settings.medusa_url and settings.medusa_api_key)


def describe(dev: Device) -> str:
    lines = [f"Rekonditionerad {dev.chassis or 'dator'}: {dev.title}."]
    specs = []
    if dev.cpu:
        specs.append(f"Processor: {dev.cpu}")
    if dev.ram_total_mb:
        specs.append(f"Minne: {dev.ram_total_mb // 1024} GB")
    if dev.storage_summary:
        specs.append(f"Lagring: {dev.storage_summary}")
    if dev.gpu:
        specs.append(f"Grafik: {dev.gpu}")
    if dev.screen:
        specs.append(f"Skärm: {dev.screen}")
    if dev.battery_health:
        specs.append(f"Batterihälsa: {dev.battery_health} % av ursprunglig kapacitet")
    if dev.windows_plan in ("oem", "purchased"):
        specs.append(f"Operativsystem: Windows 11 {dev.windows_edition or ''}".strip() + ", nyinstallerat")
    elif dev.windows_plan == "linux":
        specs.append("Operativsystem: Linux, nyinstallerat")
    lines.append("\n".join(specs))
    if dev.grade:
        lines.append(f"Skick: {dev.grade}. {GRADE_TEXT.get(dev.grade, '')}")
    lines.append("Alla lagringsenheter är raderade med certifierad metod. Raderingsintyg finns.")
    return "\n\n".join(lines)


def build_payload(dev: Device) -> dict:
    price = int(round((dev.sale_price or 0) * 100))
    payload = {
        "title": dev.title,
        "status": "draft",
        "description": describe(dev),
        "metadata": {"asset_tag": dev.asset_tag, "serial": dev.serial, "grade": dev.grade, "cpu": dev.cpu,
                     "ram_mb": dev.ram_total_mb, "storage": dev.storage_summary, "battery_health": dev.battery_health},
        "options": [{"title": "Variant", "values": ["Standard"]}],
        "variants": [{
            "title": dev.asset_tag,
            "sku": dev.asset_tag,
            "manage_inventory": True,
            "options": {"Variant": "Standard"},
            "prices": [{"amount": price, "currency_code": settings.medusa_currency}],
        }],
    }
    if settings.medusa_sales_channel_id:
        payload["sales_channels"] = [{"id": settings.medusa_sales_channel_id}]
    return payload


def _headers() -> dict:
    token = base64.b64encode(f"{settings.medusa_api_key}:".encode()).decode()
    return {"Authorization": f"Basic {token}", "Content-Type": "application/json"}


def create_draft(dev: Device) -> dict:
    if not enabled():
        raise RuntimeError("Medusa export is not configured (REFURB_MEDUSA_URL / REFURB_MEDUSA_API_KEY)")
    url = settings.medusa_url.rstrip("/") + "/admin/products"
    with httpx.Client(timeout=30) as client:
        resp = client.post(url, json=build_payload(dev), headers=_headers())
    resp.raise_for_status()
    data = resp.json()
    product = data.get("product", data)
    dev.medusa_product_id = product.get("id")
    return {"id": product.get("id"), "admin_url": settings.medusa_url.rstrip("/") + f"/app/products/{product.get('id')}"}
