# CarlEgid bridge: the editor side. Enabling the plugin adds the bridge as an autoload, disabling it removes it.
# The bridge itself (bridge.gd) stays inert unless CarlEgid's runner starts the game with its per-run token.
# MIT licence, see LICENSE in this folder.
@tool
extends EditorPlugin

const AUTOLOAD := "CarlEgidBridge"


func _enable_plugin() -> void:
	add_autoload_singleton(AUTOLOAD, "res://addons/carlegid_bridge/bridge.gd")


func _disable_plugin() -> void:
	remove_autoload_singleton(AUTOLOAD)
