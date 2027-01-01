"""
ONVIF without extra libraries: SOAP 1.2 over HTTP on the LOCAL network (nothing goes to the Internet).

  discover()            WS-Discovery: one Probe multicast to 239.255.255.250:3702, the ProbeMatches heard within
                        the timeout (device service addresses, name / hardware / location scopes)
  OnvifClient           device service of one camera, with WS-Security UsernameToken (password digest):
                        capabilities() -> service addresses (Media, PTZ, Events); profiles(); stream_uri();
                        ptz_move() (ContinuousMove for N seconds, then Stop); goto_preset(); pull_events()
                        (CreatePullPointSubscription + PullMessages)
  parse_events(xml)     the notification messages of an ONVIF event XML (a PullMessages answer, a saved file):
                        time, topic, source and data items, and whether it is a motion event

XML from cameras is untrusted: a document with a DOCTYPE / ENTITY declaration is refused before parsing.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import socket
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

MULTICAST = ("239.255.255.250", 3702)
HTTP_TIMEOUT_S = 10.0
MAX_ANSWER_BYTES = 4 * 1024 * 1024        # a SOAP answer of a camera; more is refused (a hostile device on the LAN)
MAX_EVENTS = 200
MOTION_TOPICS = ("motion", "cellmotiondetector", "motiondetector", "motionalarm")
MOTION_KEYS = ("ismotion", "state", "motion", "motionactive")

NS = {
    "s": "http://www.w3.org/2003/05/soap-envelope",
    "wsse": "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd",
    "wsu": "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd",
    "tds": "http://www.onvif.org/ver10/device/wsdl",
    "trt": "http://www.onvif.org/ver10/media/wsdl",
    "tptz": "http://www.onvif.org/ver20/ptz/wsdl",
    "tev": "http://www.onvif.org/ver10/events/wsdl",
    "tt": "http://www.onvif.org/ver10/schema",
}
PASSWORD_DIGEST = ("http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0"
                   "#PasswordDigest")
NONCE_ENCODING = ("http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0"
                  "#Base64Binary")


class OnvifError(RuntimeError):
    """A camera answered with a SOAP fault, or could not be reached."""


# --------------------------------------------------------------------------- #
# XML helpers
# --------------------------------------------------------------------------- #

def parse_xml(text: str | bytes) -> ET.Element:
    """Parses untrusted XML (DOCTYPE / ENTITY refused: no entity expansion)."""
    raw = text.decode("utf-8", "replace") if isinstance(text, bytes) else str(text or "")
    head = raw[:4096].upper()
    if "<!DOCTYPE" in head or "<!ENTITY" in raw.upper():
        raise OnvifError("XML with a DOCTYPE / ENTITY declaration refused")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise OnvifError(f"invalid XML: {exc}") from None


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def find_all(element: ET.Element, name: str) -> list[ET.Element]:
    """Descendants with this local name, whatever their namespace."""
    return [node for node in element.iter() if local(node.tag) == name]


def find_text(element: ET.Element, name: str) -> str:
    found = find_all(element, name)
    return (found[0].text or "").strip() if found else ""


# --------------------------------------------------------------------------- #
# WS-Discovery
# --------------------------------------------------------------------------- #

def probe_message(message_id: str | None = None) -> bytes:
    message_id = message_id or f"uuid:{uuid.uuid4()}"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
        'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
        'xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
        f'<e:Header><w:MessageID>{message_id}</w:MessageID>'
        '<w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
        '<w:Action e:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>'
        '</e:Header><e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>'
    ).encode("utf-8")


def _scope(scopes: list[str], kind: str) -> str:
    from urllib.parse import unquote

    prefix = f"onvif://www.onvif.org/{kind}/"
    values = [unquote(s[len(prefix):]).replace("_", " ") for s in scopes if s.lower().startswith(prefix)]
    return values[0] if values else ""


def parse_probe_matches(data: bytes | str, sender: str = "") -> list[dict[str, Any]]:
    """The devices of one ProbeMatches answer."""
    root = parse_xml(data)
    devices = []
    for match in find_all(root, "ProbeMatch"):
        xaddrs = find_text(match, "XAddrs").split()
        scopes = find_text(match, "Scopes").split()
        devices.append({"address": sender, "xaddrs": xaddrs, "endpoint": find_text(match, "Address"),
                        "name": _scope(scopes, "name"), "hardware": _scope(scopes, "hardware"),
                        "location": _scope(scopes, "location")})
    return devices


def _discover_blocking(timeout: float) -> list[tuple[bytes, str]]:
    answers = []
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.settimeout(0.3)
        sock.sendto(probe_message(), MULTICAST)
        deadline = time.monotonic() + max(float(timeout), 0.5)
        while time.monotonic() < deadline:
            try:
                data, (host, _port) = sock.recvfrom(65535)
            except socket.timeout:
                continue
            answers.append((data, host))
    finally:
        sock.close()
    return answers


async def discover(timeout: float = 3.0,
                   receive: Callable[[float], list[tuple[bytes, str]]] | None = None) -> list[dict[str, Any]]:
    """ONVIF cameras answering on the LAN (one entry per device service address)."""
    answers = await asyncio.to_thread(receive or _discover_blocking, timeout)
    devices: dict[str, dict] = {}
    for data, host in answers:
        try:
            found = parse_probe_matches(data, host)
        except OnvifError:
            continue
        for device in found:
            key = (device["xaddrs"] or [device["endpoint"] or host])[0]
            devices.setdefault(key, device)
    return list(devices.values())


# --------------------------------------------------------------------------- #
# SOAP client
# --------------------------------------------------------------------------- #

def security_header(user: str, password: str, nonce: bytes | None = None, created: str | None = None) -> str:
    """WS-Security UsernameToken with the password digest Base64(SHA1(nonce + created + password))."""
    if not user:
        return ""
    nonce = nonce if nonce is not None else os.urandom(16)
    created = created or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + password.encode()).digest()).decode()
    return (f'<wsse:Security xmlns:wsse="{NS["wsse"]}" xmlns:wsu="{NS["wsu"]}"><wsse:UsernameToken>'
            f"<wsse:Username>{_escape(user)}</wsse:Username>"
            f'<wsse:Password Type="{PASSWORD_DIGEST}">{digest}</wsse:Password>'
            f'<wsse:Nonce EncodingType="{NONCE_ENCODING}">{base64.b64encode(nonce).decode()}</wsse:Nonce>'
            f"<wsu:Created>{created}</wsu:Created></wsse:UsernameToken></wsse:Security>")


def _escape(text: str) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def envelope(body: str, user: str = "", password: str = "") -> str:
    namespaces = " ".join(f'xmlns:{k}="{v}"' for k, v in NS.items() if k not in ("wsse", "wsu"))
    header = security_header(user, password)
    return (f'<?xml version="1.0" encoding="UTF-8"?><s:Envelope {namespaces}>'
            f"<s:Header>{header}</s:Header><s:Body>{body}</s:Body></s:Envelope>")


Poster = Callable[[str, str], Awaitable[str]]


async def http_post(url: str, payload: str) -> str:
    import httpx

    from engine.core.platform.bounded_download import DownloadTooLarge, read_limited

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S, follow_redirects=False) as client:
            async with client.stream("POST", url, content=payload.encode("utf-8"),
                                     headers={"Content-Type": "application/soap+xml; charset=utf-8"}) as response:
                body = await read_limited(response, MAX_ANSWER_BYTES)
                status = response.status_code
    except DownloadTooLarge:
        raise OnvifError(f"the camera's answer exceeds {MAX_ANSWER_BYTES // 2**20} MB: refused") from None
    except httpx.HTTPError as exc:
        raise OnvifError(f"camera not reachable: {type(exc).__name__}") from None
    text = body.decode("utf-8", "replace")
    if status >= 400 and "Fault" not in text:
        raise OnvifError(f"camera answered HTTP {status}")
    return text


def _host(url: str) -> str:
    from urllib.parse import urlsplit

    try:
        return (urlsplit(str(url)).hostname or "").lower()
    except ValueError:
        return ""


def lan_service(url: str, device_url: str) -> bool:
    """A service address the camera reported may be called: the device's own host, or a LAN / loopback address.
    A camera (or a device pretending to be one) can never send CarlEgid's signed requests to the Internet."""
    import ipaddress

    host = _host(url)
    if not host:
        return False
    if host == _host(device_url):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host.endswith(".local")                     # mDNS names exist only on the local network
    return address.is_private or address.is_link_local or address.is_loopback


@dataclass
class Profile:
    token: str
    name: str = ""
    ptz: bool = False


class OnvifClient:
    """One camera's ONVIF services (addresses read from GetCapabilities, cached)."""

    def __init__(self, device_url: str, user: str = "", password: str = "", post: Poster | None = None):
        self.device_url = device_url
        self.user, self.password = user, password
        self._post = post or http_post
        self._services: dict[str, str] | None = None

    async def call(self, url: str, body: str) -> ET.Element:
        if url != self.device_url and not lan_service(url, self.device_url):
            raise OnvifError(f"the camera reported a service outside the local network ({_host(url) or url!r}): "
                             "refused (ONVIF requests stay on the LAN)")
        root = parse_xml(await self._post(url, envelope(body, self.user, self.password)))
        fault = find_all(root, "Fault")
        if fault:
            reason = find_text(fault[0], "Text") or find_text(fault[0], "Value") or "SOAP fault"
            raise OnvifError(f"the camera refused the request: {reason}")
        return root

    async def capabilities(self) -> dict[str, str]:
        if self._services is None:
            root = await self.call(self.device_url, '<tds:GetCapabilities><tds:Category>All</tds:Category>'
                                                    '</tds:GetCapabilities>')
            services = {}
            for name in ("Media", "PTZ", "Events", "Imaging"):
                nodes = find_all(root, name)
                address = find_text(nodes[0], "XAddr") if nodes else ""
                if address:
                    services[name.lower()] = address
            self._services = services
        return self._services

    async def _service(self, name: str) -> str:
        address = (await self.capabilities()).get(name)
        if not address:
            raise OnvifError(f"this camera has no ONVIF {name} service")
        return address

    async def profiles(self) -> list[Profile]:
        root = await self.call(await self._service("media"), "<trt:GetProfiles/>")
        found = []
        for node in find_all(root, "Profiles"):
            token = node.get("token") or ""
            if token:
                found.append(Profile(token, find_text(node, "Name"), bool(find_all(node, "PTZConfiguration"))))
        return found

    async def stream_uri(self, profile: str) -> str:
        body = ("<trt:GetStreamUri><trt:StreamSetup><tt:Stream>RTP-Unicast</tt:Stream><tt:Transport>"
                "<tt:Protocol>RTSP</tt:Protocol></tt:Transport></trt:StreamSetup>"
                f"<trt:ProfileToken>{_escape(profile)}</trt:ProfileToken></trt:GetStreamUri>")
        return find_text(await self.call(await self._service("media"), body), "Uri")

    async def ptz_move(self, profile: str, pan: float = 0.0, tilt: float = 0.0, zoom: float = 0.0,
                       seconds: float = 0.5, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> None:
        """ContinuousMove at the given speeds (-1..1) for `seconds`, then Stop."""
        def clamp(value: float) -> float:
            return max(-1.0, min(1.0, float(value)))

        address = await self._service("ptz")
        body = (f"<tptz:ContinuousMove><tptz:ProfileToken>{_escape(profile)}</tptz:ProfileToken><tptz:Velocity>"
                f'<tt:PanTilt x="{clamp(pan):.3f}" y="{clamp(tilt):.3f}"/><tt:Zoom x="{clamp(zoom):.3f}"/>'
                "</tptz:Velocity></tptz:ContinuousMove>")
        await self.call(address, body)
        try:
            await sleep(max(0.1, min(float(seconds), 5.0)))
        finally:
            await self.call(address, f"<tptz:Stop><tptz:ProfileToken>{_escape(profile)}</tptz:ProfileToken>"
                                     "<tptz:PanTilt>true</tptz:PanTilt><tptz:Zoom>true</tptz:Zoom></tptz:Stop>")

    async def goto_preset(self, profile: str, preset: str) -> None:
        await self.call(await self._service("ptz"),
                        f"<tptz:GotoPreset><tptz:ProfileToken>{_escape(profile)}</tptz:ProfileToken>"
                        f"<tptz:PresetToken>{_escape(preset)}</tptz:PresetToken></tptz:GotoPreset>")

    async def pull_events(self, seconds: int = 5, limit: int = 50) -> list[dict[str, Any]]:
        """Events the camera signals now (a pull-point subscription that lasts one minute)."""
        root = await self.call(await self._service("events"),
                               "<tev:CreatePullPointSubscription><tev:InitialTerminationTime>PT60S"
                               "</tev:InitialTerminationTime></tev:CreatePullPointSubscription>")
        reference = find_all(root, "SubscriptionReference")
        address = find_text(reference[0], "Address") if reference else ""
        if not address:
            raise OnvifError("the camera gave no event subscription address")
        answer = await self.call(address, f"<tev:PullMessages><tev:Timeout>PT{max(1, min(int(seconds), 30))}S"
                                          f"</tev:Timeout><tev:MessageLimit>{max(1, min(int(limit), MAX_EVENTS))}"
                                          "</tev:MessageLimit></tev:PullMessages>")
        return events_of(answer)


# --------------------------------------------------------------------------- #
# Events
# --------------------------------------------------------------------------- #

def _items(element: ET.Element | None) -> dict[str, str]:
    if element is None:
        return {}
    return {item.get("Name") or "": item.get("Value") or "" for item in find_all(element, "SimpleItem")}


def _is_motion(topic: str, data: dict[str, str]) -> bool | None:
    """True / False for a motion event (its state), None when the event is not about motion."""
    if not any(word in topic.lower().replace("/", "").replace(":", "") for word in MOTION_TOPICS):
        return None
    for key, value in data.items():
        if key.lower() in MOTION_KEYS:
            return value.strip().lower() in ("true", "1", "on", "active")
    return None


def events_of(root: ET.Element) -> list[dict[str, Any]]:
    events = []
    for note in find_all(root, "NotificationMessage")[:MAX_EVENTS]:
        topic = find_text(note, "Topic")
        messages = [m for m in find_all(note, "Message") if m.get("UtcTime")]
        message = messages[0] if messages else None
        source = _items(next(iter(find_all(message, "Source")), None)) if message is not None else {}
        data = _items(next(iter(find_all(message, "Data")), None)) if message is not None else {}
        events.append({"time": message.get("UtcTime") if message is not None else "", "topic": topic,
                       "operation": message.get("PropertyOperation", "") if message is not None else "",
                       "source": source, "data": data, "motion": _is_motion(topic, data)})
    return events


def parse_events(xml: str | bytes) -> list[dict[str, Any]]:
    """The events of an ONVIF event XML (PullMessages answer, notification, saved log)."""
    return events_of(parse_xml(xml))
