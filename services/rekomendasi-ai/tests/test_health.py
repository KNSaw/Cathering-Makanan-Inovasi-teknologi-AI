import unittest

from app.main import create_app


class UjiHealth(unittest.TestCase):
    def test_health(self):
        r = create_app().test_client().get("/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["layanan"], "rekomendasi-ai")


if __name__ == "__main__":
    unittest.main()
