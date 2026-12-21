from app.models import Device
from app.services import medusa


def test_build_payload_is_draft_with_sku_and_price():
    dev = Device(asset_tag="YL-00042", manufacturer="Dell", model="Latitude 7400", chassis="laptop", cpu="Intel Core i5-8365U",
                 ram_total_mb=16384, storage_summary="256 GB NVMe SSD", grade="B", sale_price=3495.0, battery_health=81,
                 windows_plan="oem", windows_edition="Pro", serial="ABC")
    p = medusa.build_payload(dev)
    assert p["status"] == "draft"
    assert p["title"] == "Dell Latitude 7400"
    assert p["variants"][0]["sku"] == "YL-00042"
    assert p["variants"][0]["prices"][0] == {"amount": 3495.0, "currency_code": "sek"}  # Medusa v2: major units
    assert "Skick: B" in p["description"]
    assert "Windows 11 Pro" in p["description"]
    assert p["metadata"]["asset_tag"] == "YL-00042"


def test_disabled_without_config():
    assert medusa.enabled() is False
