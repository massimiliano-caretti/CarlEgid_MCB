"""
A FAKE Home Assistant server for the tests of the Home Assistant agent (engine/domains/everyday/homeassistant). It speaks the parts of
Home Assistant's REST API (/api/...) and WebSocket API (/api/websocket, auth_required -> auth -> auth_ok, numbered
commands -> "result") the agent uses, on 127.0.0.1 with a free port, with a small home whose numbers the tests
compute independently. No real Home Assistant is ever contacted.

    with running_fake_ha() as fake:          # fake.url, fake.token, fake.calls (service calls), fake.requests
        ...

The fixed history (UTC, Home Assistant time zone "UTC"):
  climate.bedroom    hvac_action heating 2026-10-01 06:00-08:00 and 2026-10-02 06:00-07:30  -> 3.5 h
  light.kitchen      on 2026-10-01 18:00-20:00 and 2026-10-02 19:00-23:00                  -> 6 h
  sensor.living_room_temperature  20 (00:00) 22 (12:00) on 10-01, 21 from 10-02 00:00     -> mean 21.0 over 48 h
Statistics (daily change, kWh): grid import 5.0 + 7.5, export 1.0 + 1.5, solar 3.0 + 4.0 on 10-01 / 10-02.
"""

import copy
import io
import json
import re
import socket
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone

TOKEN = "fake-ha-token-0123456789abcdef.ABCDEF"


def _t(text: str) -> str:
    return text + "+00:00"


def _epoch(text: str) -> float:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


class FakeHA:
    def __init__(self):
        self.token = TOKEN
        self.url = ""
        self.calls: list[dict] = []           # service calls received
        self.requests: list[str] = []         # every REST / WebSocket command received
        self.supervised = False
        # search/related answers (Home Assistant's search of the items a script / automation uses); None = the
        # command is unknown, as on a server without the search integration
        self.related: dict | None = {"script.morning_routine": {"entity": ["light.kitchen"]},
                                     "automation.blinds_at_sunset": {"entity": ["cover.living_room_blinds"]}}
        self.written: dict[str, dict] = {}    # config API writes
        self.check_result = "valid"
        self.areas = [
            {"area_id": "living_room", "name": "Living Room", "aliases": ["Soggiorno", "Salotto"]},
            {"area_id": "bedroom", "name": "Bedroom", "aliases": ["Camera da letto"]},
            {"area_id": "kitchen", "name": "Kitchen", "aliases": ["Cucina"]},
            {"area_id": "garage", "name": "Garage", "aliases": []},
            {"area_id": "bathroom", "name": "Bathroom", "aliases": ["Bagno"]},
        ]
        self.devices = [
            {"id": "dev_ceiling", "name": "Ceiling lamp", "area_id": "living_room", "manufacturer": "IKEA",
             "model": "TRADFRI"},
            {"id": "dev_thermo", "name": "Thermostat", "area_id": "bedroom", "manufacturer": "Tado", "model": "V3"},
        ]
        self.registry = [
            {"entity_id": "light.living_room_ceiling", "device_id": "dev_ceiling", "area_id": None},
            {"entity_id": "light.living_room_floor_lamp", "area_id": "living_room"},
            {"entity_id": "light.kitchen", "area_id": "kitchen"},
            {"entity_id": "light.bedroom", "area_id": "bedroom"},
            {"entity_id": "climate.bedroom", "device_id": "dev_thermo"},
            {"entity_id": "cover.living_room_blinds", "area_id": "living_room"},
            {"entity_id": "cover.garage_door", "area_id": "garage"},
            {"entity_id": "lock.front_door", "area_id": "living_room"},
            {"entity_id": "switch.bathroom_heater", "area_id": "bathroom"},
            {"entity_id": "switch.coffee_machine", "area_id": "kitchen"},
            {"entity_id": "sensor.living_room_temperature", "area_id": "living_room"},
            {"entity_id": "sensor.zigbee_plug_power", "area_id": "kitchen", "platform": "zha"},
            {"entity_id": "camera.front_door", "area_id": "living_room"},
        ]

        def state(eid, value, name, **attributes):
            return {"entity_id": eid, "state": value, "last_changed": _t("2026-10-02T23:00:00"),
                    "last_updated": _t("2026-10-02T23:00:00"), "attributes": {"friendly_name": name, **attributes}}

        self.states = {s["entity_id"]: s for s in [
            state("light.living_room_ceiling", "on", "Living Room Ceiling", brightness=200),
            state("light.living_room_floor_lamp", "on", "Floor Lamp"),
            state("light.kitchen", "off", "Kitchen Light"),
            state("light.bedroom", "off", "Bedroom Light"),
            state("climate.bedroom", "heat", "Bedroom Thermostat", temperature=19, current_temperature=18.5,
                  hvac_action="heating"),
            state("cover.living_room_blinds", "open", "Living Room Blinds", device_class="shade", current_position=100),
            state("cover.garage_door", "closed", "Garage Door", device_class="garage"),
            state("lock.front_door", "locked", "Front Door"),
            state("switch.bathroom_heater", "off", "Bathroom Heater"),
            state("switch.coffee_machine", "off", "Coffee Machine"),
            state("sensor.living_room_temperature", "21.5", "Living Room Temperature", unit_of_measurement="°C",
                  device_class="temperature"),
            state("sensor.energy_import", "1234.5", "Grid Import", unit_of_measurement="kWh"),
            state("sensor.zigbee_plug_power", "unavailable", "Zigbee Plug Power"),
            state("scene.movie_night", "2026-10-01T20:00:00+00:00", "Movie Night", id="1001",
                  entity_id=["light.living_room_ceiling", "cover.living_room_blinds"]),
            state("scene.goodnight", "unknown", "Goodnight", id="1002", entity_id=["lock.front_door", "light.bedroom"]),
            state("script.morning_routine", "off", "Morning Routine"),
            state("automation.blinds_at_sunset", "on", "Blinds at sunset", id="1700000000001",
                  last_triggered="2026-10-02T18:40:00+00:00"),
            state("camera.front_door", "idle", "Front Door Camera", brand="Reolink"),
        ]}
        self.services = {
            "light": ["turn_on", "turn_off", "toggle"], "switch": ["turn_on", "turn_off", "toggle"],
            "climate": ["set_temperature", "set_hvac_mode", "turn_on", "turn_off"],
            "cover": ["open_cover", "close_cover", "set_cover_position", "stop_cover"],
            "lock": ["lock", "unlock", "open"], "scene": ["turn_on", "apply"],
            "script": ["turn_on", "turn_off", "morning_routine"], "automation": ["trigger", "turn_on", "turn_off"],
            "notify": ["mobile_app_phone", "persistent_notification"],
            "homeassistant": ["turn_on", "turn_off", "toggle", "restart"],
        }
        self.configs = {
            "automation": {"1700000000001": {
                "id": "1700000000001", "alias": "Blinds at sunset", "description": "",
                "triggers": [{"trigger": "sun", "event": "sunset"}],
                "conditions": [],
                "actions": [{"action": "cover.close_cover", "target": {"entity_id": "cover.living_room_blinds"}}],
                "mode": "single"}},
            "script": {"morning_routine": {"alias": "Morning Routine", "sequence": [
                {"action": "light.turn_on", "target": {"entity_id": "light.kitchen"}}]}},
            "scene": {"1001": {"id": "1001", "name": "Movie Night", "entities": {
                "light.living_room_ceiling": {"state": "on", "brightness": 60},
                "cover.living_room_blinds": {"state": "closed"}}}},
        }
        self.history = {
            "climate.bedroom": [("2026-10-01T00:00:00", "heat", "idle"), ("2026-10-01T06:00:00", "heat", "heating"),
                                ("2026-10-01T08:00:00", "heat", "idle"), ("2026-10-02T06:00:00", "heat", "heating"),
                                ("2026-10-02T07:30:00", "heat", "idle")],
            "light.kitchen": [("2026-10-01T00:00:00", "off", None), ("2026-10-01T18:00:00", "on", None),
                              ("2026-10-01T20:00:00", "off", None), ("2026-10-02T19:00:00", "on", None),
                              ("2026-10-02T23:00:00", "off", None)],
            "sensor.living_room_temperature": [("2026-10-01T00:00:00", "20", None),
                                               ("2026-10-01T12:00:00", "22", None),
                                               ("2026-10-02T00:00:00", "21", None)],
        }
        self.statistics = {
            "sensor.energy_import": [("2026-10-01T00:00:00", 5.0), ("2026-10-02T00:00:00", 7.5)],
            "sensor.energy_export": [("2026-10-01T00:00:00", 1.0), ("2026-10-02T00:00:00", 1.5)],
            "sensor.solar_energy": [("2026-10-01T00:00:00", 3.0), ("2026-10-02T00:00:00", 4.0)],
        }
        self.backups = [
            {"backup_id": "abc123", "name": "Automatic backup 2026.10.0", "date": "2026-10-01T03:00:00+00:00",
             "agents": {"backup.local": {"size": 52428800, "protected": False}}},
            {"backup_id": "def456", "name": "Before update", "date": "2026-09-20T03:00:00+00:00",
             "agents": {"backup.local": {"size": 41943040, "protected": False}}},
        ]
        self.lovelace = {"title": "Home", "views": [{"title": "Living", "path": "living", "cards": [
            {"type": "entities", "entities": ["light.living_room_ceiling", "lock.front_door"]},
            {"type": "thermostat", "entity": "climate.bedroom"}]}]}

    # ------------------------------------------------------------------ #
    def apply(self, domain: str, service: str, data: dict) -> list[dict]:
        ids = data.get("entity_id") or []
        ids = [ids] if isinstance(ids, str) else ids
        changed = []
        for entity_id in ids:
            entity = self.states.get(entity_id)
            if entity is None:
                continue
            kind = entity_id.split(".")[0]
            value = entity["state"]
            if service == "turn_on":
                value = "on" if kind in ("light", "switch", "fan", "automation", "script") else value
            elif service == "turn_off":
                value = "off" if kind in ("light", "switch", "fan", "automation", "script") else value
            elif service == "toggle":
                value = "off" if value == "on" else "on"
            elif service == "open_cover":
                value = "open"
            elif service == "close_cover":
                value = "closed"
            elif service == "lock":
                value = "locked"
            elif service == "unlock":
                value = "unlocked"
            elif service == "set_temperature":
                entity["attributes"]["temperature"] = data.get("temperature")
            elif service == "set_cover_position":
                entity["attributes"]["current_position"] = data.get("position")
            entity["state"] = value
            changed.append(copy.deepcopy(entity))
        return changed

    def history_for(self, entity_id: str, start: float, end: float, attributes: bool) -> list[dict]:
        rows = self.history.get(entity_id) or []
        result = []
        for index, (when, state, action) in enumerate(rows):
            moment = _epoch(when + "+00:00")
            following = _epoch(rows[index + 1][0] + "+00:00") if index + 1 < len(rows) else float("inf")
            if moment > end or following <= start:
                continue
            item = {"entity_id": entity_id, "state": state, "last_changed": _t(when)}
            if attributes and action is not None:
                item["attributes"] = {"hvac_action": action, "friendly_name": "Bedroom Thermostat"}
            result.append(item)
        return result

    def validate(self, message: dict) -> dict:
        result = {}
        for key in ("triggers", "trigger", "conditions", "condition", "actions", "action"):
            if key not in message:
                continue
            items = message[key] if isinstance(message[key], list) else [message[key]]
            if key.startswith("trigger"):
                bad = [i for i in items if not (isinstance(i, dict) and (i.get("trigger") or i.get("platform")))]
                error = "required key not provided @ data['trigger']" if bad else None
            elif key.startswith("action"):
                bad = [i for i in items if not (isinstance(i, dict) and set(i) & {"action", "service", "delay",
                                                                                 "scene", "event", "wait_template"})]
                error = "Unable to determine action" if bad else None
            else:
                error = None
            result[key] = {"valid": error is None, "error": error}
        return result

    def statistics_during(self, message: dict) -> dict:
        start, end = _epoch(message["start_time"]), _epoch(message["end_time"])
        result = {}
        for statistic_id in message.get("statistic_ids") or []:
            rows = []
            for when, change in self.statistics.get(statistic_id, []):
                moment = _epoch(when + "+00:00")
                if start <= moment < end:
                    rows.append({"start": moment * 1000, "end": (moment + 86400) * 1000, "change": change})
            if rows:
                result[statistic_id] = rows
        return result

    def ws_command(self, message: dict):
        """(success, result-or-error) of one WebSocket command."""
        kind = message.get("type")
        self.requests.append(f"ws:{kind}")
        if kind == "config/area_registry/list":
            return True, self.areas
        if kind == "config/device_registry/list":
            return True, self.devices
        if kind == "config/entity_registry/list":
            return True, self.registry
        if kind == "validate_config":
            return True, self.validate(message)
        if kind == "recorder/statistics_during_period":
            return True, self.statistics_during(message)
        if kind == "recorder/get_statistics_metadata":
            return True, [{"statistic_id": i, "statistics_unit_of_measurement": "kWh"}
                          for i in message.get("statistic_ids") or []]
        if kind == "energy/get_prefs":
            return True, {"energy_sources": [
                {"type": "grid", "flow_from": [{"stat_energy_from": "sensor.energy_import"}],
                 "flow_to": [{"stat_energy_to": "sensor.energy_export"}]},
                {"type": "solar", "stat_energy_from": "sensor.solar_energy"}],
                "device_consumption": [{"stat_consumption": "sensor.fridge_energy"}]}
        if kind == "system_log/list":
            return True, [{"name": "homeassistant.components.zha", "message": ["Device 0x1234 did not respond"],
                           "level": "ERROR", "source": ["zha/core.py", 10], "count": 4},
                          {"name": "homeassistant.components.http", "message": ["Login attempt failed"],
                           "level": "WARNING", "source": ["http/ban.py", 1], "count": 1},
                          {"name": "homeassistant.core", "message": ["Started"], "level": "INFO", "count": 1}]
        if kind == "trace/list":
            return True, [{"item_id": "1700000000001", "run_id": "r1", "state": "stopped",
                           "script_execution": "error", "error": "Entity cover.living_room_blinds unavailable",
                           "timestamp": {"start": "2026-10-02T18:40:00+00:00"}, "last_step": "action/0"},
                          {"item_id": "1700000000001", "run_id": "r0", "state": "stopped",
                           "script_execution": "finished", "timestamp": {"start": "2026-10-01T18:41:00+00:00"}}]
        if kind == "repairs/list_issues":
            return True, {"issues": [{"domain": "zha", "issue_id": "device_offline", "severity": "warning"}]}
        if kind == "lovelace/config":
            if message.get("url_path") == "missing":
                return False, {"code": "config_not_found", "message": "No config found."}
            return True, self.lovelace
        if kind == "backup/info":
            return True, {"backups": self.backups, "backing_up": False}
        if kind in ("backup/generate_with_automatic_settings", "backup/restore"):
            self.calls.append({"domain": "backup", "service": kind, "data": message})
            return True, {"backup_job_id": "job1"}
        if kind == "supervisor/api":
            if not self.supervised:
                return False, {"code": "unknown_command", "message": "Unknown command."}
            endpoint = message.get("endpoint")
            if endpoint == "/addons":
                return True, {"addons": [{"name": "Mosquitto broker", "version": "6.4.1", "state": "started",
                                          "update_available": True}]}
            return True, {"version": "2026.10.0", "endpoint": endpoint}
        if kind == "search/related" and self.related is not None:
            return True, self.related.get(message.get("item_id"), {})
        if kind == "camera/stream":
            return True, {"url": "/api/hls/abc/master_playlist.m3u8"}
        return False, {"code": "unknown_command", "message": "Unknown command."}

    # ------------------------------------------------------------------ #
    def app(self):
        from fastapi import FastAPI, Request, WebSocket
        from fastapi.responses import JSONResponse, PlainTextResponse, Response

        app = FastAPI()
        fake = self

        def authorized(request: Request) -> bool:
            return request.headers.get("authorization") == f"Bearer {fake.token}"

        @app.middleware("http")
        async def auth(request: Request, call_next):
            fake.requests.append(f"{request.method} {request.url.path}")
            if request.url.path.startswith("/api") and not authorized(request):
                return JSONResponse({"message": "Unauthorized"}, status_code=401)
            return await call_next(request)

        @app.get("/api/")
        async def status():
            return {"message": "API running."}

        @app.get("/api/config")
        async def config():
            return {"version": "2026.10.0", "location_name": "Casa Test", "time_zone": "UTC", "state": "RUNNING",
                    "unit_system": {"temperature": "°C"}, "components": ["light", "climate"], "config_dir": "/config"}

        @app.get("/api/states")
        async def states():
            return list(fake.states.values())

        @app.get("/api/states/{entity_id}")
        async def one_state(entity_id: str):
            if entity_id not in fake.states:
                return JSONResponse({"message": "Entity not found."}, status_code=404)
            return fake.states[entity_id]

        @app.get("/api/services")
        async def services():
            return [{"domain": d, "services": {s: {"fields": {}} for s in names}} for d, names in fake.services.items()]

        @app.post("/api/services/{domain}/{service}")
        async def call(domain: str, service: str, request: Request):
            data = json.loads(await request.body() or b"{}")
            if service not in fake.services.get(domain, []):
                return JSONResponse({"message": f"Service {domain}.{service} not found."}, status_code=400)
            fake.calls.append({"domain": domain, "service": service, "data": data})
            changed = fake.apply(domain, service, data)
            if "return_response" in request.query_params:
                return {"changed_states": changed, "service_response": {"ok": True}}
            return changed

        @app.get("/api/history/period/{start}")
        async def history(start: str, request: Request):
            params = request.query_params
            begin, end = _epoch(start), _epoch(params.get("end_time"))
            attributes = "no_attributes" not in params
            ids = [i for i in params.get("filter_entity_id", "").split(",") if i]
            return [rows for rows in (fake.history_for(i, begin, end, attributes) for i in ids) if rows]

        @app.get("/api/logbook/{start}")
        async def logbook(start: str, request: Request):
            entity = request.query_params.get("entity")
            entries = [{"when": "2026-10-01T18:00:00+00:00", "name": "Kitchen Light", "message": "turned on",
                        "entity_id": "light.kitchen"},
                       {"when": "2026-10-01T20:00:00+00:00", "name": "Front Door", "message": "was unlocked",
                        "entity_id": "lock.front_door"}]
            return [e for e in entries if not entity or e["entity_id"] == entity]

        @app.get("/api/error_log")
        async def error_log():
            return PlainTextResponse("2026-10-02 10:00:00 ERROR (MainThread) [zha] Device 0x1234 did not respond\n")

        @app.post("/api/template")
        async def template(request: Request):
            text = json.loads(await request.body()).get("template", "")
            rendered = re.sub(r"\{\{\s*states\('([\w.]+)'\)\s*\}\}",
                              lambda m: fake.states.get(m.group(1), {}).get("state", "unknown"), text)
            return PlainTextResponse(rendered)

        @app.post("/api/config/core/check_config")
        async def check_config():
            if fake.check_result == "valid":
                return {"result": "valid", "errors": None, "warnings": None}
            return {"result": "invalid", "errors": "Invalid config for 'automation': broken", "warnings": None}

        @app.get("/api/config/{kind}/config/{item_id}")
        async def get_config(kind: str, item_id: str):
            item = fake.configs.get(kind, {}).get(item_id)
            if item is None:
                return JSONResponse({"message": "Resource not found"}, status_code=404)
            return item

        @app.post("/api/config/{kind}/config/{item_id}")
        async def save_config(kind: str, item_id: str, request: Request):
            data = json.loads(await request.body())
            fake.configs.setdefault(kind, {})[item_id] = data
            fake.written[f"{kind}/{item_id}"] = data
            if "BREAK_CHECK" in json.dumps(data):
                fake.check_result = "invalid"
            return {"result": "ok"}

        @app.delete("/api/config/{kind}/config/{item_id}")
        async def delete_config(kind: str, item_id: str):
            fake.configs.get(kind, {}).pop(item_id, None)
            fake.written[f"deleted:{kind}/{item_id}"] = {}
            return {"result": "ok"}

        @app.get("/api/camera_proxy/{entity_id}")
        async def camera(entity_id: str):
            from PIL import Image

            buffer = io.BytesIO()
            Image.new("RGB", (8, 6), (10, 120, 200)).save(buffer, "PNG")
            return Response(buffer.getvalue(), media_type="image/png")

        @app.websocket("/api/websocket")
        async def websocket(socket: WebSocket):
            await socket.accept()
            await socket.send_text(json.dumps({"type": "auth_required", "ha_version": "2026.10.0"}))
            auth = json.loads(await socket.receive_text())
            if auth.get("type") != "auth" or auth.get("access_token") != fake.token:
                await socket.send_text(json.dumps({"type": "auth_invalid", "message": "Invalid access token"}))
                await socket.close()
                return
            await socket.send_text(json.dumps({"type": "auth_ok", "ha_version": "2026.10.0"}))
            try:
                while True:
                    message = json.loads(await socket.receive_text())
                    ok, result = fake.ws_command(message)
                    answer = {"id": message.get("id"), "type": "result", "success": ok}
                    answer["result" if ok else "error"] = result
                    await socket.send_text(json.dumps(answer))
            except Exception:
                return

        return app


@contextmanager
def running_fake_ha():
    import uvicorn

    fake = FakeHA()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(fake.app(), host="127.0.0.1", port=port, log_level="warning",
                                           ws="websockets-sansio", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.02)
    fake.url = f"http://127.0.0.1:{port}"
    try:
        yield fake
    finally:
        server.should_exit = True
        thread.join(10)


def iso(text: str) -> str:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).isoformat()
