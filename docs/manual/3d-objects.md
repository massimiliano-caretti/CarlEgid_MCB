# 3D objects: three routes, and what a 3D model is not

**The idea.** CarlEgid makes 3D models in three different ways, and it always says which one made a file. They are
never mixed up, because what you can trust in the result is different for each:

| Route | How the geometry is made | What it is |
|---|---|---|
| **Procedural builder** (`library`) | CarlEgid's own code builds the object from named parts and sizes: `create_3d_model` (boxes, cylinders, walls, roofs...) and the object builders of the 3D scenes | a generated approximation of what the request described |
| **Generated code** (`code`) | the AI model writes the Blender code of an object the library does not know (3D scenes, `scene3d.object_code`, off by default) | the model's guess at a shape |
| **Photographic reconstruction** (`photo`) | an AI model infers a mesh from one photograph (the route is prepared; its first reconstruction model is not installed yet) | invented geometry |

**Read this before you use a 3D model.** No 3D model CarlEgid makes is a measurement, a scan or evidence of what a
real object looks like.

- A **photographic reconstruction is invented geometry, not a measurement.** One photograph shows one side: the sides
  it does not show are guesses, the real size is unknown (nothing in a single photo gives the scale), and details may
  be wrong, merged or missing. Never use it to measure, to prove what an object is like, or to show a real person.
- A **procedural builder** model has the sizes you asked for, not the sizes of a real thing: check every size before
  printing or making anything from it.
- **Generated code** shapes are the AI model's guess, checked only by a picture of the result.
- Every file carries the **AI-generated mark** in its own metadata (GLB, glTF, .blend, the PNG preview), with the
  route that made it (`library`, `code` or `photo`). A reconstruction from a photograph is always marked, also when
  the owner has switched the mark off for his own media (`media.ai_mark`).

CarlEgid says this at the moment of use: the tool result names the route and carries the notice (the strongest one for
a photograph, which the assistant is told to repeat in full), and the 3D card and the 3D viewer show the route's
notice in your language.

## Minimal example

Ask in the chat:

> Make a 3D model of a small table, 60 x 40 cm, 45 cm high, with four legs. I want the STL and the GLB.

The answer lists the files and ends with the procedural builder's notice; the card under it reads "Procedural builder:
generated from named parts and sizes, not a measurement of a real object. AI-generated." and opens the viewer, which
shows the same line above the model.

## A photograph with a person: the likeness guard

A photograph of a recognisable person is **not** turned into a 3D model by default (the owner's rule, 2026-12-18).
Before any photographic reconstruction runs, CarlEgid looks for faces in the photo, in its own code and on this
computer: no AI model call, nothing sent anywhere.

| What the check finds | What happens |
|---|---|
| no face | the reconstruction goes on; the result says the check ran |
| one or more faces (drawn, painted or printed faces count too) | refused by default, and CarlEgid says why |
| the photo could not be checked (the face detector missing or altered, an image it cannot read) | treated as a photo with a face: refused by default, with the reason |

When it refuses, you may confirm **that one request** in the permission dialog. Confirm only if you have the right to
use the likeness: your own, or with the consent of the person shown.

- The dialog has **Deny** and **Allow once**, nothing else: there is no "always allow", and full access, chat grants,
  hooks and rules do not answer it.
- **Nothing is remembered.** The next photograph, even the same one, asks again.
- Only your own click counts: in an automation, a scheduled task, a remote channel or a sub-agent nobody can confirm,
  so the request is refused without a dialog.
- What is built after your confirmation is still a reconstruction: it carries the AI-generated mark with the route
  `photo` and the full notice.

The check leans toward refusal: it looks at the photo turned four ways and, when the photo is large, in overlapping
tiles, so it sometimes asks about a photo with no person in it (a face-like pattern). It can also miss a face (seen
from behind, hidden, very small): you stay responsible for what you ask to reconstruct.

### The face detector

The check uses YuNet (OpenCV Zoo, MIT licence, 232 KB) with onnxruntime, which the engine already has. YuNet ships
inside CarlEgid: `engine/security/guards/vendor/face_detection_yunet_2023mar.onnx`, with its licence `LICENSE-yunet`
beside it ([third-party notices](../THIRD_PARTY_NOTICES.md)); nothing has to be downloaded. CarlEgid uses that copy
only when its SHA-256 is the expected one (`8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`);
otherwise it looks, as before, for `face_detection_yunet_2023mar.onnx` in the models folder (`paths.models_dir`),
either in a folder `face_detection_yunet_2023mar/` or directly there, with the same check. A file with another hash is
never used. Without a valid copy every photograph is treated as one showing a person: refused by default, and you can
still confirm each request.

## Reference

| What | Where |
|---|---|
| the three notices (tool results) | `engine/formats/mesh3d/route_notice.py` |
| the notices on the card and in the viewer | `interface/js/components/model3d_viewer.js` (`ROUTE_NOTICES`) |
| the AI-generated mark and its route | `engine/storage/ai_mark_3d.py`, `engine/storage/ai_mark.py` |
| the face check | `engine/security/guards/face_detection.py` |
| the likeness guard (the per-request confirmation) | `engine/security/guards/likeness_guard.py` |
| the one entry point of every photograph route | `engine/tools/media/photo3d.py` (`reconstruct_from_photo`) |
| 3D scenes, objects the library does not know | [SCENE3D](../SCENE3D.md) |
| switches that are off | [OFF_FEATURES](../OFF_FEATURES.md) |

There is no switch for the likeness guard: it is a protection and is always on.
