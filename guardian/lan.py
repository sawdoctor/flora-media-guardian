"""Optional authenticated HTTPS on a single private IPv4 interface."""
from http.server import ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
import os
import ssl
import stat
from threading import BoundedSemaphore

PRIVATE = tuple(IPv4Network(s) for s in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def addresses(config):
    if not isinstance(config, dict) or set(config) != {"address", "clients"}:
        raise ValueError("Expected an address and client network")
    if not all(isinstance(value, str) for value in config.values()):
        raise ValueError("Use numeric IPv4 settings")
    address = IPv4Address(config["address"])
    clients = IPv4Network(config["clients"], strict=True)
    if (not any(clients.subnet_of(net) for net in PRIVATE) or
            not 24 <= clients.prefixlen <= 30 or address not in clients or
            address in (clients.network_address, clients.broadcast_address)):
        raise ValueError("Use an explicit host address in a private /24 to /30 network")
    return str(address), clients


def listener(config, directory):
    host, clients = addresses(config)
    cert, key = directory / "server.crt", directory / "server.key"
    for path in (cert, key):
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_mode & 0o077 or not 0 < info.st_size <= 65536):
            raise ValueError("Check private certificate and key files")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key, password=lambda: b"")
    return host, clients, context


class LocalHTTPS(ThreadingHTTPServer):
    """Check the peer before TLS. A stalled handshake cannot block the accept loop."""

    def __init__(self, access, port, handler):
        host, self.clients, self.context = access
        self.slots = BoundedSemaphore(16)
        super().__init__((host, port), handler)

    def verify_request(self, request, client_address):
        ip = IPv4Address(client_address[0])
        return ip in self.clients and ip not in (self.clients.network_address, self.clients.broadcast_address)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def finish_request(self, request, client_address):
        request.settimeout(5)
        try:
            with self.context.wrap_socket(request, server_side=True) as secured:
                super().finish_request(secured, client_address)
        except (ssl.SSLError, ConnectionError, TimeoutError):
            # Invalid TLS and disconnected peers receive no HTTP response.
            pass
