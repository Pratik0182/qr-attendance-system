import ipaddress
import logging
from fastapi import Request

from app.config import settings

logger = logging.getLogger(__name__)


def _parse_ip(raw: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        addr = ipaddress.ip_address(cleaned)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
            return addr.ipv4_mapped
        return addr
    except ValueError:
        return None


def get_client_ip(request: Request, trusted_proxy_hops: int | None = None) -> str:
    """Extract the real client IP safely behind reverse proxies.

    When trusted_proxy_hops == 0, ignore X-Forwarded-For completely so clients cannot spoof it.
    When trusted_proxy_hops > 0, walk from the right of X-Forwarded-For because each trusted
    proxy appends the peer IP to the right edge; attacker-supplied leading values are ignored.
    """
    hops = settings.TRUSTED_PROXY_HOPS if trusted_proxy_hops is None else max(0, trusted_proxy_hops)
    peer_host = request.client.host if request.client else ""

    if hops > 0:
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            if parts:
                idx = max(0, len(parts) - hops)
                parsed = _parse_ip(parts[idx])
                if parsed is not None:
                    return str(parsed)

    parsed_peer = _parse_ip(peer_host)
    return str(parsed_peer) if parsed_peer is not None else peer_host


def ip_in_allowed_cidrs(client_ip: str, cidrs: list[str] | None = None) -> bool:
    """Return True if client_ip falls within any configured campus CIDR allowlist entry."""
    allowlist = settings.CAMPUS_ALLOWED_CIDRS if cidrs is None else cidrs
    if not allowlist:
        return False
    client = _parse_ip(client_ip)
    if client is None:
        return False
    for raw_cidr in allowlist:
        try:
            network = ipaddress.ip_network(raw_cidr.strip(), strict=False)
            if client in network:
                return True
        except ValueError:
            logger.warning("Ignoring invalid CIDR entry in CAMPUS_ALLOWED_CIDRS: %s", raw_cidr)
    return False


def validate_same_network(
    client_ip: str,
    teacher_ip: str,
    prefix_len: int | None = None,
    allowed_cidrs: list[str] | None = None,
) -> bool:
    """Check whether client and teacher share the same campus network.

    If CAMPUS_ALLOWED_CIDRS is configured, a client inside those CIDRs is always accepted
    (useful for NAT campus Wi-Fi with public egress IPs). Otherwise, both IPs must be private
    and belong to the same subnet prefix.
    """
    cidrs = settings.CAMPUS_ALLOWED_CIDRS if allowed_cidrs is None else allowed_cidrs
    if cidrs:
        return ip_in_allowed_cidrs(client_ip, cidrs)

    prefix = settings.SUBNET_PREFIX_LENGTH if prefix_len is None else prefix_len
    client = _parse_ip(client_ip)
    teacher = _parse_ip(teacher_ip)

    if client is None or teacher is None:
        logger.warning("Invalid IP passed for network validation: client=%r teacher=%r", client_ip, teacher_ip)
        return False

    if client.version != teacher.version:
        return False

    if not client.is_private or not teacher.is_private:
        logger.warning("Public IP rejected in local subnet check (client=%s, teacher=%s).", client, teacher)
        return False

    max_prefix = 32 if client.version == 4 else 128
    bounded_prefix = max(8, min(prefix, max_prefix))
    client_net = ipaddress.ip_network(f"{client}/{bounded_prefix}", strict=False)
    teacher_net = ipaddress.ip_network(f"{teacher}/{bounded_prefix}", strict=False)
    return client_net == teacher_net
