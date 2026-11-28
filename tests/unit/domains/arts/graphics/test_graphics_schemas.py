"""
The graphics tools' declared contract (engine/domains/arts/graphics/tools): the calls real models make pass the strict
argument check, what run() cannot do is refused with the expected shape, the flat action catalogues name only
declared arguments, every tool declares its annotations (offline; only graphics_colour / sizes / check read-only).
"""

from __future__ import annotations

import pytest

from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def _tools():
    from engine.domains.arts.graphics.tools import (GraphicsAnimateTool, GraphicsBackgroundTool, GraphicsBatchTool,
                                                     GraphicsBrandKitTool, GraphicsCheckTool, GraphicsColourTool,
                                                     GraphicsCutfileTool, GraphicsExportTool, GraphicsIconsTool,
                                                     GraphicsMockupTool, GraphicsPrintTool, GraphicsQrTool,
                                                     GraphicsResizeTool, GraphicsSimulateTool, GraphicsSizesTool,
                                                     GraphicsVectorTool)

    return {cls.name: cls() for cls in (
        GraphicsAnimateTool, GraphicsBackgroundTool, GraphicsBatchTool, GraphicsBrandKitTool, GraphicsCheckTool,
        GraphicsColourTool, GraphicsCutfileTool, GraphicsExportTool, GraphicsIconsTool, GraphicsMockupTool,
        GraphicsPrintTool, GraphicsQrTool, GraphicsResizeTool, GraphicsSimulateTool, GraphicsSizesTool,
        GraphicsVectorTool)}


def _check(name: str, arguments: dict):
    return tool_argument_check(_tools()[name], arguments, True)


@pytest.mark.parametrize("name, arguments", [
    ("graphics_colour", {"action": "contrast", "colours": ["#767676", "#FFFFFF"]}),
    ("graphics_colour", {"colours": ["#fff", [200, 16, 46], "rebeccapurple"]}),          # describe by default
    ("graphics_colour", {"action": "nearest", "colours": ["#C8102F"], "brand": ["#C8102E", "#000"]}),
    ("graphics_colour", {"action": "tints", "colours": ["#C8102E"], "steps": "5"}),
    ("graphics_sizes", {"action": "format", "name": "instagram story"}),
    ("graphics_sizes", {}),                                                               # every format
    ("graphics_sizes", {"action": "print_pixels", "width_mm": 85, "height_mm": "55", "ppi": 150}),
    ("graphics_sizes", {"action": "sign", "distance_m": 30}),
    ("graphics_check", {"path": "flyer.pdf", "brand_colours": ["#C8102E"], "brand_fonts": ["Inter"]}),
    ("graphics_resize", {"paths": ["logo.png"], "sizes": ["instagram_story", "300x250"], "format": "png"}),
    ("graphics_resize", {"paths": "logo.png", "sizes": ["1200x628"], "focus": [0.5, 0.2]}),
    ("graphics_print", {"action": "print_ready", "path": "logo.png", "width_mm": 85, "height_mm": 55, "ppi": 150}),
    ("graphics_print", {"action": "separations", "path": "tee.png", "inks": ["#000000", "#C8102E"],
                        "substrate": "#FFFFFF"}),
    ("graphics_cutfile", {"path": "logo.png", "width_mm": 100, "offset_mm": 2, "formats": ["svg", "plt"]}),
    ("graphics_qr", {"content": "https://example.org", "dark": "#1A237E", "print_width_mm": 30}),
    ("graphics_qr", {"content": "https://example.org", "logo": "logo.png", "error": "h"}),
    ("graphics_animate", {"path": "logo.svg", "preset": "pop", "formats": ["gif", "lottie", "css"], "width": 200,
                          "height": 200, "duration_s": 1, "fps": 10}),
    ("graphics_animate", {"text": "Saldi di primavera", "preset": "words", "formats": ["gif"]}),
    ("graphics_brand_kit", {"name": "Forno Rossi", "logo": "logo.svg", "colours": [
        {"name": "Rosso", "colour": "#C8102E"}, {"name": "Crema", "colour": "#F5E6C8"}],
        "fonts": [{"name": "Inter", "role": "body"}], "rules": ["Clear space: the height of the R"]}),
    ("graphics_icons", {"path": "logo.svg"}),                                              # favicon by default
    ("graphics_mockup", {"path": "logo.png", "photo": "shirt.jpg", "corners": [[10, 10], [90, 12], [88, 80],
                                                                              [12, 78]], "blend": "multiply"}),
    ("graphics_background", {"action": "ecommerce", "paths": ["shoe.jpg"], "size": 1600}),
    ("graphics_background", {"action": "remove", "paths": ["shoe.jpg"]}),
    ("graphics_vector", {"action": "trace", "path": "scan.png", "mode": "mono"}),
    ("graphics_vector", {"action": "recolour", "path": "logo.svg", "mode": "map", "mapping": {"#C8102E": "#000"}}),
    ("graphics_export", {"program": "inkscape", "path": "logo.svg"}),
    ("graphics_export", {"program": "subset", "path": "Inter.ttf", "text": "Ciao", "format": "woff2"}),
    ("graphics_export", {"program": "blender", "path": "scene.blend", "frame": 0}),
    ("graphics_batch", {"template": "badge.svg", "csv": "people.csv", "name_field": "name", "png": True}),
    ("graphics_simulate", {"path": "poster.png"}),
])
def test_calls_real_models_make_pass_the_strict_check(name, arguments):
    check = _check(name, arguments)
    assert check.violations == [], check.violations


@pytest.mark.parametrize("name, arguments, expected", [
    ("graphics_colour", {"action": "contrast", "colours": ["#000"]}, "colours"),          # needs two colours
    ("graphics_colour", {"action": "nearest", "colours": ["#000"]}, "brand"),
    ("graphics_sizes", {"action": "effective_ppi", "width_px": 1000}, "height_px"),
    ("graphics_print", {"action": "print_ready", "path": "logo.png"}, "width_mm"),
    ("graphics_print", {"action": "print_ready", "path": "a.png", "width_mm": 85, "height_mm": 55, "ppi": 5000},
     "ppi"),                                                                    # compose(): ppi 50-2400
    ("graphics_print", {"action": "print_ready", "path": "a.png", "width_mm": 85, "height_mm": 55, "bleed_mm": -1},
     "bleed_mm"),
    ("graphics_export", {"program": "inkscape", "path": "logo.svg", "format": "woff2"}, "format"),
    ("graphics_export", {"program": "blender", "path": "scene.blend", "frame": -2}, "frame"),
    ("graphics_vector", {"action": "recolour", "path": "logo.svg", "mode": "invert"}, "mode"),
    ("graphics_vector", {"action": "trace", "path": "scan.png", "threshold": 300}, "threshold"),   # all ink
    ("graphics_animate", {"preset": "explode"}, "preset"),
    ("graphics_animate", {"preset": "pop", "width": 5000}, "width"),            # 16-3840 or DesignError
    ("graphics_background", {"action": "ecommerce", "paths": ["a.jpg"], "size": 20000}, "size"),
    ("graphics_sizes", {"action": "print_pixels", "width_mm": 0, "height_mm": 55}, "width_mm"),
    ("graphics_qr", {"content": "x", "logo": "l.png", "logo_percent": 150}, "logo_percent"),
    ("graphics_mockup", {"path": "a.png", "photo": "b.jpg", "corners": [[0, 0], [1, 0], [1, 1]]}, "corners"),
    ("graphics_brand_kit", {"name": "X", "colours": [{"name": "no colour"}]}, "colour"),
    ("graphics_brand_kit", {"name": "X", "colours": []}, "colours"),
    ("graphics_colour", {"colours": []}, "colours"),
    ("graphics_resize", {"paths": ["a.png"], "sizes": []}, "sizes"),
])
def test_what_run_cannot_do_is_refused_with_the_field_named(name, arguments, expected):
    check = _check(name, arguments)
    assert check.violations and expected in " ".join(check.violations), check.violations


@pytest.mark.parametrize("name, arguments", [
    # values run() clamps, replaces by its default (0 / empty = omitted) or ignores: never refused
    ("graphics_colour", {"action": "tints", "colours": ["#C8102E"], "steps": 0}),
    ("graphics_colour", {"action": "tints", "colours": ["#C8102E"], "steps": 40}),
    ("graphics_animate", {"path": "logo.png", "preset": "pop", "width": 0, "height": 0, "duration_s": 0, "fps": 0,
                          "scale_percent": 300}),
    ("graphics_background", {"action": "ecommerce", "paths": [], "size": 0, "fill_percent": 150}),
    ("graphics_check", {"path": "a.png", "width_mm": 0, "height_mm": 0, "ppi_wanted": 0, "viewing_distance_m": 0,
                        "tolerance": 0}),
    ("graphics_cutfile", {"path": "logo.svg", "width_mm": 0, "tolerance_mm": 0}),
    ("graphics_export", {"program": "synfig", "path": "a.sif", "width": 0, "height": 0, "fps": 0}),
    ("graphics_export", {"program": "inkscape", "path": "a.svg", "dpi": 0}),
    ("graphics_mockup", {"path": "a.png", "photo": "b.jpg", "corners": [[0, 0], [1, 0], [1, 1], [0, 1]],
                         "opacity": 1.5}),
    ("graphics_print", {"action": "print_ready", "path": "a.png", "width_mm": 85, "height_mm": 55, "ppi": 0}),
    ("graphics_print", {"action": "separations", "path": "a.png", "count": 30}),
    ("graphics_qr", {"content": "x", "logo": "l.png", "logo_percent": 0, "print_width_mm": 0, "scale": 0}),
    ("graphics_resize", {"paths": [], "sizes": ["300x250"], "focus": [], "margin_percent": 80}),
    ("graphics_resize", {"paths": ["a.png"], "sizes": ["300x250"], "focus": [1.5, -0.2]}),
    ("graphics_sizes", {"action": "print_pixels", "width_mm": 85, "height_mm": 55, "ppi": 0}),
    ("graphics_sizes", {"action": "sign", "distance_m": 30, "legibility_index": 0}),
    ("graphics_vector", {"action": "optimise", "path": "a.svg", "precision": 0}),
    ("graphics_vector", {"action": "optimise", "path": "a.svg", "precision": 12}),
    ("graphics_vector", {"action": "trace", "path": "a.png", "detail": 20, "threshold": 0}),
    ("graphics_vector", {"action": "recolour", "path": "a.svg", "mode": "map", "mapping": {"#000": "#fff"},
                         "tolerance": 0}),
])
def test_clamped_and_defaulted_values_pass_the_strict_check(name, arguments):
    check = _check(name, arguments)
    assert check.violations == [], check.violations


def test_flat_catalogues_name_only_declared_arguments():
    for tool in _tools().values():
        specs = operation_specs(tool)
        if not specs:
            continue
        key = getattr(tool, "operation_key", "operation")
        properties = tool.input_schema["properties"]
        assert "args" not in properties and set(specs) == set(properties[key]["enum"]), tool.name
        for operation, spec in specs.items():
            assert spec.summary and set(spec.args["properties"]) <= set(properties), (tool.name, operation)
            assert set(spec.args.get("required", [])) <= set(spec.args["properties"]), (tool.name, operation)


def test_annotations_are_declared_offline_and_read_only_only_where_true():
    for name, tool in _tools().items():
        hints = tool.definition().annotations.to_mcp()
        assert hints["openWorldHint"] is False and hints["destructiveHint"] is False, name
        read_only = name in {"graphics_colour", "graphics_sizes", "graphics_check"}
        assert hints["readOnlyHint"] is read_only and hints["idempotentHint"] is read_only, name
