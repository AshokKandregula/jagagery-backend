"""The internet address a request comes from, for limits on public endpoints."""

from ipaddress import ip_address, ip_network

from django.conf import settings


def client_address(request) -> str:
    """The caller's address; on IPv6 the /64 network, which is what one home or phone is given.

    `X-Forwarded-For` can be made up by the caller, so only the entries written by our own
    proxies count (settings.TRUSTED_PROXY_COUNT).
    """
    address = request.META.get('REMOTE_ADDR', '')
    proxies = settings.TRUSTED_PROXY_COUNT
    forwarded = [hop.strip() for hop in request.headers.get('X-Forwarded-For', '').split(',')]
    if proxies and len(forwarded) >= proxies and forwarded[-proxies]:
        address = forwarded[-proxies]
    try:
        ip = ip_address(address)
    except ValueError:
        return address
    if ip.version == 4:
        return str(ip)
    if ip.ipv4_mapped:   # how a server that listens on IPv6 sees an IPv4 caller
        return str(ip.ipv4_mapped)
    return str(ip_network((ip, 64), strict=False))
