"""
Fabrication defects found in the review of 2026-10-29: a Y-up mesh measured in the file's frame instead of the
printer's, calibration-tower bands started by a Z-hop.
"""

from __future__ import annotations

import numpy as np
import pytest

from engine.domains.engineering.fabrication import gcode, printability
from engine.formats.mesh3d.mesh import Model, as_part
from engine.formats.mesh3d.primitives import box


def test_y_up_mesh_is_measured_z_up():
    vertices, faces = box(20, 10, 300)                       # 300 mm deep in the file = 300 mm wide on the bed
    model = Model(parts=[as_part("box", vertices, faces)], units="mm", up_axis="Y")
    result = printability.check(model, (220, 320, 250))
    assert result["size_mm"] == pytest.approx([20, 300, 10])
    assert result["fits"]
    frame = printability.print_frame(Model(parts=[], units="cm", up_axis="Y"))
    assert frame[:3, :3] @ np.array([0, 1.0, 0]) == pytest.approx([0, 0, 10.0])     # Y up -> Z up, cm -> mm
    assert printability.print_frame(Model(parts=[], units="mm")) == pytest.approx(np.eye(4))


def test_bands_ignore_z_hops():
    lines = ["G90\n", "M82\n", "G1 Z0.2 F600\n", "G1 X10 Y0 E1\n", "G1 Z0.6 F600 ; z-hop\n", "G0 X20 Y5\n",
             "G1 Z0.2\n", "G1 X30 Y0 E2\n", "G1 Z0.4\n", "G1 X10 Y10 E3\n", "G1 Z0.6\n", "G1 X10 Y20 E4\n"]
    out, placed = gcode.insert_bands(lines, 0.4, 0.2, [200, 205], "M104 S{value}")
    assert [(p["band"], p["from_z_mm"], p["line"]) for p in placed] == [(1, 0.4, 10), (2, 0.6, 12)]
    assert out.index("M104 S200 ; CarlEgid band 1\n") == out.index("G1 X10 Y10 E3\n") - 1
    relative = ["M83\n", "G1 Z0.2\n", "G1 X1 Y1 E0.5\n", "G1 Z0.4\n", "G1 X2 Y2 E-0.8 ; retract\n",
                "G1 X3 Y3 E0.5\n"]
    _, placed = gcode.insert_bands(relative, 0.4, 0.2, [1.0], "M900 K{value}")
    assert placed == [{"band": 1, "value": 1.0, "from_z_mm": 0.4, "line": 6}]


def test_camera_on_another_host_never_gets_the_printer_key():
    import asyncio

    import httpx

    from engine.domains.engineering.fabrication.machines import Client, Connection

    seen = []

    def handler(request):
        seen.append((request.url.host, request.url.port, request.headers.get("x-api-key")))
        return httpx.Response(200, content=b"\xff\xd8jpeg", headers={"content-type": "image/jpeg"})

    async def snap(camera):
        connection = Connection("P", "octoprint", "http://192.168.1.50", key="secret", camera_url=camera)
        async with Client(connection, transport=httpx.MockTransport(handler)) as client:
            return await client.snapshot()

    assert asyncio.run(snap("http://192.168.1.60/snapshot.jpg")) == b"\xff\xd8jpeg"
    assert asyncio.run(snap("http://192.168.1.50:8080/snapshot.jpg"))
    assert asyncio.run(snap("http://192.168.1.50/webcam/?action=snapshot"))
    assert asyncio.run(snap("/webcam/?action=snapshot"))
    assert seen == [("192.168.1.60", None, None), ("192.168.1.50", 8080, None), ("192.168.1.50", None, "secret"),
                    ("192.168.1.50", None, "secret")]
