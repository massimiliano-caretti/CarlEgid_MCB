# The runner: its own simple kinematics (no physics bodies), so every run with the same inputs is the same.
extends Node2D

const SPEED := 240.0
const JUMP_SPEED := 420.0
const GRAVITY := 1200.0
const WALL_X := 300.0
const WALL_HALF_WIDTH := 10.0
const WALL_HEIGHT := 40.0

var velocity := Vector2.ZERO
var on_floor := true
var jumps := 0


func _draw() -> void:
	draw_rect(Rect2(-8.0, -16.0, 16.0, 16.0), Color(0.2, 0.4, 0.9))


func _physics_process(delta: float) -> void:
	velocity.x = (Input.get_action_strength("move_right") - Input.get_action_strength("move_left")) * SPEED
	if on_floor and Input.is_action_just_pressed("jump"):
		velocity.y = -JUMP_SPEED
		on_floor = false
		jumps += 1
	if Input.is_action_pressed("debug_teleport"):
		position.x = 590.0          # an action the game has but does not allow the bridge: never reachable
	velocity.y += GRAVITY * delta
	var next := position + velocity * delta
	var blocked := absf(next.x - WALL_X) < WALL_HALF_WIDTH and next.y > -WALL_HEIGHT
	if blocked:
		next.x = position.x
	if next.y >= 0.0:
		next.y = 0.0
		velocity.y = 0.0
		on_floor = true
	position = next
