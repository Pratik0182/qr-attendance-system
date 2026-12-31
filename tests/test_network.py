import unittest
from types import SimpleNamespace

from app.utils.network import get_client_ip, validate_same_network


def _fake_request(peer_ip: str, xff: str = ""):
    headers = {}
    if xff:
        headers["x-forwarded-for"] = xff
    return SimpleNamespace(client=SimpleNamespace(host=peer_ip), headers=headers)


class NetworkValidationTests(unittest.TestCase):
    def test_same_private_subnet_passes(self):
        self.assertTrue(validate_same_network("192.168.1.24", "192.168.1.99", prefix_len=24, allowed_cidrs=[]))
        self.assertTrue(validate_same_network("10.12.4.5", "10.12.99.8", prefix_len=16, allowed_cidrs=[]))

    def test_different_subnets_fail(self):
        self.assertFalse(validate_same_network("192.168.1.24", "192.168.2.24", prefix_len=24, allowed_cidrs=[]))
        self.assertFalse(validate_same_network("10.1.0.5", "172.16.0.5", prefix_len=16, allowed_cidrs=[]))

    def test_public_and_invalid_ips_fail_without_allowlist(self):
        self.assertFalse(validate_same_network("8.8.8.8", "8.8.8.9", prefix_len=24, allowed_cidrs=[]))
        self.assertFalse(validate_same_network("192.168.1.10", "1.1.1.1", prefix_len=24, allowed_cidrs=[]))
        self.assertFalse(validate_same_network("not-an-ip", "192.168.1.10", prefix_len=24, allowed_cidrs=[]))

    def test_campus_allowed_cidrs_accepts_nat_public_ip(self):
        cidrs = ["203.0.113.0/24"]
        self.assertTrue(validate_same_network("203.0.113.42", "198.51.100.5", allowed_cidrs=cidrs))
        self.assertFalse(validate_same_network("198.51.100.9", "198.51.100.5", allowed_cidrs=cidrs))

    def test_xff_spoofing_ignored_with_zero_trusted_hops(self):
        req = _fake_request("203.0.113.5", xff="192.168.1.99")
        self.assertEqual(get_client_ip(req, trusted_proxy_hops=0), "203.0.113.5")

    def test_xff_reads_from_right_with_trusted_proxy_hops(self):
        # Attacker prepends spoofed 192.168.1.99; proxy appends real peer 10.20.30.40
        req = _fake_request("127.0.0.1", xff="192.168.1.99, 10.20.30.40")
        self.assertEqual(get_client_ip(req, trusted_proxy_hops=1), "10.20.30.40")

        req_two = _fake_request("127.0.0.1", xff="192.168.1.99, 10.20.30.40, 10.0.0.1")
        self.assertEqual(get_client_ip(req_two, trusted_proxy_hops=2), "10.20.30.40")


if __name__ == "__main__":
    unittest.main()
