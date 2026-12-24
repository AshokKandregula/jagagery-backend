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
    if proxies and forwarded[0] and len(forwarded) >= proxies:
        address = forwarded[-proxies]
    try:
        is_ipv6 = ip_address(address).version == 6
    except ValueError:
        return address
    return str(ip_network(f'{address}/64', strict=False)) if is_ipv6 else address
