"""Importing a Medusa buyback purchase order ("Begagnat inköp") as a lot."""
import pytest

from app.db import SessionLocal
from app.models import Device
from app.services import devices as devsvc
from app.services import medusa, purchase_import


def _po(items, **kw):
    return {"id": "po_1", "reference": "PO-202612-0007", "display_id": 7, "kind": "BUYBACK", "status": "CONFIRMED",
            "supplier": {"name": "Testbolaget AB"}, "items": items, **kw}


def _lot(db, lot):
    return list(db.query(Device).filter(Device.lot == lot).order_by(Device.id))


def test_import_creates_one_device_per_unit_and_is_repeatable():
    db = SessionLocal()
    try:
        po = _po([
            {"id": "poitem_a", "title": "Dell Latitude 7400 i5 16 GB", "quantity": 3, "unit_cost": 1200,
             "serial_numbers": ["IMP-A1", "IMP-A2"]},
            {"id": "poitem_b", "title": "HP EliteBook 840 G6", "quantity": 2, "unit_cost": 900, "serial_numbers": []},
        ])
        r = purchase_import.import_purchase_order(db, po)
        db.commit()
        assert len(r.created) == 5
        devs = _lot(db, "PO-202612-0007")
        assert len(devs) == 5
        assert {d.serial for d in devs if d.serial} == {"IMP-A1", "IMP-A2"}
        assert sum(d.purchase_price for d in devs) == 3 * 1200 + 2 * 900
        assert all(d.status == "received" for d in devs)
        assert "Testbolaget AB" in devs[0].notes

        # Same order again: nothing new. Then the seller sends the third serial: it fills the blank device.
        assert purchase_import.import_purchase_order(db, po).created == []
        po["items"][0]["serial_numbers"].append("IMP-A3")
        r = purchase_import.import_purchase_order(db, po)
        db.commit()
        assert r.created == [] and len(r.serials_set) == 1
        assert len(_lot(db, "PO-202612-0007")) == 5
    finally:
        db.close()


def test_import_adopts_a_machine_booked_in_before_the_import():
    db = SessionLocal()
    try:
        early = devsvc.create(db, serial="IMP-EARLY", model="ThinkPad T490")
        db.commit()
        r = purchase_import.import_purchase_order(db, _po(
            [{"id": "poitem_c", "title": "Lenovo ThinkPad T490", "quantity": 1, "unit_cost": 800,
              "serial_numbers": ["imp-early"]}], reference="PO-202612-0008"))
        db.commit()
        assert r.attached == [early.asset_tag] and r.created == []
        db.refresh(early)
        assert early.lot == "PO-202612-0008" and early.purchase_price == 800
    finally:
        db.close()


def test_only_buyback_orders_are_imported():
    db = SessionLocal()
    try:
        with pytest.raises(ValueError):
            purchase_import.import_purchase_order(db, _po([], kind="STOCK"))
        with pytest.raises(ValueError):
            purchase_import.import_purchase_order(db, _po([], status="CANCELLED"))
    finally:
        db.close()


def test_lots_page_import_route(client, monkeypatch):
    po = _po([{"id": "poitem_d", "title": "Dell OptiPlex 7090", "quantity": 2, "unit_cost": 500, "serial_numbers": []}],
             reference="PO-202612-0009")
    monkeypatch.setattr(medusa, "fetch_purchase_order", lambda ref: po)
    r = client.post("/lots/import", data={"reference": "PO-202612-0009"}, follow_redirects=False)
    assert r.status_code == 303
    assert "lot=PO-202612-0009" in r.headers["location"]

    def missing(ref):
        raise medusa.PurchaseOrderNotFound(f"No buyback purchase order {ref} in Medusa")

    monkeypatch.setattr(medusa, "fetch_purchase_order", missing)
    r = client.post("/lots/import", data={"reference": "PO-404"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/lots?flash=")
