"""
3D scenes and videos made with Blender and MakeHuman (MPFB2) from a short description in a chat (create_3d_scene).

The model does not write the scene's Blender code: it fills a small validated SPEC (what is in the scene, how long,
which shot) and this package turns it into a PLAN of pre-built, tested KITS that run inside Blender. The one
exception, off by default (scene3d.object_code): an object the library does not know may be built by bpy code the
model writes, checked and fitted in its own sandboxed run (object_code.py, object_build.py, blender_side/object_job.py). Research behind the choice:
docs/documenti_di_piano/STUDIO_3D_ANIMAZIONE_GIOCHI.md (open 7-9B models fail most free-form Blender tasks; models
that only choose and tune pre-built pieces do well).

Two halves, two processes:

  engine side (this package, plain Python, imported by the engine)
      spec.py          the spec the tool accepts: dataclasses, limits, validation, defaults
      plan.py          spec -> plan (JSON) for Blender: the kits to run and their parameters, seeded
      runner.py        one Blender job in the task sandbox: network off, only the job folder writable, time and
                       memory limits, progress read from Blender's output, cancellation kills the process
      render.py        frames -> MP4 (ffmpeg), the "AI-generated" mark, GLB / .blend outputs, resume of a stopped job

  Blender side (blender_side/, runs INSIDE Blender, never imported by the engine at run time)
      main.py          entry point: blender --background --factory-startup --python main.py -- plan.json
      kit_api.py       the contract every kit follows (SceneContext, the kit registry)
      kits/*.py        one kit per file; a kit is found by the registry, never listed by hand

Rules for blender_side/ (so it stays importable and testable outside Blender):
  - bpy, mathutils and MPFB are imported INSIDE functions, never at module level;
  - only the standard library, bpy/mathutils/MPFB and sibling modules (relative imports): never engine.*;
  - every kit is deterministic for a given seed, and says what it made (object names, timing) in its result.
"""
