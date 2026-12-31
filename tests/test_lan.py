"""Fictional demo, disposable certificate, isolated loopback connections."""
from base64 import b64encode
from contextlib import closing
import http.client
from ipaddress import IPv4Network
from pathlib import Path
import secrets
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest

from guardian import demo, lan, web

CONFIG = {"address": "10.20.30.5", "clients": "10.20.30.0/24"}


class Settings(unittest.TestCase):
    def test_explicit_network(self):
        self.assertEqual(lan.addresses(CONFIG), ("10.20.30.5", IPv4Network("10.20.30.0/24")))
        for conf in [None, {}, dict(CONFIG, other=False), dict(CONFIG, clients=0)]:
            with self.assertRaises(ValueError):
                lan.addresses(conf)

    def test_reject_wildcard_public_or_ambiguous(self):
        for address in ("0.0.0.0", "10.20.30.0", "10.20.30.255", "10.20.31.5",
                        "127.0.0.1", "router", "::", 0):
            with self.assertRaises(ValueError):
                lan.addresses(dict(CONFIG, address=address))
        for clients in ("0.0.0.0/0", "10.0.0.0/8", "10.20.30.1/24", "10.20.30.5/32"):
            with self.assertRaises(ValueError):
                lan.addresses(dict(CONFIG, clients=clients))
        with self.assertRaises(ValueError):
            lan.addresses(dict(address="203.0.113.5", clients="203.0.113.0/24"))

    def test_peer_allowlist(self):
        server = object.__new__(lan.LocalHTTPS)
        server.clients = IPv4Network(CONFIG["clients"])
        self.assertTrue(server.verify_request(None, ("10.20.30.99", 8766)))
        for ip in ("10.20.31.1", "10.20.30.0", "10.20.30.255", "127.0.0.1"):
            self.assertFalse(server.verify_request(None, (ip, 12345)))

    def test_no_key_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                lan.listener(CONFIG, directory)
            cert = directory / "server.crt"
            key = directory / "server.key"
            cert.write_text("invalid")
            cert.chmod(0o600)
            key.symlink_to(cert)
            with self.assertRaises(ValueError):
                lan.listener(CONFIG, directory)
            key.unlink()
            key.write_text("invalid")
            key.chmod(0o644)
            with self.assertRaises(ValueError):
                lan.listener(CONFIG, directory)
            key.chmod(0o600)
            with self.assertRaises(ssl.SSLError):
                lan.listener(CONFIG, directory)


@unittest.skipUnless(shutil.which("openssl"), "openssl is needed for a temporary certificate")
class Login(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        key, cert = root / "server.key", root / "server.crt"
        subprocess.run(["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048", "-days", "1",
                        "-subj", "/CN=demo", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        key.chmod(0o600)
        cert.chmod(0o600)
        folder = root / "demo"
        folder.mkdir()
        demo.seed(folder)
        self.password = secrets.token_urlsafe(24)
        self.client = ssl.create_default_context(cafile=str(cert))
        _, _, context = lan.listener(CONFIG, root)
        # Use the loopback test interface only, even on hosts with real private addresses.
        access = ("127.0.0.1", IPv4Network("127.0.0.0/24"), context)
        httpd = web.server(folder, 0, self.password, access=access)
        self.addCleanup(httpd.server_close)
        threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(httpd.shutdown)
        self.port = httpd.server_port

    def get(self, path, password=None, context=None):
        with closing(http.client.HTTPSConnection("127.0.0.1", self.port, timeout=3,
                                                 context=context or self.client)) as conn:
            headers = {}
            if password:
                headers["Authorization"] = "Basic " + b64encode(("guardian:" + password).encode()).decode()
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()

    def test_authenticated_routes(self):
        for path in ("/", "/dashboard", "/api/runs", "/api/runs/1", "/style.css"):
            self.assertEqual(self.get(path), (401, b""))
            self.assertEqual(self.get(path, "wrong"), (401, b""))
            self.assertEqual(self.get(path, self.password)[0], 200)
        self.assertIn(b"PAR2 checks", self.get("/dashboard", self.password)[1])

    def test_plain_http_and_untrusted_cert(self):
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.get("/", context=ssl.create_default_context())
        with socket.create_connection(("127.0.0.1", self.port), timeout=3) as sock:
            sock.sendall(b"GET / HTTP/1.0\r\n\r\n")
            try:
                self.assertEqual(sock.recv(512), b"")
            except ConnectionResetError:
                pass
        self.assertEqual(self.get("/")[0], 401)

    def test_idle_handshake_does_not_block_login(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=3):
            self.assertEqual(self.get("/", self.password)[0], 200)
