"""Create draft products in the Medusa webshop from a graded device.

Uses the Medusa v2 Admin API with a secret API key (Basic auth). Nothing is published:
the product is created with status "draft" so a person can add photos and publish it.
"""
from __future__ import annotations

import base64

import httpx

from ..config import settings
from ..models import Device
from . import impact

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
    if dev.report_url:
        lines.append(f"Testrapport för just denna dator: {dev.report_url}")
    saved = impact.estimate(dev.chassis)["saved_kg"]
    lines.append(f"Att köpa den här datorn rekonditionerad i stället för ny undviker uppskattningsvis {saved} kg CO2e "
                 "(studiegenomsnitt, inte uppmätt på denna maskin).")
    return "\n\n".join(lines)


def build_payload(dev: Device) -> dict:
    # Medusa v2 stores amounts in major units (kronor), not öre: 3495 kr is sent as 3495.
    price = round(dev.sale_price or 0, 2)
    payload = {
        "title": dev.title,
        "status": "draft",
        "description": describe(dev),
        "metadata": {"asset_tag": dev.asset_tag, "serial": dev.serial, "grade": dev.grade, "cpu": dev.cpu,
                     "ram_mb": dev.ram_total_mb, "storage": dev.storage_summary, "battery_health": dev.battery_health,
                     "report_url": dev.report_url},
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


class PurchaseOrderNotFound(LookupError):
    pass


def _admin_get(client: httpx.Client, path: str, params: dict | None = None) -> dict:
    resp = client.get(settings.medusa_url.rstrip("/") + path, params=params, headers=_headers())
    resp.raise_for_status()
    return resp.json()


def fetch_purchase_order(reference: str) -> dict:
    """A buyback purchase order ("Begagnat inköp") from Yardlo's Medusa admin API, by reference (PO-202612-0001)
    or number (1). Raises PurchaseOrderNotFound when there is no such buyback order."""
    if not enabled():
        raise RuntimeError("Medusa is not configured (REFURB_MEDUSA_URL / REFURB_MEDUSA_API_KEY)")
    ref = reference.strip().lstrip("#")
    if not ref:
        raise PurchaseOrderNotFound("Enter a purchase order reference")
    base = "/admin/yardlo/purchasing/purchase-orders"
    with httpx.Client(timeout=30) as client:
        found = _admin_get(client, base, {"q": ref, "kind": "BUYBACK", "limit": 20}).get("purchase_orders", [])
        match = next((o for o in found if (o.get("reference") or "").lower() == ref.lower()), None)
        if match is None and ref.isdigit():
            match = next((o for o in found if str(o.get("display_id")) == ref), None)
        if match is None:
            raise PurchaseOrderNotFound(f"No buyback purchase order {ref} in Medusa")
        return _admin_get(client, f"{base}/{match['id']}")["purchase_order"]
