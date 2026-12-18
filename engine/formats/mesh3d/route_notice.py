"""
What the user is told about how a generated 3D mesh was made (TODO_LIST OBJ-5): the strongest form of the notice, at
the moment of use. The three routes are named apart, everywhere the same (ai_mark_3d.ROUTES records which one made a
file; docs/manual/3d-objects.md explains them):

  library   the procedural builder: CarlEgid's own code builds the object from named parts and sizes (create_3d_model,
            the 87 builders of the 3D scenes);
  code      generated code: the model wrote the Blender code of an object the library does not know (OBJ-1);
  photo     photographic reconstruction: the geometry is inferred from one photograph (OBJ-3's route, behind the
            likeness guard, engine/security/guards/likeness_guard.py).

notice(route) is the line a tool result carries (English, for the model to relay in the user's language); the web
interface shows the same three notices on the 3D card and in the viewer (interface/js/components/model3d_viewer.js
ROUTE_NOTICES). None of them is a measurement of a real object, and every file carries the AI-generated mark.
"""

from __future__ import annotations

ROUTE_NAMES = {"library": "procedural builder", "code": "generated code", "photo": "photographic reconstruction"}

NOTICES = {
    "library": ("Notice for the user (route: procedural builder): this 3D geometry was built by CarlEgid's own code "
                "from simple named parts and sizes. It is a generated approximation, not a measurement or a scan of "
                "any real object; check every size before making anything from it. The files carry the AI-generated "
                "mark."),
    "code": ("Notice for the user (route: generated code): the objects the library did not know were built from "
             "Blender code the AI model wrote. Their shape and size are the model's guess, not a measurement or a scan "
             "of any real object. The files carry the AI-generated mark."),
    "photo": ("Notice for the user (route: photographic reconstruction), say it in full: this 3D model was "
              "reconstructed from ONE photograph by an AI model. Its geometry is INVENTED, NOT MEASURED: the sides the "
              "photograph does not show are guesses, the real size is unknown, and details may be wrong or missing. "
              "Never use it as a measurement, as evidence of what the real object is like, or to show a real person. "
              "The files carry the AI-generated mark with the route \"photo\"."),
}


def notice(route: str) -> str:
    """The notice of a route (library | code | photo); the library's for an unknown route."""
    return NOTICES.get(route, NOTICES["library"])
