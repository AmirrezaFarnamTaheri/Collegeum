"""Review application cannot insert, relabel or replay a production listing."""
import copy
import unittest

from tests.core.test_official_vacancy_evidence_20261203 import evidence, observation
from tools.apply_official_vacancy_reviews import reconcile


class OfficialReviewApplication(unittest.TestCase):
    def test_apply_is_idempotent_and_preserves_receipts_and_unrelated_records(self):
        original = [observation(), observation(id=999, url_hash="other", telegram_message_id=234)]
        reviews = [{"listing_id": 366, "url_hash": "permanent-bookmark-key",
                    "evidence": evidence()}]
        corrected = reconcile(original, reviews)
        self.assertEqual(corrected[1], original[1])
        self.assertEqual(corrected[0]["telegram_message_id"], 119)
        self.assertEqual(corrected[0]["source_url"], original[0]["source_url"])
        self.assertEqual(reconcile(corrected, reviews), corrected)

    def test_wrong_identity_fails_without_mutating_input(self):
        original = [observation()]
        saved = copy.deepcopy(original)
        with self.assertRaisesRegex(ValueError, "durable listing"):
            reconcile(original, [{"listing_id": 366, "url_hash": "wrong", "evidence": evidence()}])
        self.assertEqual(original, saved)


if __name__ == "__main__":
    unittest.main()
