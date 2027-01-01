---
name: 3d-scene
description: "Makes a 3D scene or 3D animated video with Blender: plans the shot, renders a short preview, looks at it, corrects it, then renders the final video. Use when the user wants a 3D scene, a 3D animation or a realistic 3D video of an object, animal, place or action."
when_to_use: "The user wants a 3D scene, a 3D animation or a realistic 3D video of an object, animal, place or action."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    make a 3D animated video of a dog running
    render a realistic 3D scene of a house
    voglio un'animazione 3D di un aereo che decolla
    scena tridimensionale di una cucina
    Fammi un'animazione 3D di quattro secondi con un trenino che gira su un binario tondo, vista dall'alto
    I want a 5 second 3D render of a glass cube on sand, the camera moving slowly closer
---

# 3D scene or video

Not for: a flat clip or a photo-like picture (generate_video, generate_image), an object to print (create_3d_model), a
playable game (skill godot-game).

1. Write the shot in one line before any call: main subject, what it does, where, light, camera, seconds. Take only
   what the user said; choose the rest simply. Ask nothing unless the subject itself is unclear.
2. Call `create_3d_scene`:
   - the main subject first in `objects`, by its plain name with colour or material ("red vintage car"), then at most
     4-6 secondary objects, each with its place next to, on or behind another one;
   - one motion for the subject and one camera `move`; two strong motions at once hide each other;
   - `shot`: "tracking" follows something that moves, "orbit" shows a still object, "wide" shows a place;
   - `seconds`: what was asked, else 6; `quality`: "preview" the first time.
3. Look at the poster and at the tool's own report: is the subject in frame, whole, the right size, the right colour? Is
   it on the ground, not inside another object? Does it move the way the request says?
4. Wrong: change the ONE field that causes it and render the preview again (at most 3 previews). An object the tool
   replaced or did not find: say it, and offer `find_3d_asset` (a search online, only if the user agrees).
5. Right: render once more with `quality` "standard" ("high" only if asked).
6. Refused arguments: read the message, use one of the values it lists, never send the same call again.

Never a real or named person. Never say a detail is there if the picture does not show it.

Done when: the final video exists, you looked at its poster, and the answer says what it shows, how long it is, and
anything that differs from the request.

A tool named here that is not in your list: `find_tools` with its name.
