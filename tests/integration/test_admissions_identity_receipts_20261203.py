"""Programme identity migration must not authorize duplicate public sends."""
import json
from unittest.mock import Mock

from predoc_pipeline.core.admissions_intelligence import legacy_delivery_key
from predoc_pipeline.publish.admissions import authorize_reissue, publish_official_admissions
from tests.core.test_admissions_programme_identity_20261203 import NOW, catalog, record


def test_original_programme_preserves_legacy_receipt_but_sibling_is_independent(tmp_path):
    original = record(programme="economics")
    original["legacy_delivery_key"] = legacy_delivery_key(original)
    sibling = record(programme="population-studies")
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(catalog([original, sibling])))
    receipts = tmp_path / "receipts.json"
    old_receipt = {
        "state": "confirmed", "message_id": 21, "deadline_iso": "2027-01-15",
        "sent_at": "2026-12-01T10:00:00Z",
    }
    receipts.write_text(json.dumps({
        "version": 1, "deliveries": {original["legacy_delivery_key"]: old_receipt},
    }))
    telegram = Mock()
    telegram.send_message.return_value = 22
    assert publish_official_admissions(
        path, receipts, telegram, chat_id="test", enabled=True, now=NOW,
    ) == 1
    assert telegram.send_message.call_count == 1
    journal = json.loads(receipts.read_text(encoding="utf-8"))
    assert journal["deliveries"][original["legacy_delivery_key"]] == old_receipt
    assert publish_official_admissions(
        path, receipts, telegram, chat_id="test", enabled=True, now=NOW,
    ) == 0


def test_reissue_can_select_one_explicit_programme_without_touching_its_sibling(tmp_path):
    from predoc_pipeline.core.admissions_intelligence import programme_delivery_key

    first = record(programme="economics")
    second = record(programme="population-studies")
    first_key, second_key = programme_delivery_key(first), programme_delivery_key(second)
    path = tmp_path / "receipts.json"
    second_receipt = {"state": "confirmed", "message_id": 24}
    path.write_text(json.dumps({"version": 1, "deliveries": {
        first_key: {"state": "confirmed", "message_id": 23}, second_key: second_receipt,
    }}))
    authorize_reissue(path, institution=first["institution"], country_code="DE",
                      programme_id="economics", original_message_id=23,
                      deleted_confirmed=True, now=NOW)
    deliveries = json.loads(path.read_text(encoding="utf-8"))["deliveries"]
    assert deliveries[first_key]["state"] == "reissue_authorized"
    assert deliveries[second_key] == second_receipt
