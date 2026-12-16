import unittest

from gemini_quota import get_five_hour_usage


class GeminiUsageTests(unittest.TestCase):
    def setUp(self):
        self.five_hour_bucket = {
            "id": "gemini-5h",
            "window": "5h",
            "remaining_fraction": 0.92,
        }
        self.document = {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {"buckets": [{"id": "3p-5h", "window": "5h", "remaining_fraction": 1}]},
                        {
                            "buckets": [
                                {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.13},
                                self.five_hour_bucket,
                            ],
                        },
                    ],
                },
            },
        }

    def test_selects_gemini_five_hour_bucket_and_converts_remaining_to_used(self):
        self.assertEqual(get_five_hour_usage(self.document), 8.0)

    def test_rejects_missing_remaining_fraction(self):
        del self.five_hour_bucket["remaining_fraction"]
        with self.assertRaises(ValueError):
            get_five_hour_usage(self.document)
