import unittest

from app.utils.network import validate_same_network


class NetworkValidationTests(unittest.TestCase):
    def test_same_private_subnet_passes(self):
        self.assertTrue(validate_same_network("192.168.1.24", "192.168.1.99"))
        self.assertTrue(validate_same_network("10.12.4.5", "10.12.99.8", prefix_len=16))

    def test_different_subnets_fail(self):
        self.assertFalse(validate_same_network("192.168.1.24", "192.168.2.24", prefix_len=24))
        self.assertFalse(validate_same_network("10.1.0.5", "172.16.0.5"))

    def test_public_and_invalid_ips_fail(self):
        self.assertFalse(validate_same_network("8.8.8.8", "8.8.8.9"))
        self.assertFalse(validate_same_network("192.168.1.10", "1.1.1.1"))
        self.assertFalse(validate_same_network("not-an-ip", "192.168.1.10"))


if __name__ == "__main__":
    unittest.main()
