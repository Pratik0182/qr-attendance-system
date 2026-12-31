import base64
import json
import os
import unittest
from unittest.mock import patch

from app.config import Settings
from app.services.qr_service import generate_qr_image_b64
from app.utils.security import (
    create_signed_token,
    hash_password,
    safe_redirect_path,
    sanitize_csv_cell,
    verify_password,
    verify_signed_token,
)


class SecurityTests(unittest.TestCase):
    def test_signed_token_round_trip(self):
        payload = {"c": "CSBB254", "exp": 1900000000, "ip": "192.168.1.10", "sid": 1, "n": "abc"}
        token = create_signed_token(payload)
        self.assertEqual(verify_signed_token(token), payload)

    def test_tampered_payload_is_rejected(self):
        token = create_signed_token({"c": "CSBB254", "exp": 1900000000})
        raw = json.loads(base64.urlsafe_b64decode(token.encode()).decode())
        raw["payload"]["c"] = "CSBB999"
        tampered = base64.urlsafe_b64encode(json.dumps(raw).encode()).decode()
        with self.assertRaises(ValueError):
            verify_signed_token(tampered)

    def test_non_dict_and_malformed_tokens_raise_value_error(self):
        non_dict = base64.urlsafe_b64encode(json.dumps(["not", "an", "object"]).encode()).decode()
        bad_sig = base64.urlsafe_b64encode(json.dumps({"payload": {"a": 1}, "sig": 123}).encode()).decode()
        bad_payload = base64.urlsafe_b64encode(json.dumps({"payload": "abc", "sig": "deadbeef"}).encode()).decode()
        bad_utf8 = base64.urlsafe_b64encode(b"\xff\xfe\xfd").decode()

        for broken in ("", "not-valid-base64!!!", non_dict, bad_sig, bad_payload, bad_utf8):
            with self.subTest(token=broken):
                with self.assertRaises(ValueError):
                    verify_signed_token(broken)

    def test_bcrypt_hash_and_long_password_support(self):
        hashed = hash_password("FacultyPass@2026", rounds=4)
        self.assertTrue(verify_password("FacultyPass@2026", hashed))
        self.assertFalse(verify_password("WrongPass@2026", hashed))
        self.assertFalse(verify_password("FacultyPass@2026", "not-a-valid-hash"))

        long_pw = "x" * 120
        long_hash = hash_password(long_pw, rounds=4)
        self.assertTrue(verify_password(long_pw, long_hash))
        self.assertFalse(verify_password(long_pw + "y", long_hash))

    def test_safe_redirect_blocks_open_redirects(self):
        self.assertEqual(safe_redirect_path("/teacher/dashboard/CS101"), "/teacher/dashboard/CS101")
        self.assertEqual(safe_redirect_path("https://evil.example/steal"), "/")
        self.assertEqual(safe_redirect_path("//evil.example/steal"), "/")
        self.assertEqual(safe_redirect_path("/\\evil.example"), "/")
        self.assertEqual(safe_redirect_path("javascript:alert(1)"), "/")

    def test_csv_formula_injection_sanitized(self):
        self.assertEqual(sanitize_csv_cell("=CMD|' /C calc'!A0"), "'=CMD|' /C calc'!A0")
        self.assertEqual(sanitize_csv_cell("+1+1"), "'+1+1")
        self.assertEqual(sanitize_csv_cell("@SUM(A1)"), "'@SUM(A1)")
        self.assertEqual(sanitize_csv_cell("Aarav Sharma"), "Aarav Sharma")

    def test_production_requires_strong_secret_key(self):
        with patch.dict(os.environ, {"APP_ENV": "production", "SECRET_KEY": "change-me-in-production"}, clear=False):
            with self.assertRaises(RuntimeError):
                Settings()

    def test_generate_qr_image_b64_returns_valid_png_base64(self):
        encoded = generate_qr_image_b64("sample-qr-token")
        raw = base64.b64decode(encoded)
        self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
