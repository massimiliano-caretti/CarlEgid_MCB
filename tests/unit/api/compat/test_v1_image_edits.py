"""
POST /v1/images/edits (colibri comparison C3): OpenAI's multipart form on the edit_image tool's own path, with the
rules of /v1/images/generations. ComfyUI is a fake (no GPU, no model, nothing downloaded).
"""

from __future__ import annotations

import base64
import io
from types import SimpleNamespace

import pytest
from PIL import Image

from tests.unit.api.compat.test_v1_endpoints import openai_error
from tests.unit.llm.catalogue.test_api_compat import app_client  # noqa: F401 - fixture

RESULT_SIZE = (64, 48)


def png(size=(40, 30), mode="RGB", color=(200, 30, 30), transparent_box=None) -> bytes:
    picture = Image.new(mode, size, color if mode != "RGBA" else (*color, 255))
    if transparent_box is not None:
        picture.paste((0, 0, 0, 0), transparent_box)
    buffer = io.BytesIO()
    picture.save(buffer, format="PNG")
    return buffer.getvalue()


def picture_of(data: bytes) -> Image.Image:
    picture = Image.open(io.BytesIO(data))
    picture.load()
    return picture


@pytest.fixture()
def comfy_runs(app_client, monkeypatch, tmp_path):
    """The edit tool's ComfyUI call, faked: it records the workflow and copies of the uploads, makes a 64x48 PNG."""
    from engine.tools.media import image_edit

    runs = []

    async def run_comfy_workflow(context, workflow, start_image=None, uploads=None):
        seen = {node: picture_of(path.read_bytes()) for node, path in (uploads or {}).items()}
        runs.append(SimpleNamespace(conversation=context.conversation_id, workflow=workflow, uploads=seen,
                                    folders={node: path.parent for node, path in (uploads or {}).items()}))
        path = tmp_path / f"edit_{len(runs)}.png"
        Image.new("RGB", RESULT_SIZE, (10, 120, 200)).save(path)
        return [path]

    services = app_client.app_ref.state.services
    monkeypatch.setattr(image_edit, "run_comfy_workflow", run_comfy_workflow)
    if services.comfy is None:
        monkeypatch.setattr(services, "comfy", object())
        monkeypatch.setattr(services, "comfy_server", object())
    if not services.settings.comfyui.image_model:
        monkeypatch.setattr(services.settings.comfyui, "image_model",
                            {"unet": "u.safetensors", "clip": "c.safetensors", "vae": "v.safetensors"})
    return runs


def edit(client, image=None, mask=None, headers=None, image_key="image", files=None, **fields):
    sent = files if files is not None else [(image_key, ("photo.png", png() if image is None else image, "image/png"))]
    if mask is not None:
        sent.append(("mask", ("mask.png", mask, "image/png")))
    data = {"prompt": "the same street, a red sky", **{key: str(value) for key, value in fields.items()}}
    return client.post("/v1/images/edits", files=sent, data=data, headers=headers or {})


def test_an_edit_answers_b64_json_by_default_through_the_edit_tool(app_client, comfy_runs):
    answer = edit(app_client, n=2, model="gpt-image-1", user="someone")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert isinstance(body["created"], int) and body["output_format"] == "png" and body["size"] == "64x48"
    assert [picture_of(base64.b64decode(item["b64_json"])).size for item in body["data"]] == [RESULT_SIZE] * 2
    assert len(comfy_runs) == 2 and {run.conversation for run in comfy_runs} == {"v1-images"}
    run = comfy_runs[0]
    assert set(run.uploads) == {"11"} and run.uploads["11"].size == (40, 30)      # the source, no mask
    assert run.workflow["11"]["class_type"] == "LoadImage" and "14" not in run.workflow
    assert not run.folders["11"].exists()                                          # the upload's copy is gone


def test_openais_mask_becomes_the_tools_painted_mask(app_client, comfy_runs):
    mask = png(mode="RGBA", transparent_box=(20, 0, 40, 30))                       # the right half is to edit
    answer = edit(app_client, mask=mask)
    assert answer.status_code == 200, answer.text
    run = comfy_runs[0]
    painted = run.uploads["14"].convert("L")
    assert painted.getpixel((35, 15)) > 200 and painted.getpixel((3, 15)) < 50
    assert run.workflow["14"]["class_type"] == "LoadImageMask"


def test_size_url_and_output_format(app_client, comfy_runs):
    body = edit(app_client, size="256x320", response_format="url", output_format="jpeg").json()
    url = body["data"][0]["url"]
    assert url.startswith("data:image/jpeg;base64,") and body["size"] == "256x320"
    picture = picture_of(base64.b64decode(url.split(",", 1)[1]))
    assert picture.format == "JPEG" and picture.size == (256, 320)


def test_image_brackets_with_one_file_and_other_input_formats(app_client, comfy_runs):
    assert edit(app_client, image_key="image[]").status_code == 200
    webp = io.BytesIO()
    Image.new("RGB", (32, 32), (0, 255, 0)).save(webp, format="WEBP")
    assert edit(app_client, files=[("image", ("a.webp", webp.getvalue(), "image/webp"))]).status_code == 200
    assert len(comfy_runs) == 2


def test_refusals_in_openais_error_shape(app_client, comfy_runs):
    two = [("image[]", ("a.png", png(), "image/png")), ("image[]", ("b.png", png(), "image/png"))]
    assert "one image" in openai_error(edit(app_client, files=two), "image")["message"]
    assert openai_error(edit(app_client, files=[("other", ("a.png", png(), "image/png"))]), "image")
    assert openai_error(app_client.post("/v1/images/edits", data={"prompt": "x", "image": "file-abc"},
                                        files=[("other", ("a", b"x"))]), "image")
    assert openai_error(app_client.post("/v1/images/edits", files=[("image", ("a.png", png(), "image/png"))]),
                        "prompt")
    gif = io.BytesIO()
    Image.new("RGB", (8, 8)).save(gif, format="GIF")
    assert openai_error(edit(app_client, image=gif.getvalue()), "image")
    assert openai_error(edit(app_client, image=b"not a picture at all"), "image")
    assert openai_error(edit(app_client, image=png()[:60]), "image")                # truncated
    assert openai_error(edit(app_client, image=b""), "image")
    assert openai_error(edit(app_client, n=9), "n")
    assert openai_error(edit(app_client, n="two"), "n")
    assert openai_error(edit(app_client, size="huge"), "size")
    assert openai_error(edit(app_client, response_format="file"), "response_format")
    assert openai_error(edit(app_client, output_format="gif"), "output_format")
    assert openai_error(edit(app_client, background="transparent"), "background")
    assert openai_error(edit(app_client, stream="true"), "stream")
    assert openai_error(edit(app_client, prompt="x" * 32_001), "prompt")
    assert comfy_runs == []


def test_mask_refusals(app_client, comfy_runs):
    assert "width and height" in openai_error(edit(app_client, mask=png(size=(10, 10), mode="RGBA")), "mask")["message"]
    assert "alpha" in openai_error(edit(app_client, mask=png()), "mask")["message"]
    assert "nothing to edit" in openai_error(edit(app_client, mask=png(mode="RGBA")), "mask")["message"]
    jpeg = io.BytesIO()
    Image.new("RGB", (40, 30)).save(jpeg, format="JPEG")
    assert openai_error(edit(app_client, mask=jpeg.getvalue()), "mask")
    assert comfy_runs == []


def test_json_and_large_files_are_refused(app_client, comfy_runs, monkeypatch):
    from engine.api.compat import image_edits

    as_json = app_client.post("/v1/images/edits", json={"prompt": "x", "image": "data:image/png;base64,AAAA"})
    assert as_json.status_code == 415 and as_json.json()["error"]["code"] == "unsupported_media_type"
    monkeypatch.setattr(image_edits, "MAX_FILE_BYTES", 100)
    big = edit(app_client)
    assert big.status_code == 413 and big.json()["error"]["code"] == "file_too_large"
    assert comfy_runs == []


def test_no_backend_able_to_edit_is_a_503(app_client, comfy_runs, monkeypatch):
    services = app_client.app_ref.state.services
    monkeypatch.setattr(services.settings.comfyui, "image_model", {})
    answer = edit(app_client)
    assert answer.status_code == 503 and "image model" in answer.json()["error"]["message"]
    monkeypatch.setattr(services, "comfy", None)
    answer = edit(app_client)
    assert answer.status_code == 503 and answer.json()["error"]["type"] == "server_error"
    assert comfy_runs == []


def test_comfyui_down_or_failing(app_client, comfy_runs, monkeypatch):
    from engine.tools.media import image_edit

    async def down(context, workflow, start_image=None, uploads=None):
        raise RuntimeError("ComfyUI is not running and could not be started")

    monkeypatch.setattr(image_edit, "run_comfy_workflow", down)
    answer = edit(app_client)
    assert answer.status_code == 503 and "ComfyUI is not running" in answer.json()["error"]["message"]

    async def nothing(context, workflow, start_image=None, uploads=None):
        return []

    monkeypatch.setattr(image_edit, "run_comfy_workflow", nothing)
    answer = edit(app_client)
    assert answer.status_code == 502 and "no images" in answer.json()["error"]["message"]


def test_a_live_chat_is_never_evicted(app_client, comfy_runs, monkeypatch):
    services = app_client.app_ref.state.services
    monkeypatch.setattr(services, "residency", SimpleNamespace(turn_active=True), raising=False)
    monkeypatch.setitem(services.settings.integrations.setdefault("openai_api", {}), "gpu_wait_s", 0)
    answer = edit(app_client)
    assert answer.status_code == 503 and answer.headers["Retry-After"] == "30"
    assert answer.json()["error"]["type"] == "server_error" and comfy_runs == []


def test_each_picture_waits_for_the_chat_turns(app_client, comfy_runs, monkeypatch):
    from engine.api.compat import image_edits

    order = []

    async def before_generation(services):
        order.append(("wait", len(comfy_runs)))

    monkeypatch.setattr(image_edits, "before_generation", before_generation)
    assert edit(app_client, n=3).status_code == 200
    assert order == [("wait", 0), ("wait", 1), ("wait", 2)]


def test_the_key_the_browser_rule_and_the_agent_only_keys(app_client, comfy_runs, monkeypatch):
    from tests.unit.llm.catalogue.test_api_compat import set_api_key
    from tests.unit.security.auth.test_keys_api_keys import bearer, new_key

    set_api_key(app_client.app_ref, "s3cret")
    try:
        refused = edit(app_client)
        assert refused.status_code == 401 and refused.json()["error"]["type"] == "authentication_error"
        assert edit(app_client, headers={"Authorization": "Bearer s3cret"}).status_code == 200
    finally:
        set_api_key(app_client.app_ref, "")
    assert edit(app_client, headers={"Origin": "https://example.org"}).status_code == 403
    project = app_client.post("/api/projects", json={"name": "Thesis"}).json()
    key = bearer(new_key(app_client, scope="project", target=project["id"])["key"])
    assert edit(app_client, headers=key).status_code == 403
    assert len(comfy_runs) == 1
