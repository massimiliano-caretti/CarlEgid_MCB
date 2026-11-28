"""
The interface's view of the features (I217 M2 g): interface/js/state/features.js lists the engine's features
(engine/core/features.py), css/features.css hides each one's marked elements, GET /api/config sends what runs,
featureOn / applyFeatures read it (an engine without the list = everything on), and the static page marks the
panels and buttons of the features a reduced profile leaves out.
"""

from __future__ import annotations

import re

from engine.core.features import FEATURES
from tests.interface.test_review_interface import INTERFACE, needs_node, run_node


def test_the_interface_lists_the_engines_features_and_hides_each():
    source = (INTERFACE / "js" / "state" / "features.js").read_text(encoding="utf-8")
    listed = re.findall(r'"([a-z]+)"', source.split("export const FEATURES = [")[1].split("];")[0])
    assert listed == [name for name in FEATURES if name != "core"]
    css = (INTERFACE / "css" / "features.css").read_text(encoding="utf-8")
    hidden = re.findall(r'html\[data-features-off~="([a-z]+)"\] \[data-feature="\1"\]', css)
    assert hidden == listed
    page = (INTERFACE / "index.html").read_text(encoding="utf-8")
    assert 'href="css/features.css"' in page
    marked = dict(re.findall(r'id="([a-z-]+)" data-feature="([a-z]+)"', page))
    assert marked == {"open-documents": "knowledge", "open-memory": "memory",
                      "open-training": "finetuning", "open-api-monitor": "api", "open-data-builder": "finetuning",
                      "open-media-studio": "media", "open-media-audio": "media", "open-media-translate": "media",
                      "open-media-video": "media", "code-project": "coding", "media-panel": "media", "canvas": "coding"}


@needs_node
def test_feature_on_and_apply():
    out = run_node("""
const { featureOn, applyFeatures, FEATURES } = await import("__JS__/state/features.js");
const root = { dataset: {} };
const minimal = { features: ["core"] };
applyFeatures(minimal, root);
const offMinimal = root.dataset.featuresOff;
applyFeatures({ features: ["core", ...FEATURES] }, root);
console.log(JSON.stringify({ old: featureOn({}, "voice"), none: featureOn(null, "voice"), on: featureOn({ features: ["voice"] }, "voice"),
  off: featureOn(minimal, "voice"), offMinimal, offFull: root.dataset.featuresOff ?? null }));
""")
    assert out["old"] is True and out["none"] is True and out["on"] is True and out["off"] is False
    assert out["offMinimal"].split() == [name for name in FEATURES if name != "core"] and out["offFull"] is None


def test_the_config_sends_the_running_features(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        full = client.get("/api/config").json()["features"]
    isolated_settings.features.profile = "minimal"
    try:
        with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
            minimal = client.get("/api/config").json()["features"]
    finally:
        isolated_settings.features.profile = "full"
    assert full == sorted(FEATURES) and minimal == ["core"]
