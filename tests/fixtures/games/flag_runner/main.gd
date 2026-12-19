# The level: publishes its state for CarlEgid's bridge (group "carlegid_state", carlegid_state()).
extends Node2D

var wind := 0.0


func _ready() -> void:
	add_to_group("carlegid_state")
	wind = snappedf(randf(), 0.001)      # seeded by the bridge: the same seed, the same wind


func _draw() -> void:                    # what a frame shows: the ground, the wall, the flag
	draw_rect(Rect2(-200.0, 0.0, 1200.0, 40.0), Color(0.3, 0.6, 0.3))
	draw_rect(Rect2($Wall.position.x - 10.0, -40.0, 20.0, 40.0), Color(0.5, 0.4, 0.3))
	draw_rect(Rect2($Flag.position.x, -60.0, 4.0, 60.0), Color(0.9, 0.9, 0.9))
	draw_rect(Rect2($Flag.position.x + 4.0, -60.0, 20.0, 12.0), Color(0.9, 0.1, 0.1))


func carlegid_state() -> Dictionary:
	var player := $Player
	return {"reached_flag": player.position.x >= $Flag.position.x - 5.0, "jumps": player.jumps,
			"on_floor": player.on_floor, "wind": wind, "secret": "never listed, never sent"}
