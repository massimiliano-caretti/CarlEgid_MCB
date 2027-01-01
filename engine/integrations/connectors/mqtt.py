"""
The MQTT connector (CN-6) through paho-mqtt 2.x (https://eclipse.dev/paho/files/paho.mqtt.python/html/, the
CallbackAPIVersion.VERSION2 callbacks), imported only when called.

    settings  integrations.connectors.services.mqtt:
                url: mqtt://broker.lan:1883    (mqtts://broker.lan:8883 = TLS; or a bare host[:port])
                account: carlegid              (the broker user; none for an anonymous broker)
                options: {tls: true}           (TLS on a mqtt:// address too); ca_file: the broker's CA;
                                               verify_tls: false only for a self-signed test broker (the doctor
                                               says so)
    secret    CARLEGID_CONNECTOR_MQTT or data/secrets/connector_mqtt: the broker password (optional)

Rules:
  - reads: `subscribe` listens to topic filters (the + and # wildcards allowed, as MQTT defines them) for a bounded
    time (at most MAX_SECONDS) and message count (at most MAX_MESSAGES), then disconnects: the retained messages
    arrive at once, the rest as they are published. Each payload is cut at payload_bytes (default 4 KB, at most
    64 KB): text when it is UTF-8, else base64;
  - the write: `publish` (one message on one topic, no wildcard; retain off unless asked) exists only with
    `writes: true` and each call is confirmed in a dialog (tool.py);
  - a fresh client per call (a random client id, clean session, no automatic reconnection), disconnected after it;
    paho's network loop is driven by hand in a worker thread, so nothing runs between calls.
"""

from __future__ import annotations

import asyncio
import secrets
import ssl
import time
from typing import Any

from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.drivers import load
from engine.integrations.connectors.remote import check_address, content_of, endpoint, scrub, upload_bytes
from engine.integrations.connectors.spec import ConnectorError, ConnectorSpec, Operation

MAX_SECONDS = 60
MAX_MESSAGES = 500
MAX_TOPICS = 20
MAX_PAYLOAD = 65_536
DEFAULT_PAYLOAD = 4096
MAX_PUBLISH = 256_000
STEP_S = 0.1


def check_topic(topic: Any, wildcards: bool) -> str:
    """A topic name (publish) or filter (subscribe) as MQTT 3.1.1 / 5 define them; ConnectorError otherwise."""
    text = str(topic if topic is not None else "")
    if not text or len(text.encode("utf-8")) > 65535 or "\x00" in text:
        raise ConnectorError(f"MQTT: not a usable topic ({text[:60]!r})", kind="invalid_input")
    levels = text.split("/")
    for index, level in enumerate(levels):
        if "+" in level or "#" in level:
            if not wildcards:
                raise ConnectorError(f"MQTT: a published topic has no wildcard (+ or #): {text[:60]!r}",
                                     kind="invalid_input")
            if level not in ("+", "#") or (level == "#" and index != len(levels) - 1):
                raise ConnectorError(f"MQTT: + and # fill a whole level, # only the last one: {text[:60]!r}",
                                     kind="invalid_input")
    return text


def bounded_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        return min(max(int(value if value not in (None, "") else default), low), high)
    except (TypeError, ValueError):
        return default


class MqttRunner:
    def __init__(self, spec: ConnectorSpec, config: ServiceConfig, credential: Credential):
        self.spec = spec
        self.config = config
        self.credential = credential

    async def call(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        mqtt = load("paho.mqtt.client")
        scheme, host, port = endpoint(self.config.url, "MQTT", ("mqtt", "mqtts"), 1883, tls_port=("mqtts", 8883))
        tls = scheme == "mqtts" or self.config.options.get("tls") is True
        if operation.name == "subscribe":
            plan = self._subscription(arguments)
            limit = self.config.timeout_s + plan["seconds"]
        elif operation.name == "publish":
            plan = self._publication(arguments)
            limit = self.config.timeout_s
        else:
            raise ConnectorError(f"MQTT: unknown operation {operation.name}", kind="invalid_input")
        await check_address(host, port, "MQTT")
        secret = self.credential.raw()
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._session, mqtt, host, port, tls, operation.name,
                                                            plan, secret), limit + 5)
        except asyncio.TimeoutError:
            raise ConnectorError(f"MQTT: no answer within {limit:.0f} s") from None
        except ConnectorError:
            raise
        except Exception as exc:                          # a refused connection, a TLS failure...
            raise ConnectorError(f"MQTT {operation.name}: {type(exc).__name__}: {scrub(str(exc), secret)[:300]}") \
                from None

    # ------------------------------------------------------------------ the arguments

    def _subscription(self, arguments: dict[str, Any]) -> dict[str, Any]:
        topics = arguments.get("topics")
        if isinstance(topics, str):
            topics = [topics]
        if not isinstance(topics, list) or not topics or len(topics) > MAX_TOPICS:
            raise ConnectorError(f"MQTT: topics must be a list of 1 to {MAX_TOPICS} topic filters",
                                 kind="invalid_input")
        return {"topics": [check_topic(item, wildcards=True) for item in topics],
                "seconds": bounded_int(arguments.get("seconds"), 5, 1, MAX_SECONDS),
                "max_messages": bounded_int(arguments.get("max_messages"), 50, 1, MAX_MESSAGES),
                "payload_bytes": bounded_int(arguments.get("payload_bytes"), DEFAULT_PAYLOAD, 16, MAX_PAYLOAD),
                "qos": bounded_int(arguments.get("qos"), 0, 0, 1)}

    def _publication(self, arguments: dict[str, Any]) -> dict[str, Any]:
        payload = upload_bytes({"content": arguments.get("payload"), "base64": arguments.get("base64")}, "MQTT")
        if len(payload) > MAX_PUBLISH:
            raise ConnectorError(f"MQTT: at most {MAX_PUBLISH:,} bytes per message", kind="invalid_input")
        return {"topic": check_topic(arguments.get("topic"), wildcards=False), "payload": payload,
                "qos": bounded_int(arguments.get("qos"), 0, 0, 1), "retain": arguments.get("retain") is True}

    # ------------------------------------------------------------------ the session (worker thread)

    def _client(self, mqtt: Any, tls: bool, secret: str) -> Any:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"carlegid-{secrets.token_hex(6)}",
                             clean_session=True, reconnect_on_failure=False)
        if hasattr(client, "connect_timeout"):
            client.connect_timeout = self.config.timeout_s
        if self.config.account:
            client.username_pw_set(self.config.account, secret or None)
        if tls:
            client.tls_set(ca_certs=self.config.ca_file or None, cert_reqs=ssl.CERT_REQUIRED)
            if not self.config.verify_tls:
                client.tls_insecure_set(True)
        return client

    def _session(self, mqtt: Any, host: str, port: int, tls: bool, name: str, plan: dict[str, Any],
                 secret: str) -> dict[str, Any]:
        client = self._client(mqtt, tls, secret)
        state: dict[str, Any] = {"connected": False, "refused": "", "messages": [], "dropped": 0}

        def on_connect(client_, userdata, flags, reason_code, properties=None):
            if getattr(reason_code, "is_failure", False):
                state["refused"] = str(reason_code)
                return
            state["connected"] = True
            if name == "subscribe":
                client_.subscribe([(topic, plan["qos"]) for topic in plan["topics"]])

        def on_message(client_, userdata, message):
            if len(state["messages"]) >= plan["max_messages"]:
                state["dropped"] += 1
                return
            payload = bytes(message.payload or b"")
            state["messages"].append({"topic": message.topic, "qos": message.qos, "retain": bool(message.retain),
                                      **content_of(payload, plan["payload_bytes"])})

        client.on_connect = on_connect
        client.on_message = on_message
        client.connect(host, port, keepalive=max(15, int(plan.get("seconds", 0)) + 10))
        try:
            self._until(client, mqtt, state, lambda: state["connected"] or state["refused"], self.config.timeout_s)
            if state["refused"]:
                raise ConnectorError(f"MQTT: the broker refused the connection: {state['refused']}", kind="refused")
            if not state["connected"]:
                raise ConnectorError(f"MQTT: no answer from the broker within {self.config.timeout_s:.0f} s")
            if name == "subscribe":
                self._until(client, mqtt, state, lambda: len(state["messages"]) >= plan["max_messages"],
                            plan["seconds"])
                messages = state["messages"]
                return {"topics": plan["topics"], "seconds": plan["seconds"], "messages": messages,
                        "count": len(messages), "truncated": len(messages) >= plan["max_messages"]}
            info = client.publish(plan["topic"], plan["payload"], qos=plan["qos"], retain=plan["retain"])
            if getattr(info, "rc", 0) != 0:
                raise ConnectorError(f"MQTT: publish failed ({mqtt.error_string(info.rc)})")
            self._until(client, mqtt, state, info.is_published, self.config.timeout_s)
            if not info.is_published():
                raise ConnectorError("MQTT: the broker did not confirm the message in time")
            return {"ok": True, "topic": plan["topic"], "bytes": len(plan["payload"]), "qos": plan["qos"],
                    "retain": plan["retain"]}
        finally:
            try:
                client.disconnect()
                client.loop(timeout=STEP_S)               # sends the DISCONNECT
            except Exception:                             # closing never hides the call's own answer or error
                pass

    @staticmethod
    def _until(client: Any, mqtt: Any, state: dict, done, seconds: float) -> None:
        """Runs paho's network loop until `done()` or `seconds` have passed; a network error ends the call."""
        deadline = time.monotonic() + seconds
        while not done() and time.monotonic() < deadline:
            code = client.loop(timeout=STEP_S)
            if code != 0 and not state["refused"]:
                raise ConnectorError(f"MQTT: the connection ended ({mqtt.error_string(code)})")
