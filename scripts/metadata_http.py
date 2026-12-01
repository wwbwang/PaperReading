"""Network recovery shared by the public metadata importers."""

import socket
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass


def can_retry_dns_with_proxy(error, url):
    if not isinstance(error, URLError) or not isinstance(error.reason, socket.gaierror):
        return False
    destination = urlsplit(url)
    return bool(getproxies().get(destination.scheme) and not proxy_bypass(destination.netloc))
