import base64
import json
import unittest

from app.services.qr_service import generate_qr_image_b64
from app.utils.security import create_signed_token, verify_signed_token


class SecurityTests(unittest.TestCase):
    def test_signed_token_round_trip(self):
        payload = {"c": "CSBB 252", "e": 1800000000, "ip": "192.168.1.10"}
        token = create_signed_token(payload)
        self.assertEqual(verify_signed_token(token), payload)

    def test_tampered_payload_is_rejected(self):
        token = create_signed_token({"c": "CSBB 252", "e": 1800000000})
        raw = json.loads(base64.urlsafe_b64decode(token.encode()).decode())
        raw["payload"]["c"] = "CSBB 999"
        tampered = base64.urlsafe_b64encode(json.dumps(raw).encode()).decode()
        with self.assertRaises(ValueError):
            verify_signed_token(tampered)

    def test_non_dict_and_malformed_tokens_raise_value_error(self):
        non_dict = base64.urlsafe_b64encode(json.dumps(["not", "an", "object"]).encode()).decode()
        bad_sig = base64.urlsafe_b64encode(json.dumps({"payload": {"a": 1}, "sig": 123}).encode()).decode()
        bad_payload = base64.urlsafe_b64encode(json.dumps({"payload": "abc", "sig": "deadbeef"}).encode()).decode()
        bad_utf8 = base64.urlsafe_b64encode(b"\xff\xfe\xfd").decode()

        for broken in ("not-valid-base64!!!", non_dict, bad_sig, bad_payload, bad_utf8):
            with self.subTest(token=broken):
                with self.assertRaises(ValueError):
                    verify_signed_token(broken)

    def test_generate_qr_image_b64_returns_valid_png_base64(self):
        encoded = generate_qr_image_b64("sample-qr-token")
        raw = base64.b64decode(encoded)
        self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
