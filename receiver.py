"""One on-demand, one-sender HTTPS session. Never serves album contents."""

import fcntl
import hashlib
import ipaddress
import os
import secrets
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import TCPServer, ThreadingMixIn
from urllib.parse import unquote

from photos import MAX_FILE


def private(ip):
    return any(
        ipaddress.IPv4Address(ip) in ipaddress.ip_network(net)
        for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")
    )


def address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for _, name in sorted(
            socket.if_nameindex(), key=lambda t: not t[1].startswith("wl")
        ):
            if not name.startswith(("wl", "en", "eth", "usb")):
                continue
            try:
                ip = socket.inet_ntoa(
                    fcntl.ioctl(s, 0x8915, struct.pack("256s", name.encode()))[20:24]
                )
                if private(ip):
                    return ip
            except OSError:
                pass
    raise OSError("No LAN address")


class Receiver:
    def __init__(
        self, inbox, notify, address_override=None, port=8443, cert=None, key=None
    ):
        self.inbox = inbox
        self.notify = notify
        self.lock = threading.RLock()
        self.upload = threading.Lock()
        self.ip = address_override or address()
        if not private(self.ip):
            raise ValueError("Use private IPv4")
        self.invite = secrets.token_urlsafe(24)
        self.token = None
        self.code = None
        self.state = "waiting"
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        with tempfile.TemporaryDirectory() as tmp:
            if not cert:
                key = Path(tmp) / "key.pem"
                cert = Path(tmp) / "cert.pem"
                subprocess.run(
                    [
                        "openssl",
                        "req",
                        "-newkey",
                        "ec",
                        "-pkeyopt",
                        "ec_paramgen_curve:prime256v1",
                        "-nodes",
                        "-x509",
                        "-days",
                        "1",
                        "-subj",
                        "/CN=Orchard Frame",
                        "-addext",
                        "subjectAltName=IP:" + self.ip,
                        "-keyout",
                        str(key),
                        "-out",
                        str(cert),
                    ],
                    check=True,
                    timeout=10,
                    stderr=subprocess.DEVNULL,
                )
            self.tls.load_cert_chain(cert, key)
            pem = (
                Path(cert).read_text().split("-----END CERTIFICATE-----")[0]
                + "-----END CERTIFICATE-----"
            )
            self.fingerprint = (
                hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest().upper()
            )
        self.server = Server((self.ip, port), Handler)
        self.server.app = self
        self.url = f"https://{self.ip}:{self.server.server_port}/#{self.invite}"
        self.until = time.monotonic() + 120
        self.server.timeout = 0.35
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        try:
            while self.live():
                try:
                    self.server.handle_request()
                except (ValueError, OSError):
                    break
        finally:
            self.server.server_close()

    def live(self):
        return self.state != "closed" and time.monotonic() < self.until

    def approve(self):
        with self.lock:
            if self.live() and self.state == "pending":
                self.state = "paired"
                self.until = time.monotonic() + 600

    def close(self):
        with self.lock:
            self.state = "closed"
            self.token = self.invite = None
            self.server.server_close()

    def valid(self, auth):
        with self.lock:
            return (
                self.live()
                and self.token
                and secrets.compare_digest(auth, "Bearer " + self.token)
            )

    def commit(self, tmp, dest):
        with self.lock:
            if not self.live() or self.state != "paired":
                raise PermissionError()
            os.rename(tmp, dest)
            self.notify(dest / "display.jpg")


class Server(ThreadingMixIn, TCPServer):
    """Browsers may open spare TLS sockets before making any request."""

    daemon_threads = True
    allow_reuse_address = True

    def server_bind(self):
        super().server_bind()
        self.server_name, self.server_port = self.server_address
        self.slots = threading.BoundedSemaphore(4)

    def process_request(self, request, client_address):
        if not private(client_address[0]) or not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(12)
            with self.app.tls.wrap_socket(request, server_side=True) as tls:
                self.finish_request(tls, client_address)
                tls.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        finally:
            request.close()
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body="", mime="text/plain"):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/" and self.server.app.live():
            return self.reply(
                200, Path(__file__).with_name("phone.html").read_text(), "text/html"
            )
        self.reply(404)

    def do_POST(self):
        a = self.server.app
        if (
            self.headers.get("Origin", "https://" + self.headers.get("Host", ""))
            != "https://" + self.headers.get("Host", "")
            or "Transfer-Encoding" in self.headers
        ):
            return self.reply(403)
        auth = self.headers.get("Authorization", "")
        if not auth.isascii():
            return self.reply(403)
        if self.path == "/pair":
            with a.lock:
                if not (
                    a.live()
                    and a.state == "waiting"
                    and secrets.compare_digest(auth, "Bearer " + a.invite)
                ):
                    return self.reply(403)
                a.token = secrets.token_urlsafe(32)
                a.code = f"{secrets.randbelow(1000000):06}"
                a.state = "pending"
                data = a.token + " " + a.code
            return self.reply(200, data)
        if not a.valid(auth):
            return self.reply(403)
        if self.path == "/status":
            return self.reply(200, a.state)
        if self.path != "/photo" or a.state != "paired":
            return self.reply(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size > MAX_FILE:
                return self.reply(413, "File too large")
            if not a.upload.acquire(blocking=False):
                return self.reply(409, "Wait for the current photo")
            try:
                added = a.inbox.receive(
                    unquote(self.headers.get("X-Filename", "")),
                    self.rfile,
                    size,
                    a.commit,
                )
            finally:
                a.upload.release()
            self.reply(
                201 if added else 200,
                "Sent to the frame" if added else "Already on the frame",
            )
        except PermissionError:
            self.reply(403, "Session closed")
        except ValueError:
            self.reply(422, "Check the filename, size or format")
        except OSError:
            self.reply(507, "Check space on the frame")
