---
name: godot-game
description: "Builds a real video game with the Godot engine: a small playable version first, scripts checked by Godot, the game started and played before saying it is done. Use when the user wants a video game made with Godot, or a 2D or 3D game with levels, characters, enemies or physics."
when_to_use: "The user wants a video game made with Godot, or a 2D or 3D game with levels, characters, enemies or physics."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    make a video game with Godot
    a 3D game where you drive a car
    fammi un gioco di corse in Godot
    crea un videogame con livelli e punteggio
    Con Godot crea un gioco dove una rana mangia le mosche che passano, con tempo e record
    Create a Godot game with a ball that breaks bricks, three lives and a start screen
---

# Godot game

Not for: a quick game to play in the browser (skill web-mini-app), a 3D video (skill 3d-scene).

1. Decide the smallest version that is already fun: one level, one goal, one way to lose, restart. Write it in three
   lines with `update_todos`.
2. `run_shell` "godot --version" (or godot4). Missing: say it, add the installation with `add_user_action`, offer a
   browser game. Godot 4 code only: `@export`, `@onready`, `await`, `move_and_slide()`, `signal.connect(callable)`.
3. Write three files in a new folder. `project.godot` (text values in quotes):

       config_version=5
       [application]
       config/name="My game"
       run/main_scene="res://main.tscn"

   `main.tscn`:

       [gd_scene load_steps=2 format=3]
       [ext_resource type="Script" path="res://main.gd" id="1"]
       [node name="Main" type="Node2D"]
       script = ExtResource("1")

   `main.gd` makes the rest in code: labels and bodies with `.new()` and `add_child()` in `_ready()`, movement in
   `_process(delta)`, shapes in `_draw()` with `draw_rect()`, `draw_circle()` and `queue_redraw()`. A small game is
   40-80 lines; long .tscn files written by hand are slow and break. Arrows and Enter exist already:
   `Input.get_vector("ui_left", "ui_right", "ui_up", "ui_down")`, "ui_accept". Name no file that does not exist.
4. After every change: "godot --headless --path <folder> --check-only --script res://main.gd", then "godot --headless
   --path <folder> --quit-after 120". A line with ERROR is a fault to fix, whatever the exit code. Without such an
   option godot stays open and the command never ends.
5. Play it: `game_playtest` with the goal in words, when that tool is available.
6. Read it again: the goal can be reached, losing restarts, the score changes, speeds use `delta`, the keys are on the
   screen. Then add what else the user asked, one thing at a time, repeating step 4.

Done when: the project ran without errors after the last change, and the answer gives the folder, how to start it, the
keys, and what was not tried.

A tool named here that is not in your list: `find_tools` with its name.
