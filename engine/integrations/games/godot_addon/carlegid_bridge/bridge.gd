# CarlEgid bridge (protocol 1): the game side of CarlEgid's play-tests (engine/integrations/games/, docs/GAME_BRIDGE.md).
# MIT licence, see LICENSE in this folder.
#
# An autoload that stays INERT (frees itself) unless the environment carries CARLEGID_BRIDGE_TOKEN, which only
# CarlEgid's runner sets, on a scratch copy of the project. Active, it speaks JSON lines with ONE client:
#   stdio  (default, inside the sandbox: no network at all) requests on stdin, answers on stdout prefixed by PREFIX;
#   tcp    a listener on 127.0.0.1 only, port chosen by the system and printed once, one client accepted, then closed.
# The first request must be {"cmd": "hello", "token": <the run's token>}: anything else is refused, three wrong tokens
# end the game. What a client may do is ONLY:
#   press / release / hold        the game's own InputMap actions listed in res://carlegid_bridge.json (no OS input)
#   step / pause / time_scale / reset / observe / info / quit
# What it may read is ONLY what the same file declares: the scene tree summary, chosen node properties, the keys of the
# state the game publishes (nodes in the group "carlegid_state" with a carlegid_state() -> Dictionary method), a
# downscaled frame. No file or network access, no expression or script evaluation: an unknown command is refused.
# Caps: commands per second, frames per step, frames per episode, bytes per line.
extends Node

const PROTOCOL := 1
const PREFIX := "@@CARLEGID_BRIDGE "
const WHITELIST := "res://carlegid_bridge.json"
const STATE_GROUP := "carlegid_state"
const NAME_PATTERN := "^[A-Za-z_][A-Za-z0-9_]{0,63}$"
const DENIED_PROPERTIES := ["script", "owner", "multiplayer", "scene_file_path"]
const MAX_TREE_NODES := 64
const MAX_TREE_DEPTH := 4
const MAX_LIST := 32
const DEFAULT_LIMITS := {"max_step_frames": 600, "max_episode_frames": 36000, "max_commands_per_second": 500,
		"max_line_bytes": 8192, "frame_width": 160}

var _token := ""
var _transport := "stdio"
var _seed := 0
var _limits := DEFAULT_LIMITS.duplicate()
var _frames_available := false
var _whitelist := {}
var _whitelist_error := ""
var _greeted := false
var _bad_tokens := 0

var _reader: Thread
var _mutex := Mutex.new()
var _inbox: Array[String] = []
var _closed := false
var _server: TCPServer
var _peer: StreamPeerTCP
var _peer_buffer := PackedByteArray()

var _held := {}                      # action -> strength, pressed through the bridge
var _step_left := 0                  # physics frames still to run for the step in progress
var _step_request := {}              # the request a running step answers when it ends
var _step_release: Array = []        # actions a "hold" releases at the end of its step
var _step_was_paused := true
var _step_began_usec := 0
var _scene_frame := 0                # frames run through the bridge since the last reset
var _episode_frame := 0              # frames run through the bridge in the whole episode
var _rate_second := 0
var _rate_count := 0
var _pending_reset := {}


# ---------------------------------------------------------------------------------------------------------------- #
# Start: inert without the token; else the whitelist, the seed, the paused tree and the transport
# ---------------------------------------------------------------------------------------------------------------- #

func _ready() -> void:
	_token = OS.get_environment("CARLEGID_BRIDGE_TOKEN")
	if _token.length() < 16:
		queue_free()                 # a normal run of the game: the bridge does nothing at all
		return
	process_mode = Node.PROCESS_MODE_ALWAYS
	_transport = OS.get_environment("CARLEGID_BRIDGE_TRANSPORT")
	if _transport != "tcp":
		_transport = "stdio"
	_seed = int(OS.get_environment("CARLEGID_BRIDGE_SEED"))
	_frames_available = OS.get_environment("CARLEGID_BRIDGE_FRAMES") == "1"
	var limits = JSON.parse_string(OS.get_environment("CARLEGID_BRIDGE_LIMITS"))
	if limits is Dictionary:
		for key in DEFAULT_LIMITS:
			if limits.has(key):
				_limits[key] = clampi(int(limits[key]), 1, int(DEFAULT_LIMITS[key]) * 10)
	_load_whitelist()
	seed(_seed)
	get_tree().paused = true         # lockstep: the game moves only when the client steps it
	if _transport == "tcp":
		_server = TCPServer.new()
		if _server.listen(0, "127.0.0.1") != OK:
			_emit({"ready": false, "error": "cannot listen on 127.0.0.1"})
			get_tree().quit(4)
			return
		_emit({"listening": _server.get_local_port()})
	else:
		_reader = Thread.new()
		_reader.start(_read_stdin)


func _load_whitelist() -> void:
	if not FileAccess.file_exists(WHITELIST):
		_whitelist_error = "the game declares no res://carlegid_bridge.json"
		return
	var parsed = JSON.parse_string(FileAccess.get_file_as_string(WHITELIST))
	if not parsed is Dictionary:
		_whitelist_error = "res://carlegid_bridge.json is not a JSON object"
		return
	var names := RegEx.create_from_string(NAME_PATTERN)
	var actions: Array[String] = []
	for action in _list(parsed.get("actions")):
		if action is String and InputMap.has_action(action) and not action in actions:
			actions.append(action)
	var observations = parsed.get("observations", {})
	if not observations is Dictionary:
		observations = {}
	var nodes := {}
	var declared = observations.get("nodes", {})
	if declared is Dictionary:
		for path in declared:
			if not path is String or path.begins_with("/") or ".." in path or path.length() > 128:
				continue
			var properties: Array[String] = []
			for property in _list(declared[path]):
				if property is String and names.search(property) and not property in DENIED_PROPERTIES:
					properties.append(property)
			nodes[path] = properties
	var state: Array[String] = []
	for key in _list(observations.get("state")):
		if key is String and names.search(key):
			state.append(key)
	_whitelist = {"actions": actions, "scene_tree": observations.get("scene_tree", false) == true,
			"nodes": nodes, "state": state, "frame": observations.get("frame", false) == true}
	var limits = parsed.get("limits", {})
	if limits is Dictionary:       # the game may only tighten the runner's caps
		for key in ["max_step_frames", "max_episode_frames"]:
			if limits.has(key):
				_limits[key] = clampi(int(limits[key]), 1, int(_limits[key]))


func _list(value) -> Array:
	return value if value is Array else []


# ---------------------------------------------------------------------------------------------------------------- #
# Transports: stdin lines read by a thread, or the one loopback TCP client polled every frame
# ---------------------------------------------------------------------------------------------------------------- #

func _read_stdin() -> void:
	var line := PackedByteArray()
	var too_long := false
	while true:
		var byte := OS.read_buffer_from_stdin(1)
		if byte.is_empty():
			break
		if byte[0] == 10:
			if not too_long:
				_queue(line.get_string_from_utf8())
			line = PackedByteArray()
			too_long = false
		elif line.size() >= int(_limits["max_line_bytes"]):
			too_long = true
		else:
			line.append(byte[0])
	_mutex.lock()
	_closed = true
	_mutex.unlock()


func _queue(text: String) -> void:
	_mutex.lock()
	_inbox.append(text)
	_mutex.unlock()


func _poll_tcp() -> void:
	if _peer == null:
		if _server != null and _server.is_connection_available():
			_peer = _server.take_connection()
			_server.stop()           # one client per run, never another
		return
	_peer.poll()
	if _peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		_mutex.lock()
		_closed = true
		_mutex.unlock()
		return
	var available := _peer.get_available_bytes()
	if available > 0:
		var got := _peer.get_partial_data(available)
		if got[0] == OK:
			_peer_buffer.append_array(got[1])
	var newline := _peer_buffer.find(10)
	while newline >= 0:
		_queue(_peer_buffer.slice(0, newline).get_string_from_utf8())
		_peer_buffer = _peer_buffer.slice(newline + 1)
		newline = _peer_buffer.find(10)
	if _peer_buffer.size() > int(_limits["max_line_bytes"]):
		_peer_buffer = PackedByteArray()


func _emit(message: Dictionary) -> void:
	var text := JSON.stringify(message)
	if _peer != null:
		_peer.put_data((text + "\n").to_utf8_buffer())
	else:
		print(PREFIX + text)


# ---------------------------------------------------------------------------------------------------------------- #
# The loop: steps counted on physics frames, requests handled on idle frames, idle CPU kept low
# ---------------------------------------------------------------------------------------------------------------- #

func _physics_process(_delta: float) -> void:
	if _step_request.is_empty():
		return
	if _step_left > 0:              # this frame runs for the game; the next one ends the step before the game moves
		_step_left -= 1
		_scene_frame += 1
		_episode_frame += 1
		return
	_finish_step()


func _process(_delta: float) -> void:
	if _transport == "tcp":
		_poll_tcp()
	if not _pending_reset.is_empty() and get_tree().current_scene != null:
		var request := _pending_reset
		_pending_reset = {}
		_answer(request, {"ok": true, "observation": _observe(request)})
	_mutex.lock()
	var lines := _inbox.duplicate()
	_inbox.clear()
	var closed := _closed
	_mutex.unlock()
	for line in lines:
		_handle(line)
	if closed and _step_request.is_empty():
		_quit(0)
	elif lines.is_empty() and _step_request.is_empty() and get_tree().paused:
		OS.delay_msec(1)            # waiting for the client: no busy loop (the frame rate is not tied to real time)


func _exit_tree() -> void:
	_mutex.lock()
	var closed := _closed
	_mutex.unlock()
	if _reader != null and _reader.is_started() and closed:
		_reader.wait_to_finish()     # stdin is closed: the reader has returned or is returning


# ---------------------------------------------------------------------------------------------------------------- #
# Requests: hello first, rate cap, then only the commands of the protocol
# ---------------------------------------------------------------------------------------------------------------- #

func _handle(line: String) -> void:
	if line.strip_edges().is_empty():
		return
	var request = JSON.parse_string(line)
	if not request is Dictionary:
		_emit({"ok": false, "error": "not a JSON object"})
		return
	var second := int(Time.get_ticks_msec() / 1000.0)
	if second != _rate_second:
		_rate_second = second
		_rate_count = 0
	_rate_count += 1
	if _rate_count > int(_limits["max_commands_per_second"]):
		_answer(request, {"ok": false, "error": "too many commands per second"})
		return
	var command := str(request.get("cmd", ""))
	if not _greeted:
		_hello(request, command)
		return
	if not _step_request.is_empty() or not _pending_reset.is_empty():
		_answer(request, {"ok": false, "error": "busy: one command at a time"})
		return
	match command:
		"info":
			_answer(request, {"ok": true, "info": _info()})
		"observe":
			_answer(request, {"ok": true, "observation": _observe(request)})
		"press":
			_press(request)
		"release":
			_release(request)
		"hold":
			_hold(request)
		"step":
			_step(request, int(request.get("frames", 1)), [])
		"pause":
			get_tree().paused = request.get("paused", true) == true
			_answer(request, {"ok": true, "paused": get_tree().paused})
		"time_scale":
			Engine.time_scale = clampf(float(request.get("value", 1.0)), 0.1, 4.0)
			_answer(request, {"ok": true, "time_scale": Engine.time_scale})
		"reset":
			_reset(request)
		"quit":                      # stdio: the game ends when the client closes stdin (the reader is done then)
			_answer(request, {"ok": true})
			if _transport == "tcp":
				_quit(0)
		_:
			_answer(request, {"ok": false, "error": "unknown command"})


func _hello(request: Dictionary, command: String) -> void:
	if command == "hello" and str(request.get("token", "")) == _token:
		_greeted = true
		_answer(request, {"ok": true, "info": _info()})
		return
	_bad_tokens += 1
	_answer(request, {"ok": false, "error": "hello with the run's token first"})
	if _bad_tokens >= 3:
		_quit(3)


func _answer(request: Dictionary, reply: Dictionary) -> void:
	if request.get("id") is float or request.get("id") is int:
		reply["id"] = int(request["id"])         # JSON numbers arrive as floats
	_emit(reply)


func _info() -> Dictionary:
	var version := Engine.get_version_info()
	return {"bridge": "carlegid", "protocol": PROTOCOL, "godot": str(version.get("string", "")),
			"whitelist": _whitelist, "whitelist_error": _whitelist_error, "limits": _limits,
			"physics_fps": Engine.physics_ticks_per_second, "frames": _frames_available, "seed": _seed}


# ---------------------------------------------------------------------------------------------------------------- #
# Actions: only the declared InputMap actions, pressed through Input (never the operating system)
# ---------------------------------------------------------------------------------------------------------------- #

func _allowed(request: Dictionary) -> String:
	var action := str(request.get("action", ""))
	if _whitelist.is_empty() or not action in _whitelist["actions"]:
		_answer(request, {"ok": false, "error": "action not allowed: " + action.left(64)})
		return ""
	return action


func _press(request: Dictionary) -> void:
	var action := _allowed(request)
	if action.is_empty():
		return
	var strength := clampf(float(request.get("strength", 1.0)), 0.0, 1.0)
	Input.action_press(action, strength)
	_held[action] = strength
	_answer(request, {"ok": true, "held": _held})


func _release(request: Dictionary) -> void:
	if request.get("all", false) == true:
		_release_all()
		_answer(request, {"ok": true, "held": _held})
		return
	var action := _allowed(request)
	if action.is_empty():
		return
	Input.action_release(action)
	_held.erase(action)
	_answer(request, {"ok": true, "held": _held})


func _release_all() -> void:
	for action in _held:
		Input.action_release(action)
	_held.clear()


func _hold(request: Dictionary) -> void:
	var action := _allowed(request)
	if action.is_empty():
		return
	Input.action_press(action, clampf(float(request.get("strength", 1.0)), 0.0, 1.0))
	_step(request, int(request.get("frames", 1)), [] if _held.has(action) else [action])


# ---------------------------------------------------------------------------------------------------------------- #
# Time: steps of whole physics frames under the caps, reset of the current scene
# ---------------------------------------------------------------------------------------------------------------- #

func _step(request: Dictionary, frames: int, release: Array) -> void:
	if frames < 1 or frames > int(_limits["max_step_frames"]):
		for action in release:
			Input.action_release(action)
		_answer(request, {"ok": false, "error": "frames must be 1..%d" % int(_limits["max_step_frames"])})
		return
	if _episode_frame + frames > int(_limits["max_episode_frames"]):
		for action in release:
			Input.action_release(action)
		_answer(request, {"ok": false, "error": "episode frame limit reached", "episode_frame": _episode_frame})
		return
	_step_left = frames
	_step_request = request
	_step_release = release
	_step_was_paused = get_tree().paused
	_step_began_usec = Time.get_ticks_usec()
	get_tree().paused = false


func _finish_step() -> void:
	get_tree().paused = _step_was_paused
	for action in _step_release:
		Input.action_release(action)
	var request := _step_request
	var usec := Time.get_ticks_usec() - _step_began_usec
	_step_request = {}
	_step_release = []
	var reply := {"ok": true, "step_usec": usec}
	if request.get("observe", true) == true:
		reply["observation"] = _observe(request)
	_answer(request, reply)


func _reset(request: Dictionary) -> void:
	_release_all()
	seed(_seed)
	_scene_frame = 0
	if get_tree().reload_current_scene() != OK:
		_answer(request, {"ok": false, "error": "the scene cannot be reloaded"})
		return
	_pending_reset = request        # answered once the new scene is in the tree


func _quit(code: int) -> void:
	_release_all()
	if _peer != null:
		_peer.disconnect_from_host()
	get_tree().quit(code)


# ---------------------------------------------------------------------------------------------------------------- #
# Observations: only what the whitelist declares, values made plain JSON
# ---------------------------------------------------------------------------------------------------------------- #

func _observe(request: Dictionary) -> Dictionary:
	var scene := get_tree().current_scene
	var seen := {"frame": _scene_frame, "episode_frame": _episode_frame, "paused": get_tree().paused,
			"time_scale": Engine.time_scale, "held": _held.duplicate()}
	if _whitelist.is_empty() or scene == null:
		return seen
	seen["scene"] = scene.scene_file_path
	if _whitelist["scene_tree"] and request.get("tree", false) == true:
		var rows: Array = []
		_tree_rows(scene, scene, 0, rows)
		seen["tree"] = rows
	var nodes := {}
	for path in _whitelist["nodes"]:
		var node := scene.get_node_or_null(NodePath(path))
		if node == null:
			nodes[path] = null
			continue
		var values := {}
		for property in _whitelist["nodes"][path]:
			values[property] = _plain(node.get(property))
		nodes[path] = values
	seen["nodes"] = nodes
	if not _whitelist["state"].is_empty():
		var published := {}
		for publisher in get_tree().get_nodes_in_group(STATE_GROUP):
			if publisher.has_method("carlegid_state"):
				var state = publisher.call("carlegid_state")
				if state is Dictionary:
					published.merge(state, true)
		var state := {}
		for key in _whitelist["state"]:
			if published.has(key):
				state[key] = _plain(published[key])
		seen["state"] = state
	if _whitelist["frame"] and request.get("frame", false) == true:
		seen["frame_png"] = _frame_png()
	return seen


func _tree_rows(root: Node, node: Node, depth: int, rows: Array) -> void:
	if rows.size() >= MAX_TREE_NODES or depth > MAX_TREE_DEPTH:
		return
	rows.append({"path": str(root.get_path_to(node)), "type": node.get_class(), "children": node.get_child_count()})
	for child in node.get_children():
		_tree_rows(root, child, depth + 1, rows)


func _frame_png() -> String:
	if not _frames_available:
		return ""                    # headless: no renderer, no frame
	var texture := get_viewport().get_texture()
	var image := texture.get_image() if texture != null else null
	if image == null or image.is_empty():
		return ""
	var width := int(_limits["frame_width"])
	if image.get_width() > width:
		image.resize(width, maxi(1, int(image.get_height() * width / image.get_width())))
	return Marshalls.raw_to_base64(image.save_png_to_buffer())


func _plain(value, depth := 0):
	match typeof(value):
		TYPE_NIL, TYPE_BOOL, TYPE_INT, TYPE_STRING:
			return value if typeof(value) != TYPE_STRING else value.left(256)
		TYPE_FLOAT:
			return snappedf(value, 0.001)
		TYPE_STRING_NAME, TYPE_NODE_PATH:
			return str(value).left(256)
		TYPE_VECTOR2, TYPE_VECTOR2I:
			return [snappedf(value.x, 0.001), snappedf(value.y, 0.001)]
		TYPE_VECTOR3, TYPE_VECTOR3I:
			return [snappedf(value.x, 0.001), snappedf(value.y, 0.001), snappedf(value.z, 0.001)]
		TYPE_COLOR:
			return [snappedf(value.r, 0.001), snappedf(value.g, 0.001), snappedf(value.b, 0.001), snappedf(value.a, 0.001)]
		TYPE_ARRAY:
			if depth > 1:
				return "Array"
			var items: Array = []
			for item in value.slice(0, MAX_LIST):
				items.append(_plain(item, depth + 1))
			return items
		TYPE_DICTIONARY:
			if depth > 1:
				return "Dictionary"
			var plain := {}
			for key in value.keys().slice(0, MAX_LIST):
				plain[str(key)] = _plain(value[key], depth + 1)
			return plain
	return type_string(typeof(value))
