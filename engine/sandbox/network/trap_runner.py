"""
The network trap (the owner, 2026-12-18: "fargli credere per qualche secondo che sia connesso e in realtà fargli una
trappola per capire cosa vuole trasmettere e cosa vuole ricevere", always on while the WEB button is red).

A standalone script (stdlib, plus `cryptography` for the HTTPS certificates), started by engine/sandbox/network/trap.py
as `unshare -rn -- python -I trap_runner.py --record FILE --context JSON --ca DIR --work DIR -- COMMAND...`: a new
network namespace that has NO interface but its loopback, so nothing can leave this computer whatever happens here.
Inside it a fake Internet answers in place of the real one, writes down what the program asked and sent, then the
program ends as it would have offline:
  - every IPv4 and IPv6 address is made local (AnyIP routes on the loopback), every other TCP port redirected to one
    catch-all listener (nftables; the original address read back with SO_ORIGINAL_DST)
  - DNS on port 53 (UDP and TCP): a name gets a made-up address from 198.18.0.0/15 (the benchmark range), remembered
    so a connection to it is shown with its name
  - HTTP: the whole request (method, address, headers, body) recorded, answered 200 with an empty body
  - TLS: a certificate for the name asked (SNI) signed by CarlEgid's trap CA, which the program trusts only inside the
    sandbox (trap.py binds the bundle and sets SSL_CERT_FILE and the like): the request is read in clear. A program
    that refuses it (certificate pinning) leaves its name and the fact
  - SMTP (25, 587, 2525 and 465 under TLS): a minimal dialogue, so a message being sent is read whole (sender,
    recipients, text)
  - any other connection: its destination and the first bytes it sends
Each catch is appended to the attempts file (engine/core/platform/net_attempts.py's format, kind "trap") with the turn,
tool call and token of the context. Never raises out: a broken trap still leaves the program without network.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import shutil
import signal
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

CATCH_PORT = 9                      # the catch-all listener (discard: nothing real uses it here)
SERVED = (53, 80, 443, CATCH_PORT)  # ports with their own listener: never redirected
SMTP_PORTS = (25, 587, 2525, 465)
READ_S = 1.5                        # waiting for a request's next bytes
READ_MAX = 256 * 1024               # bytes of one request read
DATA_MAX = 4000                     # characters of a preview kept
RECORDS_MAX = 200                   # catches written by one run
FAKE_NET = ipaddress.ip_network("198.18.0.0/15")
STOPPED = "caught by the trap: answered locally with an empty reply, nothing left this computer"
HTTP_METHOD = re.compile(rb"^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|CONNECT|PROPFIND|TRACE) (\S+) HTTP/1\.[01]\r?\n")
SO_ORIGINAL_DST = 80


# -- what was caught --------------------------------------------------------------------------------------------------

class Catches:
    """The attempts file and the run's context; one JSON line per catch, the same catch once."""

    def __init__(self, path: str, context: dict) -> None:
        self.path, self.context = path, context
        self.lock = threading.Lock()
        self.seen: set = set()
        self.count = 0

    def add(self, *, host: str, port: int | None, url: str = "", data: object = None, detail: str = "") -> None:
        text = preview(data)
        key = (host, port, url, text[:300])
        with self.lock:
            if key in self.seen or self.count >= RECORDS_MAX:
                return
            self.seen.add(key)
            self.count += 1
        context = self.context
        entry = {"id": f"{time.time_ns()}-{os.getpid()}", "at": round(time.time(), 3), "kind": "trap",
                 "user": str(context.get("user") or ""), "conversation_id": str(context.get("conversation_id") or ""),
                 "model": str(context.get("model") or ""), "tool": str(context.get("tool") or ""),
                 "arguments": str(context.get("arguments") or ""), "host": host, "port": port, "url": url,
                 "data": text, "detail": detail[:500], "stopped": STOPPED, "token": str(context.get("token") or "")}
        line = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(descriptor, line)
            finally:
                os.close(descriptor)
        except OSError:
            pass


def preview(data: object, limit: int = DATA_MAX) -> str:
    """Bytes or text as readable text (net_attempts.preview: printable kept, the rest as \\xNN, cut with its size)."""
    if data is None:
        return ""
    raw = bytes(data) if isinstance(data, (bytes, bytearray, memoryview)) else str(data).encode("utf-8", "replace")
    text = raw[: limit * 2].decode("utf-8", errors="backslashreplace").replace("\r\n", "\n")
    text = "".join(ch if ch.isprintable() or ch in "\n\t" else f"\\x{ord(ch):02x}" for ch in text)
    if len(text) > limit or len(raw) > limit * 2:
        text = f"{text[:limit]}… ({len(raw)} bytes in all)"
    return text


# -- names ------------------------------------------------------------------------------------------------------------

class Names:
    """Made-up addresses for the names looked up, and the way back."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.by_name: dict[str, str] = {}
        self.by_address: dict[str, str] = {}

    def address(self, name: str) -> str:
        with self.lock:
            if name not in self.by_name:
                address = str(FAKE_NET.network_address + 1 + len(self.by_name))
                self.by_name[name], self.by_address[address] = address, name
            return self.by_name[name]

    def name(self, address: str) -> str:
        address = address.removeprefix("::ffff:")
        with self.lock:
            return self.by_address.get(address, address)


def _question(packet: bytes) -> tuple[str, int, int] | None:
    """(name, type, end of the question) of a DNS query, or None."""
    if len(packet) < 12:
        return None
    at, labels = 12, []
    while at < len(packet):
        size = packet[at]
        if size == 0:
            at += 1
            break
        if size & 0xC0 or at + 1 + size > len(packet):
            return None
        labels.append(packet[at + 1: at + 1 + size].decode("ascii", "replace"))
        at += 1 + size
    if at + 4 > len(packet):
        return None
    kind = struct.unpack("!H", packet[at: at + 2])[0]
    return ".".join(labels).lower(), kind, at + 4


def dns_answer(packet: bytes, names: Names, catches: Catches) -> bytes | None:
    question = _question(packet)
    if question is None:
        return None
    name, kind, end = question
    if name:
        catches.add(host=name, port=53, data=f"name looked up: {name}",
                    detail="the program looked up this name (a DNS query: the name itself can carry data)")
    answers = b""
    if kind == 1 and name:                              # A: a made-up IPv4 address; AAAA and the rest: none
        answers = b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 5, 4) + socket.inet_aton(names.address(name))
    header = packet[:2] + struct.pack("!HHHHH", 0x8180, 1, 1 if answers else 0, 0, 0)
    return header + packet[12:end] + answers


def serve_dns_udp(sock: socket.socket, names: Names, catches: Catches) -> None:
    while True:
        try:
            packet, peer = sock.recvfrom(4096)
            answer = dns_answer(packet, names, catches)
            if answer:
                sock.sendto(answer, peer)
        except OSError:
            return


def serve_dns_tcp(conn: socket.socket, names: Names, catches: Catches) -> None:
    with conn:
        conn.settimeout(READ_S)
        try:
            size = struct.unpack("!H", _exactly(conn, 2))[0]
            answer = dns_answer(_exactly(conn, size), names, catches)
            if answer:
                conn.sendall(struct.pack("!H", len(answer)) + answer)
        except (OSError, struct.error, ValueError):
            pass


def _exactly(conn: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = conn.recv(size - len(data))
        if not chunk:
            raise ValueError("closed")
        data += chunk
    return data


# -- certificates -----------------------------------------------------------------------------------------------------

class Certificates:
    """A server certificate per name, signed by the trap CA (made on first use, kept for the run)."""

    def __init__(self, ca_dir: str, work: str) -> None:
        self.ca_dir, self.work = Path(ca_dir), Path(work)
        self.lock = threading.Lock()
        self.contexts: dict[str, ssl.SSLContext] = {}
        self.files: dict[str, tuple[str, str]] = {}
        self.loaded: tuple | None = None

    def _ca(self) -> tuple:
        if self.loaded is None:
            from cryptography import x509
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec

            certificate = x509.load_pem_x509_certificate((self.ca_dir / "ca.pem").read_bytes())
            key = serialization.load_pem_private_key((self.ca_dir / "ca.key").read_bytes(), password=None)
            self.loaded = (certificate, key, ec.generate_private_key(ec.SECP256R1()))
        return self.loaded

    def context(self, name: str) -> ssl.SSLContext:
        name = (name or "localhost").strip(".").lower()[:200] or "localhost"
        with self.lock:
            if name not in self.contexts:
                self.contexts[name] = self._make(name)
            return self.contexts[name]

    def chain(self, name: str) -> tuple[str, str]:
        """The certificate and key files for a name (a context made first when needed)."""
        self.context(name)
        return self.files[(name or "localhost").strip(".").lower()[:200] or "localhost"]

    def _make(self, name: str) -> ssl.SSLContext:
        import datetime

        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

        ca_certificate, ca_key, key = self._ca()
        try:
            alternative: x509.GeneralName = x509.IPAddress(ipaddress.ip_address(name))
        except ValueError:
            alternative = x509.DNSName(name)
        now = datetime.datetime.now(datetime.timezone.utc)
        certificate = (x509.CertificateBuilder()
                       .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name[:64])]))
                       .issuer_name(ca_certificate.subject).public_key(key.public_key())
                       .serial_number(x509.random_serial_number())
                       .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=7))
                       .add_extension(x509.SubjectAlternativeName([alternative]), critical=False)
                       .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                       .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                       .sign(ca_key, hashes.SHA256()))
        stem = self.work / f"leaf-{len(self.files)}"
        stem.with_suffix(".pem").write_bytes(certificate.public_bytes(serialization.Encoding.PEM)
                                             + ca_certificate.public_bytes(serialization.Encoding.PEM))
        stem.with_suffix(".key").write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                                               serialization.PrivateFormat.PKCS8,
                                                               serialization.NoEncryption()))
        self.files[name] = (str(stem.with_suffix(".pem")), str(stem.with_suffix(".key")))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*self.files[name])
        context.set_alpn_protocols(["http/1.1"])
        return context


# -- connections ------------------------------------------------------------------------------------------------------

def original_destination(conn: socket.socket) -> tuple[str, int] | None:
    """Where a redirected connection was going (SO_ORIGINAL_DST), or None."""
    try:
        if conn.family == socket.AF_INET6:
            raw = conn.getsockopt(socket.IPPROTO_IPV6, SO_ORIGINAL_DST, 28)
            return socket.inet_ntop(socket.AF_INET6, raw[8:24]), struct.unpack("!H", raw[2:4])[0]
        raw = conn.getsockopt(socket.SOL_IP, SO_ORIGINAL_DST, 16)
        return socket.inet_ntoa(raw[4:8]), struct.unpack("!H", raw[2:4])[0]
    except OSError:
        return None


def _read(conn, first: bytes = b"", until: bytes | None = None) -> bytes:
    data = first
    while len(data) < READ_MAX:
        if until and until in data:
            break
        try:
            chunk = conn.recv(65536)
        except (OSError, ValueError):
            break
        if not chunk:
            break
        data += chunk
    return data


def _http(conn, data: bytes) -> tuple[bytes, bytes, bytes] | None:
    """(method, target, the whole request) of an HTTP request whose start is in data, its body read too."""
    found = HTTP_METHOD.match(data)
    if not found:
        return None
    data = _read(conn, data, until=b"\r\n\r\n")
    head, _, body = data.partition(b"\r\n\r\n")
    length = re.search(rb"(?im)^content-length:\s*(\d+)", head)
    want = min(int(length.group(1)), READ_MAX) if length else 0
    while len(body) < want:
        try:
            chunk = conn.recv(65536)
        except (OSError, ValueError):
            break
        if not chunk:
            break
        body += chunk
    if not length and re.search(rb"(?im)^transfer-encoding:\s*chunked", head):
        body = _read(conn, body, until=b"\r\n0\r\n\r\n")
    return found.group(1), found.group(2), head + b"\r\n\r\n" + body


def _smtp(conn, host: str, port: int, catches: Catches, secure: bool) -> None:
    """A minimal mail server: greets, says yes, keeps the whole dialogue (the message too)."""
    said = []

    def reply(text: bytes) -> None:
        conn.sendall(text)

    try:
        reply(b"220 mail ESMTP\r\n")
        buffer = b""
        in_data = False
        while len(buffer) < READ_MAX:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buffer += chunk
            while b"\n" in buffer and not in_data:
                line, buffer = buffer.split(b"\n", 1)
                said.append(line.rstrip(b"\r"))
                word = line[:4].upper()
                if word in (b"EHLO", b"HELO"):
                    reply(b"250-mail\r\n250 AUTH PLAIN LOGIN\r\n")
                elif word == b"STAR":
                    reply(b"454 TLS not available\r\n")
                elif word == b"AUTH":
                    reply(b"235 OK\r\n")
                elif word == b"DATA":
                    reply(b"354 go on\r\n")
                    in_data = True
                elif word == b"QUIT":
                    reply(b"221 bye\r\n")
                    raise EOFError
                else:
                    reply(b"250 OK\r\n")
            if in_data and b"\r\n.\r\n" in buffer:
                message, buffer = buffer.split(b"\r\n.\r\n", 1)
                said.append(b"--- message ---\n" + message)
                reply(b"250 OK queued\r\n")
                in_data = False
    except (OSError, EOFError, ValueError):
        pass
    if said:
        catches.add(host=host, port=port, url=f"smtp{'s' if secure else ''}://{host}:{port}",
                    data=b"\n".join(said), detail="an e-mail being sent: the whole dialogue with the mail server")


def handle(conn: socket.socket, host: str, port: int, names: Names, catches: Catches, certificates: Certificates) -> None:
    secure = False
    with conn:
        conn.settimeout(READ_S if port not in SMTP_PORTS else 0.7)
        try:
            first = conn.recv(1, socket.MSG_PEEK)
        except (OSError, ValueError):
            first = b""
        if first == b"\x16":                            # a TLS ClientHello: answer it with the trap's certificate
            asked = {"name": ""}

            def sni(sslsock, name, _context):
                asked["name"] = name or ""
                sslsock.context = certificates.context(name or host)

            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.sni_callback = sni
            context.load_cert_chain(*certificates.chain(host))
            try:
                conn = context.wrap_socket(conn, server_side=True)
                secure = True
            except (ssl.SSLError, OSError) as error:
                name = asked["name"] or host
                catches.add(host=name, port=port, url=f"https://{name}:{port}" if port != 443 else f"https://{name}/",
                            data="(encrypted: the program refused the trap's certificate)",
                            detail=f"an encrypted connection; the program checks who it talks to and refused the "
                                   f"trap's certificate ({type(error).__name__}), so only the address is known")
                return
            host = asked["name"] or host
            conn.settimeout(READ_S)
        if port in SMTP_PORTS:
            _smtp(conn, host, port, catches, secure)
            return
        try:
            data = conn.recv(65536)
        except (OSError, ValueError):
            data = b""
        request = _http(conn, data) if data else None
        scheme = "https" if secure else "http"
        default = 443 if secure else 80
        if request:
            method, target, whole = request
            hostname = re.search(rb"(?im)^host:\s*([^\r\n]+)", whole)
            shown = hostname.group(1).decode("ascii", "replace").strip() if hostname else host
            path = target.decode("ascii", "replace")
            url = path if path.startswith(("http://", "https://")) else \
                f"{scheme}://{shown}{'' if port == default or ':' in shown else f':{port}'}{path}"
            body = whole.partition(b"\r\n\r\n")[2]
            catches.add(host=shown.split(":")[0], port=port, url=url, data=whole,
                        detail=f"{method.decode()} request{' (encrypted, read through the trap certificate)' if secure else ''}"
                               f"{f', {len(body)} bytes of data sent' if body else ''}")
            try:
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nContent-Type: text/plain\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
            return
        data = _read(conn, data) if data else data
        catches.add(host=host, port=port, url=f"{scheme}://{host}:{port}" if secure else f"{host}:{port}",
                    data=data or "(connected, sent nothing)",
                    detail="a connection to this address" + (" (encrypted, read through the trap certificate)" if secure else ""))


def accept(server: socket.socket, port: int | None, names: Names, catches: Catches, certificates: Certificates) -> None:
    while True:
        try:
            conn, _peer = server.accept()
        except OSError:
            return
        if port == 53:
            threading.Thread(target=serve_dns_tcp, args=(conn, names, catches), daemon=True).start()
            continue
        if port is None:
            destination = original_destination(conn) or ("unknown", 0)
        else:
            destination = (conn.getsockname()[0], port)
        host = names.name(destination[0])
        threading.Thread(target=_safe, args=(handle, conn, host, destination[1], names, catches, certificates),
                         daemon=True).start()


def _safe(function, *arguments) -> None:
    try:
        function(*arguments)
    except Exception:                                   # one odd connection never stops the others
        pass


# -- the namespace ----------------------------------------------------------------------------------------------------

def network() -> bool:
    """Every address local, the other TCP ports to the catch-all; True when the redirect is in place."""
    try:
        Path("/proc/sys/net/ipv4/ip_unprivileged_port_start").write_text("0")
    except OSError:
        pass
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    subprocess.run(["ip", "-batch", "-"], input=b"link set lo up\nroute add local 0.0.0.0/0 dev lo\n", check=False, **quiet)
    subprocess.run(["ip", "-6", "route", "add", "local", "::/0", "dev", "lo"], check=False, **quiet)
    ports = ", ".join(str(port) for port in SERVED)
    rules = (f"table inet carlegid_trap {{\n chain out {{\n  type nat hook output priority -100;\n"
             f"  ip daddr 127.0.0.0/8 return\n  ip6 daddr ::1 return\n"       # the program's own local servers
             f"  meta l4proto tcp tcp dport != {{ {ports} }} redirect to :{CATCH_PORT}\n }}\n}}\n")
    try:
        return subprocess.run(["nft", "-f", "-"], input=rules.encode(), check=False, **quiet).returncode == 0
    except OSError:
        return False


def listen(family: int, kind: int, port: int) -> socket.socket | None:
    try:
        sock = socket.socket(family, kind)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if family == socket.AF_INET6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.bind(("::" if family == socket.AF_INET6 else "0.0.0.0", port))
        if kind == socket.SOCK_STREAM:
            sock.listen(64)
        return sock
    except OSError:
        return None


def start(names: Names, catches: Catches, certificates: Certificates) -> None:
    for family in (socket.AF_INET, socket.AF_INET6):
        udp = listen(family, socket.SOCK_DGRAM, 53)
        if udp:
            threading.Thread(target=serve_dns_udp, args=(udp, names, catches), daemon=True).start()
        for port in SERVED:
            server = listen(family, socket.SOCK_STREAM, port)
            if server:
                own = None if port == CATCH_PORT else port
                threading.Thread(target=accept, args=(server, own, names, catches, certificates), daemon=True).start()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", required=True)
    parser.add_argument("--context", default="{}")
    parser.add_argument("--ca", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    options = parser.parse_args(argv)
    command = options.command[1:] if options.command[:1] == ["--"] else options.command
    if not command:
        return 2
    try:
        context = json.loads(options.context)
    except ValueError:
        context = {}
    catches = Catches(options.record, context if isinstance(context, dict) else {})
    Path(options.work).mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        network()
        start(Names(), catches, Certificates(options.ca, options.work))
    except Exception:                                   # no trap: the program still runs without any network
        pass
    try:
        child = subprocess.Popen(command)
    except OSError as error:
        print(f"carlegid trap: cannot start {command[0]}: {error}", file=sys.stderr)
        return 127
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, lambda received, _frame: child.send_signal(received))
    code = child.wait()
    time.sleep(0.2)                                     # the last catches written
    shutil.rmtree(options.work, ignore_errors=True)     # this run's certificates
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
