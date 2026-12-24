"""Requests to URLs a user typed in (webhook subscriptions). Without care such a request can be pointed at the
server's own network, so: https on port 443 or 8443 only, the name must resolve to public addresses only, the
connection goes to the address that was checked (a second DNS answer can't swap it), redirects are not followed,
and the time and the response size are limited."""
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit

PORTS = (443, 8443)
TIMEOUT = 10
RESERVED = (".example", ".test", ".invalid")  # never resolve; allowed in the demo, which delivers to a mock


class Refused(ValueError):
    pass


def parse(url):
    """(host, port, path) of an allowed URL, else Refused with the reason."""
    if not isinstance(url, str) or len(url) > 500 or any(c.isspace() or ord(c) < 32 for c in url):
        raise Refused("not a valid URL")
    try:
        u = urlsplit(url)
        port = u.port or 443
    except ValueError:
        raise Refused("not a valid URL")
    if u.scheme != "https":
        raise Refused("webhook URLs must use https")
    if u.username or u.password:
        raise Refused("no user name or password in the URL")
    host = (u.hostname or "").rstrip(".")
    if not host or port not in PORTS:
        raise Refused(f"port must be one of {', '.join(map(str, PORTS))}")
    return host, port, (u.path or "/") + (f"?{u.query}" if u.query else "")


def public(address):
    ip = ipaddress.ip_address(address.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


def resolve(host, port, lookup=socket.getaddrinfo):
    """Every address of the host, refused if any of them is private, loopback, link-local or otherwise not public."""
    try:
        found = sorted({r[4][0] for r in lookup(host, port, type=socket.SOCK_STREAM)})
    except (OSError, UnicodeError):
        raise ConnectionError(f"{host} does not resolve")
    if not found or not all(public(a) for a in found):
        raise Refused(f"{host} points to an address inside a private network")
    return found


def allowed(url, lookup=socket.getaddrinfo):
    """Check at subscribe time. The same check runs again at every delivery."""
    host, port, _ = parse(url)
    if host.endswith(RESERVED):
        return
    try:
        resolve(host, port, lookup)
    except ConnectionError as e:
        raise Refused(str(e))


class _Pinned(http.client.HTTPSConnection):
    def __init__(self, host, port, address, context):
        super().__init__(host, port, timeout=TIMEOUT, context=context)
        self._address, self._tls = address, context

    def connect(self):
        sock = socket.create_connection((self._address, self.port), self.timeout)
        self.sock = self._tls.wrap_socket(sock, server_hostname=self.host)


def post(url, body, headers, lookup=socket.getaddrinfo, connection=_Pinned):
    host, port, path = parse(url)
    address = resolve(host, port, lookup)[0]
    conn = connection(host, port, address, ssl.create_default_context())
    try:
        conn.request("POST", path, body=body.encode(), headers={"Content-Type": "application/json", "User-Agent": "Relay", **headers})
        r = conn.getresponse()
        r.read(4096)
        if not 200 <= r.status < 300:
            raise ConnectionError(f"{host} answered {r.status}")
        return {"status": r.status}
    finally:
        conn.close()
