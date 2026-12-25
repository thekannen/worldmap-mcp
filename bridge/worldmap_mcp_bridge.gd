extends Node

const BRIDGE_VERSION = "0.5.1"
const PROTOCOL_VERSION = 2
const HOST = "127.0.0.1"
const DEFAULT_PORT = 8797
const PORT_ENV = "WORLDMAP_MCP_PORT"
const STATE_DIRECTORY = "worldmap-mcp"
const WINDOWS_STATE_DIRECTORY = ".worldmap-mcp"
const STATE_DIR_ENV = "WORLDMAP_MCP_STATE_DIR"
const TOKEN_FILE = "bridge_token"
const LOG_FILE = "bridge_log.txt"

const MAX_LINE_BYTES = 16384
const MAX_CONNECTIONS = 8
const CONNECTION_TIMEOUT_MSEC = 5000
const MASK32 = 0xFFFFFFFF
const HMAC_BLOCK_BYTES = 64

const SHA256_K = [
	0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
	0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
	0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
	0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
	0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
	0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
	0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
	0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]
const SHA256_H0 = [
	0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
]

var _server = null
var _token = ""
var _connections = []
var _nonce_counter = 0
var _dev_probes = false
# How the bridge was started: "cartouche" when the mod loader called
# _cartouche_init, else "autoload" (the stock-Godot fixture).
var _loaded_by = "autoload"
var _cartouche_info = {}

var _native_arg_info = true
var _log_error = -1

var _input_queue = []
var _input_wait = 0
var _input_after = {}
# The last queue's outcome, for input_status: {ok, done, reason}.
var _input_last = {}
# The user's export settings, put back once an export finishes.
var _export_restore = {}

func _cartouche_init(info):
	_loaded_by = "cartouche"
	if typeof(info) == TYPE_DICTIONARY:
		_cartouche_info = {
			"mod_version": _dget(info, "version", null),
			"wonderdraft_version": _dget(info, "wonderdraft_version", null),
		}
		var loader = _dget(info, "cartouche", null)
		if typeof(loader) == TYPE_OBJECT:
			_cartouche = loader
	return true

func _ready():
	randomize()
	var info = Engine.get_version_info()
	_log("bridge %s loaded; Godot %s; %s" % [BRIDGE_VERSION, str(_dget(info, "string", "?")), OS.get_name()])
	_dev_probes = _read_dev_flag()
	_load_settings()
	_build_panel()
	_native_arg_info = _has_native_arg_info()
	if not _native_arg_info:
		_log("engine reports no native argument lists; call skips their arity check")
	if _dev_probes:
		_log("dev flag is on")
	_token = _read_token()
	if _token == "":
		return
	var port = _port()
	if port < 0:
		return
	_listen_port = port
	_server = TCP_Server.new()
	var err = _server.listen(port, HOST)
	if err != OK:
		_log("could not listen on %s:%d (error %d); bridge is off" % [HOST, port, err])
		_server = null
		return
	_log("ping bridge %s listening on %s:%d" % [BRIDGE_VERSION, HOST, port])

func _exit_tree():
	for c in _connections:
		c["peer"].disconnect_from_host()
	_connections = []
	if _server != null:
		_server.stop()
		_server = null

const DRAWING_STALE_MS = 1500
var _frames_seen = -1
var _last_draw_ms = 0

func _note_drawing():
	var frames = Engine.get_frames_drawn()
	if frames != _frames_seen:
		_frames_seen = frames

		if not _exporting_now():
			_last_draw_ms = OS.get_ticks_msec()

func _exporting_now():
	if not _export_restore.empty() or _uvtt_busy():
		return true
	var g = get_node(GLOBAL_PATH) if has_node(GLOBAL_PATH) else null
	return g != null and _oget(g, "is_exporting") == true

func _drawing():
	return OS.get_ticks_msec() - _last_draw_ms < DRAWING_STALE_MS

func _needs_drawing(cmd, req):
	if cmd == "fill_land":
		return "the land lasso"
	if cmd == "lasso_land" and not ["state", "done", "cancel"].has(_dget(req, "action", "state")):
		return "the land lasso"
	if cmd == "carve_river":
		return "the river tool"
	if cmd == "detail_map":
		return "Create Detail Map"
	if cmd == "export_player_map":
		return "a player map's cover"
	var run = _dget(req, "run", false)
	if cmd == "rest_of_the_owl" and typeof(run) == TYPE_BOOL and run:
		return "Rest of the Owl"
	return ""

const SCENE_SETTLE_FRAMES = 30
const SCENE_SETTLE_MS = 750
var _frame = 0
var _scene_id = 0
var _scene_frame = 0
var _scene_ms = 0

# Called every frame, so a reload is seen on the frame it lands.
func _note_scene():
	var scene = get_tree().current_scene
	var id = scene.get_instance_id() if scene != null else 0
	if id != _scene_id:
		_scene_id = id
		_scene_frame = _frame
		_scene_ms = OS.get_ticks_msec()

func _scene_loading():
	_note_scene()
	if _scene_id == 0:
		return true
	return _frame - _scene_frame < SCENE_SETTLE_FRAMES or OS.get_ticks_msec() - _scene_ms < SCENE_SETTLE_MS

func _process(_delta):
	_frame += 1
	_note_scene()
	_note_drawing()
	_track_ai_steps()
	_panel_tick += 1
	if _panel_tick % 30 == 0:
		_refresh_panel()
	_pump_input()
	_restore_export_settings()
	_step_player_export()
	_restore_player_pending()
	_watch_save()
	if _owl_settle > 0:
		_owl_settle -= 1
	_restore_wizard()
	if _server == null:
		return
	while _server.is_connection_available():
		var peer = _server.take_connection()
		if _connections.size() >= MAX_CONNECTIONS:
			peer.disconnect_from_host()
			continue
		_connections.append({
			"peer": peer, "buf": PoolByteArray(), "cnonce": "", "snonce": "",
			"done": false, "opened": OS.get_ticks_msec(),
		})
	var keep = []
	for c in _connections:
		_poll(c)
		var expired = OS.get_ticks_msec() - c["opened"] > CONNECTION_TIMEOUT_MSEC
		if c["done"] or expired or c["peer"].get_status() != StreamPeerTCP.STATUS_CONNECTED:
			c["peer"].disconnect_from_host()
		else:
			keep.append(c)
	_connections = keep

# --- configuration ---------------------------------------------------------

# Keep in step with server/worldmap_mcp/state_paths.py. Windows uses the
# profile folder, not %LOCALAPPDATA%, because MSIX redirects the latter for
# the Claude desktop app's children.
func _state_directory():
	var override = OS.get_environment(STATE_DIR_ENV).replace("\\", "/")
	if override.is_abs_path():
		return override
	var os_name = OS.get_name()
	var base = ""
	if os_name == "Windows":
		return OS.get_environment("USERPROFILE").replace("\\", "/") + "/" + WINDOWS_STATE_DIRECTORY
	elif os_name == "OSX":
		base = OS.get_environment("HOME") + "/Library/Application Support"
	else:
		base = OS.get_environment("XDG_STATE_HOME")
		if base == "" or not base.begins_with("/"):
			base = OS.get_environment("HOME") + "/.local/state"
	return base.replace("\\", "/") + "/" + STATE_DIRECTORY

# A release build may show no console, so startup results also go to a file
# the PoC can read: <state directory>/bridge_log.txt.
func _log(message):
	var line = "[worldmap-mcp] %d %s" % [OS.get_unix_time(), message]
	print(line)
	var dir = _state_directory()
	Directory.new().make_dir_recursive(dir)
	var path = dir + "/" + LOG_FILE
	var f = File.new()
	var err = f.open(path, File.READ_WRITE) if f.file_exists(path) else f.open(path, File.WRITE)
	_log_error = err
	if err != OK:
		return
	f.seek_end()
	f.store_line(line)
	f.close()

func _read_token():
	var path = _state_directory() + "/" + TOKEN_FILE
	var f = File.new()
	if not f.file_exists(path):
		_log("no token at %s; run `worldmap-mcp token`. Bridge is off." % path)
		return ""
	if f.open(path, File.READ) != OK:
		_log("cannot read %s; bridge is off" % path)
		return ""
	var token = f.get_as_text().strip_edges()
	f.close()
	if token.length() != 64 or not _is_lower_hex(token):
		_log("token at %s is not 64 hex characters; bridge is off" % path)
		return ""
	return token

func _port():
	var configured = OS.get_environment(PORT_ENV)
	if configured == "":
		return DEFAULT_PORT
	if not configured.is_valid_integer() or int(configured) < 1024 or int(configured) > 65535:
		_log("%s must be an integer 1024-65535; bridge is off" % PORT_ENV)
		return -1
	return int(configured)

# --- connection handling ---------------------------------------------------

func _poll(c):
	var peer = c["peer"]
	if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		return
	var available = peer.get_available_bytes()
	if available <= 0:
		return
	var got = peer.get_partial_data(available)
	if got[0] != OK:
		c["done"] = true
		return
	var buf = c["buf"]
	buf.append_array(got[1])
	while not c["done"]:
		var newline = -1
		for i in range(buf.size()):
			if buf[i] == 10:
				newline = i
				break
		if newline > MAX_LINE_BYTES or (newline < 0 and buf.size() > MAX_LINE_BYTES):
			_send(c, _err("request line too long (limit %d bytes)" % MAX_LINE_BYTES))
			c["done"] = true
			break
		if newline < 0:
			break
		var line = buf.subarray(0, newline - 1).get_string_from_utf8() if newline > 0 else ""
		if newline + 1 < buf.size():
			buf = buf.subarray(newline + 1, buf.size() - 1)
		else:
			buf = PoolByteArray()
		_handle_line(c, line)
	c["buf"] = buf

func _handle_line(c, line):
	var parsed = JSON.parse(line)
	if parsed.error != OK or typeof(parsed.result) != TYPE_DICTIONARY:
		_send(c, _err("invalid JSON request"))
		c["done"] = true
		return
	var envelope = parsed.result
	var cmd = str(_dget(envelope, "cmd", ""))
	if cmd == "hello":
		var nonce = _dget(envelope, "nonce", "")
		if c["snonce"] != "" or int(_dget(envelope, "protocol", 0)) != PROTOCOL_VERSION or not _valid_nonce(nonce):
			_send(c, _err("hello requires protocol %d and a fresh 32-character hex nonce" % PROTOCOL_VERSION))
			c["done"] = true
			return
		c["cnonce"] = nonce
		c["snonce"] = _server_nonce()
		_send(c, _ok({"protocol": PROTOCOL_VERSION, "nonce": c["snonce"],
			"proof": _proof("server", c["cnonce"], c["snonce"])}))
		return
	# Unauthenticated diagnostic, before hello only. Clients never trust it.
	if cmd == "ping" and c["snonce"] == "":
		_send(c, _ok({"pong": true, "protocol": PROTOCOL_VERSION, "authenticated": false,
			"diag": _diagnostics()}))
		c["done"] = true
		return
	var body = _dget(envelope, "payload", null)
	if c["snonce"] == "" or typeof(body) != TYPE_STRING or int(_dget(envelope, "seq", 0)) != 1:
		_send(c, _err("expected an authenticated protocol %d request" % PROTOCOL_VERSION))
		c["done"] = true
		return
	# One command per connection, consumed before dispatch.
	c["done"] = true
	if not _equal(str(_dget(envelope, "auth", "")), _message_proof("request", c, body)):
		_send(c, _err("bad or missing token"))
		return
	var inner = JSON.parse(body)
	var resp
	if inner.error != OK or typeof(inner.result) != TYPE_DICTIONARY:
		resp = _err("invalid authenticated JSON request")
	else:
		var started = OS.get_ticks_msec()
		resp = _dispatch(inner.result)
		if _verbose:
			var asked = str(_dget(inner.result, "cmd", ""))
			var outcome = "ok" if _dget(resp, "ok", false) == true else "refused"
			_log("request %s %s in %d ms" % [asked, outcome, OS.get_ticks_msec() - started])
	var response_body = JSON.print(resp)
	_send(c, {"seq": 1, "payload": response_body, "auth": _message_proof("response", c, response_body)})

func _dispatch(req):
	var cmd = str(_dget(req, "cmd", ""))
	var paused = _note_request(cmd, req)
	if paused != "":
		return _err(paused)
	if cmd == "set_verbose":
		var on = _dget(req, "on", null)
		if typeof(on) != TYPE_BOOL:
			return _err("on must be true or false")
		_set_verbose(on, "the assistant")
		return _ok({"verbose": _verbose})
	if cmd == "ping":
		return _ok({
			"pong": true,
			"protocol": PROTOCOL_VERSION,
			"bridge_version": BRIDGE_VERSION,
			"bridge_sha256": _own_sha256(),
			"settings": _settings_view(),
			"engine": Engine.get_version_info(),
			"os": OS.get_name(),
			"dev_probes": _dev_probes,
			"native_arg_info": _native_arg_info,
			"loaded_by": _loaded_by,
			"cartouche": _cartouche_info if _loaded_by == "cartouche" else null,
		})
	if cmd == "load_errors":
		return _cmd_load_errors()
	if EDITOR_CMDS.has(cmd):
		return _editor_cmd(cmd, req)
	return _err("unknown cmd: %s" % cmd)

const EDITOR_CMDS = ["status", "list_symbol_assets", "place_symbol", "list_symbols", "undo", "redo", "save_map", "open_map", "capture", "view", "add_label", "list_labels", "history", "fill_land", "draw_path", "list_paths", "list_path_styles", "place_symbols", "generate_land", "carve_river", "brush_stroke", "input_status", "export_map", "tool_input", "list_styles", "add_territory", "list_territories", "set_grid", "set_frame", "delete_items", "set_water", "add_windrose", "add_box", "list_panels", "tool_options", "set_tool_option", "edit_symbols", "get_overlays", "apply_theme", "new_map", "resize_map", "set_layers", "select_tool", "edit_labels", "set_scale_bar", "set_trace_image", "edit_paths", "set_map_style", "rest_of_the_owl", "edit_regions", "lasso_land", "symbol_layers", "detail_map", "invert_land", "randomize_water", "fill_color", "symbol_group", "app_lists", "land_grid", "move_windrose", "map_layers", "import_land", "tint_water", "set_sea_level", "coast_polygons", "resample_symbols", "generate_names", "label_presets", "undo_limit", "map_json", "place_image", "export_uvtt", "layer_presets", "edit_layer_presets", "palettes", "set_palettes", "symbol_rules", "set_symbol_rules", "hex_crawl", "set_hex_crawl", "mark_cells", "export_player_map"]
const GLOBAL_PATH = "/root/global"
const COMMON_PATH = "/root/common"
const CANVAS_PATH = "/root/Editor/VBoxContainer/HBoxContainer/Map_Container/Viewport/Canvas"
const SPLASH_PATH = "/root/Editor/SplashContainer"
const GROUP_TYPES = {"symbols": "symbol", "mountains": "mountain", "trees": "tree"}
const MAX_LAYER = 5

const SCALE_LIMITS_DEFAULT = [0.1, 1.0]

func _editor_cmd(cmd, req):
	var g = get_node(GLOBAL_PATH) if has_node(GLOBAL_PATH) else null
	var canvas = get_node(CANVAS_PATH) if has_node(CANVAS_PATH) else null
	if g == null or canvas == null:
		return _err("Wonderdraft changed: the editor is not at %s and %s" % [GLOBAL_PATH, CANVAS_PATH])
	# A snapshot of the user's tool and panels belongs to one command and its
	# queued input (or a merge or lasso session it started); a later command
	# never restores from an old one.
	if _input_after.empty() and _input_queue.size() == 0 and not _merge_pending and _lasso_previous == null:
		_forget_panels()
	if cmd == "status":
		return _cmd_status(g, canvas)
	if cmd == "list_symbol_assets":
		return _cmd_list_symbol_assets(g, canvas, req)
	if cmd == "list_path_styles":
		return _ok({"styles": _path_styles(g)})
	if cmd == "list_styles":
		return _cmd_list_styles(g, req)
	if cmd == "list_panels":
		return _cmd_list_panels()
	if cmd == "tool_options":
		return _cmd_tool_options(req)
	if cmd == "capture" or cmd == "view":

		if not _export_restore.empty() or (_has_property(g, "is_exporting") and _oget(g, "is_exporting") == true):
			return _err("Wonderdraft is exporting; try again when it finishes")
	if cmd == "capture":
		return _cmd_capture(canvas, req)
	if cmd == "input_status":
		var out = {"busy": _input_queue.size() > 0}
		for key in _input_last.keys():
			out[key] = _input_last[key]
		return _ok(out)
	if cmd == "view":

		if _input_queue.size() > 0:
			return _err("Wonderdraft is carving; try again when it finishes")
		return _cmd_view(canvas, req)
	if cmd == "new_map":
		var busy_new = _busy(g)
		if busy_new != "":
			return _err("Wonderdraft is %s; try again when it finishes" % busy_new)
		return _cmd_new_map(g, canvas, req)
	if cmd == "open_map":
		var busy_now = _busy(g)
		if busy_now != "":
			return _err("Wonderdraft is %s; try again when it finishes" % busy_now)
		return _cmd_open_map(g, req)
	if not _map_open():
		return _err("no map is open; open or create a map in Wonderdraft first")
	if cmd == "symbol_group" and ["state", "done"].has(_dget(req, "action", "")):
		return _cmd_symbol_group(g, canvas, req)
	if cmd == "lasso_land" and _dget(req, "action", "state") == "state":
		return _cmd_lasso_land(g, canvas, req)
	if cmd == "coast_polygons" and _dget(req, "fetch", false) == true:
		return _cmd_coast_polygons(g, canvas, req)
	var busy = _busy(g)
	if busy != "":
		return _err("Wonderdraft is %s; try again when it finishes" % busy)
	var blind = _needs_drawing(cmd, req)
	if blind != "" and not _drawing():
		return _err("Wonderdraft's window is not drawing (minimised, the screen locked or asleep, or a remote desktop not on screen), and %s works through what it draws. Show the window and try again; placing symbols, labels, paths and the generator work meanwhile." % blind)
	if cmd == "place_symbol":
		return _cmd_place_symbol(g, canvas, req)
	if cmd == "place_symbols":
		return _cmd_place_symbols(g, canvas, req)
	if cmd == "generate_land":
		return _cmd_generate_land(g, req)
	if cmd == "carve_river":
		return _cmd_carve_river(g, canvas, req)
	if cmd == "brush_stroke":
		return _cmd_brush_stroke(g, canvas, req)
	if cmd == "export_map":
		return _cmd_export_map(g, req)
	if cmd == "land_grid":
		return _cmd_land_grid(g, canvas, req)
	if cmd == "map_layers":
		return _cmd_map_layers(g, canvas, req)
	if cmd == "import_land":
		return _cmd_import_land(g, canvas, req)
	if cmd == "tint_water":
		return _cmd_tint_water(g, canvas, req)
	if cmd == "set_sea_level":
		return _cmd_set_sea_level(g, canvas, req)
	if cmd == "coast_polygons":
		return _cmd_coast_polygons(g, canvas, req)
	if cmd == "resample_symbols":
		return _cmd_resample_symbols(g, canvas, req)
	if cmd == "generate_names":
		return _cmd_generate_names(req)
	if cmd == "label_presets":
		return _cmd_label_presets(g, req)
	if cmd == "undo_limit":
		return _cmd_undo_limit(g, canvas, req)
	if cmd == "map_json":
		return _cmd_map_json(g, req)
	if cmd == "place_image":
		return _cmd_place_image(g, canvas, req)
	if cmd == "tool_input":
		return _cmd_tool_input(g, canvas, req)
	if cmd == "add_territory":
		return _cmd_add_territory(g, canvas, req)
	if cmd == "list_territories":
		return _cmd_list_territories(canvas, req)
	if cmd == "set_grid":
		return _cmd_set_grid(g, canvas, req)
	if cmd == "set_frame":
		return _cmd_set_frame(g, canvas, req)
	if cmd == "delete_items":
		return _cmd_delete_items(g, canvas, req)
	if cmd == "set_water":
		return _cmd_set_water(g, canvas, req)
	if cmd == "add_windrose":
		return _cmd_add_windrose(g, canvas, req)
	if cmd == "add_box":
		return _cmd_add_box(g, canvas, req)
	if cmd == "move_windrose":
		return _cmd_move_windrose(g, canvas, req)
	if cmd == "set_tool_option":
		return _cmd_set_tool_option(req)
	if cmd == "symbol_group":
		return _cmd_symbol_group(g, canvas, req)
	if cmd == "edit_symbols":
		return _cmd_edit_symbols(g, canvas, req)
	if cmd == "get_overlays":
		return _cmd_get_overlays(canvas)
	if cmd == "app_lists":
		return _cmd_app_lists(g)
	if cmd == "apply_theme":
		return _cmd_apply_theme(g, req)
	if cmd == "resize_map":
		return _cmd_resize_map(g, canvas, req)
	if cmd == "set_layers":
		return _cmd_set_layers(req)
	if cmd == "select_tool":
		return _cmd_select_tool(canvas, req)
	if cmd == "edit_labels":
		return _cmd_edit_labels(g, canvas, req)
	if cmd == "set_scale_bar":
		return _cmd_set_scale_bar(g, canvas, req)
	if cmd == "set_trace_image":
		return _cmd_set_trace_image(g, canvas, req)
	if cmd == "edit_paths":
		return _cmd_edit_paths(g, canvas, req)
	if cmd == "set_map_style":
		return _cmd_set_map_style(g, req)
	if cmd == "rest_of_the_owl":
		return _cmd_rest_of_the_owl(g, canvas, req)
	if cmd == "edit_regions":
		return _cmd_edit_regions(g, canvas, req)
	if cmd == "lasso_land":
		return _cmd_lasso_land(g, canvas, req)
	if cmd == "symbol_layers":
		return _cmd_symbol_layers(g, req)
	if cmd == "detail_map":
		return _cmd_detail_map(g, canvas, req)
	if cmd == "invert_land":
		return _cmd_invert_land(g, canvas)
	if cmd == "randomize_water":
		return _cmd_randomize_water(g, req)
	if cmd == "fill_color":
		return _cmd_fill_color(g, canvas, req)
	if cmd == "list_symbols":
		return _cmd_list_symbols(canvas, req)
	if cmd == "add_label":
		return _cmd_add_label(g, canvas, req)
	if cmd == "list_labels":
		return _cmd_list_labels(canvas, req)
	if cmd == "undo" or cmd == "redo":
		return _cmd_history(canvas, cmd)
	if cmd == "history":
		return _cmd_history_view(canvas)
	if cmd == "fill_land":
		return _cmd_fill_land(g, canvas, req)
	if cmd == "draw_path":
		return _cmd_draw_path(g, canvas, req)
	if cmd == "list_paths":
		return _cmd_list_paths(canvas, req)
	if cmd == "export_uvtt":
		return _cmd_export_uvtt(g, canvas, req)
	if cmd == "layer_presets":
		return _cmd_layer_presets()
	if cmd == "edit_layer_presets":
		return _cmd_edit_layer_presets(g, req)
	if cmd == "symbol_rules":
		return _cmd_symbol_rules()
	if cmd == "set_symbol_rules":
		return _cmd_set_symbol_rules(req)
	if cmd == "hex_crawl":
		return _cmd_hex_crawl(g, canvas, req)
	if cmd == "set_hex_crawl":
		return _cmd_set_hex_crawl(g, canvas, req)
	if cmd == "mark_cells":
		return _cmd_mark_cells(g, canvas, req)
	if cmd == "export_player_map":
		return _cmd_export_player_map(g, canvas, req)
	if cmd == "palettes":
		return _cmd_palettes()
	if cmd == "set_palettes":
		return _cmd_set_palettes(g, req)
	return _cmd_save_map(g, req)

const MAX_LOAD_ERRORS = 200

const OUTPUT_SETTINGS = ["application/run/disable_stdout", "application/run/disable_stderr",
	"logging/file_logging/enable_file_logging", "logging/file_logging/log_path",
	"logging/file_logging/max_log_files"]

func _output_settings():
	var out = {}
	for name in OUTPUT_SETTINGS:
		out[name] = ProjectSettings.get_setting(name) if ProjectSettings.has_setting(name) else null
	out["stdout_verbose"] = OS.is_stdout_verbose()
	return out

func _cmd_load_errors():
	if not ResourceLoader.has_method("get_errors"):
		return _ok({"available": false, "errors": [], "note": "this engine has no ResourceLoader.get_errors",
			"output_settings": _output_settings()})
	var raw = ResourceLoader.call("get_errors")
	var errors = []
	if typeof(raw) == TYPE_ARRAY or typeof(raw) == TYPE_STRING_ARRAY:
		for item in raw:
			if errors.size() >= MAX_LOAD_ERRORS:
				break
			errors.append(_cap(str(item)))
	elif typeof(raw) == TYPE_STRING:
		for line in raw.split(char(10), false):
			if errors.size() >= MAX_LOAD_ERRORS:
				break
			errors.append(_cap(line))
	return _ok({"available": true, "errors": errors, "output_settings": _output_settings()})

func _num_param(req, key, default_value):
	var value = _dget(req, key, default_value)
	if typeof(value) != TYPE_INT and typeof(value) != TYPE_REAL:
		return [false, "%s must be a number" % key]
	return [true, float(value)]

func _bool_param(req, key, default_value):
	var value = _dget(req, key, default_value)
	if typeof(value) != TYPE_BOOL:
		return [false, "%s must be true or false" % key]
	return [true, value]

# "" when the object has every name (method or variable); otherwise the message.
func _missing(obj, methods, variables):
	for name in methods:
		if not obj.has_method(name):
			return "Wonderdraft changed: %s has no method %s" % [obj.get_class(), name]
	for name in variables:
		if not _has_property(obj, name):
			return "Wonderdraft changed: %s has no variable %s" % [obj.get_class(), name]
	return ""

func _map_open():
	if not has_node(SPLASH_PATH):
		return true
	return not get_node(SPLASH_PATH).visible

func _busy(g):
	if _scene_loading():
		return "loading the map"
	if _input_queue.size() > 0:
		return "carving"

	if _generate_thread != null:
		if OS.get_ticks_msec() - _generate_started <= _thread_expire_ms():
			return "generating"
		_abandon_generate(g)
	if _coast_thread != null:
		if OS.get_ticks_msec() - _coast_started <= _thread_expire_ms():
			return "tracing the coast"
		_abandon_coast()
	if _owl_pending:
		return "owl"
	if _merge_pending:
		if OS.get_ticks_msec() - _merge_started > MERGE_EXPIRE_MS:
			_merge_done()
		else:
			return "merging"
	if not _player_export.empty():
		return "exporting"
	# Until the user's export settings are back, the export isn't over.
	if not _export_restore.empty():
		return "exporting"
	if _uvtt_busy():
		return "exporting"
	for name in ["is_saving", "is_exporting", "is_generating"]:
		if _has_property(g, name) and _oget(g, name) == true:
			return name.substr(3, name.length() - 3)

	for pair in [["is_backup_queued", "backing up"], ["is_extracting", "extracting"], ["is_reloading", "loading"]]:
		if _has_property(g, pair[0]) and _oget(g, pair[0]) == true:
			return pair[1]
	if _owl_settle > 0:
		return "owl"

	if has_node(CANVAS_PATH) and get_node(CANVAS_PATH).has_node("Landmass/Landmass_Lasso"):
		var lasso = get_node(CANVAS_PATH).get_node("Landmass/Landmass_Lasso")
		if _has_property(lasso, "is_capturing") and _oget(lasso, "is_capturing") == true:
			return "capturing land"
		if _lasso_confirming != null and _oget(lasso, "clipping") != null and OS.get_ticks_msec() < _lasso_confirming:
			return "placing land"
	if not _save_watch.empty():
		return "saving"
	if not _wizard_restore.empty():
		return "generating"
	return ""

func _mark_modified(g):
	if g != null and g.has_method("set_modified"):
		g.set_modified()

func _history_id(canvas):
	var history = _oget(canvas, "history") if _has_property(canvas, "history") else null
	return history.get_instance_id() if typeof(history) == TYPE_OBJECT and history != null else 0

func _cmd_status(g, canvas):
	var missing = _missing(g, [], ["map_width", "map_height", "map_file_path", "is_modified"])
	if missing != "":
		return _err(missing)
	var symbols = 0
	if canvas.has_node("Sprites"):
		symbols = canvas.get_node("Sprites").get_child_count()
	_adopt_made_map(g, canvas)
	var busy = _busy(g)
	return _ok({
		"map_open": _map_open(),
		"map_file": _oget(g, "map_file_path"),
		"map_size": {"w": int(_oget(g, "map_width")), "h": int(_oget(g, "map_height"))},
		"modified": _oget(g, "is_modified") == true,
		"symbols": symbols,
		"busy": busy if busy != "" else false,
		"drawing": _drawing(),
		"settings": _settings_view(),
		"history_id": _history_id(canvas),
		"last_save": _last_save if not _last_save.empty() else null,
		"dialog": _open_dialog() if _open_dialog() != "" else null,

		"undo_limit": _undo_limit(canvas),
		# The river tool's own width range in map pixels, read live: the
		# smallest is 2, or lower when a mod lowers it (Thin Rivers: 1).
		"river_width": _river_width(canvas),

		"mods": _mods_view(),
		# How the last export_player_map went, null before the first.
		"player_export": _player_result,
	})

# {min, max} of the river tool's width, or null without one. carve_river
# takes widths in this range.
func _river_width(canvas):
	if not canvas.has_node("Rasterizer_Tools/River_Tool"):
		return null
	var river = canvas.get_node("Rasterizer_Tools/River_Tool")
	if not _has_property(river, "min_size") or not _has_property(river, "max_size"):
		return null
	return {"min": float(_oget(river, "min_size")), "max": float(_oget(river, "max_size"))}

func _undo_limit(canvas):
	var history = _oget(canvas, "history") if _has_property(canvas, "history") else null
	if typeof(history) != TYPE_OBJECT or history == null or not _has_property(history, "max_undos"):
		return null
	return int(_oget(history, "max_undos"))

# Every symbol texture the editor has loaded: [{texture, group, set, type}].
func _symbol_assets(g):
	var out = []
	var lookup = _oget(g, "sprites_lookup")
	if typeof(lookup) != TYPE_DICTIONARY:
		return out
	for group in lookup.keys():
		var sets = lookup[group]
		if typeof(sets) != TYPE_DICTIONARY:
			continue
		var kind = GROUP_TYPES[group] if GROUP_TYPES.has(group) else "symbol"
		for set_key in sets.keys():
			var textures = sets[set_key]
			if typeof(textures) != TYPE_ARRAY:
				continue
			for texture in textures:
				if typeof(texture) == TYPE_OBJECT and texture != null and texture is Texture:
					out.append({"texture": texture.resource_path, "group": str(group),
						"set": str(set_key), "type": kind, "_tex": texture})
	return out

func _cmd_list_symbol_assets(g, canvas, req):
	var missing = _missing(g, [], ["sprites_lookup"])
	if missing != "":
		return _err(missing)
	var search = str(_dget(req, "search", "")).to_lower()
	var matches = []
	for asset in _symbol_assets(g):
		if search != "" and asset["texture"].to_lower().find(search) < 0 and asset["set"].to_lower().find(search) < 0:
			continue
		matches.append(asset)
	var sets_only = _bool_param(req, "sets", false)
	if not sets_only[0]:
		return _err(sets_only[1])
	if sets_only[1]:
		# One row per set (for scatter_symbols' set and a first look).
		var by_set = {}
		var order = []
		for asset in matches:
			var key = asset["group"] + "/" + asset["set"]
			if not by_set.has(key):
				by_set[key] = {"set": asset["set"], "group": asset["group"], "type": asset["type"], "count": 0,
					"example": asset["texture"]}
				order.append(key)
			by_set[key]["count"] += 1
		var rows = []
		for key in order:
			rows.append(by_set[key])
		var set_page = _page(rows, req, 200)
		return _ok({"sets": set_page[0], "total": rows.size(), "truncated": set_page[1],
			"scale_limits": _scale_limits(canvas)})
	var page = _page(matches, req, 100)
	# Only the page: whether each takes custom colours (place_symbol colors).
	var listed = []
	for asset in page[0]:
		var item = {}
		for key in asset.keys():
			if key != "_tex":
				item[key] = asset[key]
		var shape = _symbol_shape(g, asset)
		item["colorable"] = CUSTOM_COLOR_MODES.has(shape[2])
		# Its size on the map at scale 1, in map pixels (the texture's own).
		var size = asset["_tex"].get_size()
		item["size"] = [int(size.x), int(size.y)]

		item["radius"] = shape[0]
		item["offset"] = [shape[1].x, shape[1].y]
		item["draw_mode"] = shape[2]
		listed.append(item)
	return _ok({"assets": listed, "total": matches.size(), "truncated": page[1],
		"scale_limits": _scale_limits(canvas)})

func _scale_limits(canvas):
	var path = "Sprite_Tools/Paint_Sprite"
	if not canvas.has_node(path):
		return SCALE_LIMITS_DEFAULT
	var brush = canvas.get_node(path)
	if not _has_property(brush, "min_brush_scale") or not _has_property(brush, "max_brush_scale"):
		return SCALE_LIMITS_DEFAULT
	return [float(_oget(brush, "min_brush_scale")), float(_oget(brush, "max_brush_scale"))]

# [true, scale] when scale is inside Wonderdraft's limits, else [false, message].
func _scale_in_limits(canvas, value, key):
	var limits = _scale_limits(canvas)
	if value < limits[0] - 0.0001 or value > limits[1] + 0.0001:
		var why = " (Wonderdraft's Unlock Symbol Scale Limits preference allows 0.05 to 4)" if limits[1] < 4 else ""
		return [false, "%s must be from %s to %s%s" % [key, limits[0], limits[1], why]]
	return [true, value]

func _layer_flag(g, name, z):
	var flags = _oget(g, name) if _has_property(g, name) else null
	var offset = int(_oget(g, "symbol_layer_offset")) if _has_property(g, "symbol_layer_offset") else MAX_LAYER
	var i = offset - int(z)
	if typeof(flags) != TYPE_ARRAY or i < 0 or i >= flags.size():
		return null
	return flags[i]

func _symbol_editable(g, node):
	if not node.visible:
		return false
	return _layer_flag(g, "symbol_layer_lock", node.z_index) != true

func _box_rects(canvas):
	var out = []
	if canvas.has_node("Boxes"):
		for box in canvas.get_node("Boxes").get_children():
			if box is Control:
				out.append(Rect2(box.rect_position, box.rect_size))
	return out

func _page(items, req, default_limit):
	var offset = _clamp_param(req, "offset", 0, 0, 1000000)
	var limit = _clamp_param(req, "limit", default_limit, 1, 1000)
	var out = []
	var spent = 0
	for i in range(offset, items.size()):
		if out.size() >= limit:
			break
		spent += JSON.print(items[i]).length()
		# Always return at least one item, so offset paging can't get stuck.
		if spent > RESPONSE_BUDGET and out.size() > 0:
			break
		out.append(items[i])
	return [out, offset + out.size() < items.size()]

func _symbol_shape(g, asset):
	var path = asset["texture"]
	var folder = path.get_base_dir()
	var file = path.get_file()
	var entry = null
	if asset["group"] == "symbols":
		var data = _oget(g, "symbol_data") if _has_property(g, "symbol_data") else null
		if typeof(data) == TYPE_DICTIONARY and data.has(folder) and typeof(data[folder]) == TYPE_DICTIONARY and data[folder].has(file):
			entry = data[folder][file]
	else:
		var sets = _oget(g, "symbol_sets") if _has_property(g, "symbol_sets") else null
		if typeof(sets) == TYPE_DICTIONARY and sets.has(asset["set"]):
			entry = sets[asset["set"]]
	if typeof(entry) != TYPE_DICTIONARY:
		return [24 if asset["type"] == "mountain" else 16, Vector2(0, 0), "normal"]
	return [_dget(entry, "radius", 16), Vector2(float(_dget(entry, "offset_x", 0)), float(_dget(entry, "offset_y", 0))),
		str(_dget(entry, "draw_mode", "normal"))]

const CUSTOM_COLOR_MODES = {"custom_colors": 1, "custom_colors_2": 2}

# [true, colours] for a list of three "#rrggbb"/"#rrggbbaa", else [false, message].
func _three_colors(value):
	if typeof(value) != TYPE_ARRAY or value.size() != 3:
		return [false, "colors must be three \"#rrggbb\" or \"#rrggbbaa\" colours"]
	var out = []
	for item in value:
		var got = _hex_color_alpha(item)
		if not got[0]:
			return [false, "colors: " + got[1]]
		out.append(got[1])
	return [true, out]

const MAX_BATCH = 300

func _symbol_record(g, canvas, assets, req, brush_colors, boxes):
	if typeof(req) != TYPE_DICTIONARY:
		return [false, "must be an object with texture, x and y"]
	if typeof(_dget(req, "texture", null)) != TYPE_STRING:
		return [false, "texture must be a string; find one with list_symbol_assets"]
	var texture = _dget(req, "texture", "")
	var values = {}
	for key in ["x", "y", "rotation", "scale", "layer"]:
		var defaults = {"x": -1, "y": -1, "rotation": 0, "scale": 1, "layer": 0}
		if key == "layer" and _dget(req, "layer", null) == null:
			continue
		var got = _num_param(req, key, defaults[key])
		if not got[0]:
			return [false, got[1]]
		values[key] = got[1]
	var mirror = _bool_param(req, "mirror", false)
	if not mirror[0]:
		return [false, mirror[1]]
	if not assets.has(texture):
		return [false, "%s is not a known symbol; find one with list_symbol_assets" % texture]
	var asset = assets[texture]
	var x = values["x"]
	var y = values["y"]
	if x < 0 or y < 0 or x > float(_oget(g, "map_width")) or y > float(_oget(g, "map_height")):
		return [false, "(%s, %s) is outside the map (%s x %s)" % [x, y, _oget(g, "map_width"), _oget(g, "map_height")]]
	var layer = 0
	if values.has("layer"):
		layer = values["layer"]
		if layer != floor(layer) or layer < -MAX_LAYER or layer > MAX_LAYER:
			return [false, "layer must be a whole number from %d to %d" % [-MAX_LAYER, MAX_LAYER]]
	else:

		for box in boxes:
			if box.has_point(Vector2(x, y)):
				layer = 4
				break

	if _layer_flag(g, "symbol_layer_lock", layer) == true:
		return [false, "symbol layer %d is locked in Wonderdraft's Symbol Layers; unlock it (set_symbol_layers) or pick another layer" % int(layer)]
	var size = values["scale"]
	var in_limits = _scale_in_limits(canvas, size, "scale")
	if not in_limits[0]:
		return [false, in_limits[1]]
	var shape = _symbol_shape(g, asset)
	var color_mode = null
	var colors = null
	if CUSTOM_COLOR_MODES.has(shape[2]):
		color_mode = CUSTOM_COLOR_MODES[shape[2]]
		colors = brush_colors
		if req.has("colors") and _dget(req, "colors", null) != null:
			var got_colors = _three_colors(_dget(req, "colors", null))
			if not got_colors[0]:
				return [false, got_colors[1]]
			colors = got_colors[1]
	elif req.has("colors") and _dget(req, "colors", null) != null:
		return [false, "%s takes no custom colours (its draw mode is %s)" % [texture, shape[2]]]
	var record = {
		"texture": texture,
		"position": Vector2(x, y),
		"rotation": deg2rad(values["rotation"]),
		"scale": Vector2(size, size),
		"z_index": int(layer),
		"offset": shape[1],
		"radius": shape[0],
		"type": asset["type"],
		"mirror": mirror[1],
		"sample": null,
		"custom_colors": colors,
		"custom_color_mode": color_mode,
	}
	return [true, record, asset, shape[2]]

func _place_symbols(g, canvas, requests, req = {}):
	if not canvas.has_node("Sprite_Tools/Paint_Sprite") or not has_node(COMMON_PATH):
		return [false, "Wonderdraft changed: no symbol brush at %s/Sprite_Tools/Paint_Sprite" % CANVAS_PATH]
	var brush = canvas.get_node("Sprite_Tools/Paint_Sprite")
	var common = get_node(COMMON_PATH)
	var missing = _missing(brush, ["load_sprite"], [])
	if missing == "":
		missing = _missing(common, ["serialize_sprites"], [])
	if missing == "":
		missing = _missing(canvas, [], ["history"])
	if missing == "":
		missing = _missing(g, ["set_modified"], ["map_width", "map_height", "is_modified", "sprites_lookup"])
	if missing != "":
		return [false, missing]
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not history.has_method("record_sprites"):
		return [false, "Wonderdraft changed: the canvas history has no record_sprites"]
	var assets = {}
	for asset in _symbol_assets(g):
		assets[asset["texture"]] = asset
	# The brush's current colours, for colourable symbols given none (copied:
	# the records must not share the brush's array).
	var brush_colors = null
	if _has_property(brush, "custom_colors") and typeof(_oget(brush, "custom_colors")) == TYPE_ARRAY and _oget(brush, "custom_colors").size() == 3:
		brush_colors = []
		for c in _oget(brush, "custom_colors"):
			brush_colors.append(c)
	var boxes = _box_rects(canvas)
	var records = []
	for i in range(requests.size()):
		var built = _symbol_record(g, canvas, assets, requests[i], brush_colors, boxes)
		if not built[0]:
			if requests.size() == 1:
				return [false, built[1]]
			return [false, "symbol %d: %s" % [i, built[1]]]

		if built[3] == "sample_color" and brush.has_method("sample"):
			built[1]["sample"] = brush.sample(built[1]["position"])
		records.append(built)
	var rules = _symbols_ready(canvas, brush, records, req)
	if rules["error"] != "":
		return [false, rules["error"]]
	if rules["wait"]:
		return [true, [], {"needs_water": true}]
	var nodes = []
	for built in records:
		var node = brush.load_sprite(built[1])
		if typeof(node) != TYPE_OBJECT or node == null:
			break

		if _layer_flag(g, "symbol_layer_vis", node.z_index) == false:
			node.visible = false
		nodes.append(node)
	var serialized = []
	var expected = records.size()
	var verdict = null
	if rules["lock"] != null and nodes.size() == expected:
		verdict = _judge_symbols(canvas, brush, nodes, rules)
		nodes = verdict["kept"]
		expected = nodes.size()
		if expected == 0:
			return [true, [], verdict]
	if nodes.size() > 0:
		serialized = common.serialize_sprites(nodes)
	if nodes.size() != expected or typeof(serialized) != TYPE_ARRAY or serialized.size() != nodes.size():

		var undoable = false
		if nodes.size() > 0:
			if typeof(serialized) == TYPE_ARRAY and serialized.size() == nodes.size():
				history.record_sprites(brush, serialized, false)
				undoable = true
			_mark_modified(g)
		var what = "they are one undo step" if undoable else "they are not undoable"
		return [false, "Wonderdraft changed: load_sprite or serialize_sprites failed after %d of %d symbols; those %d were placed and %s" % [nodes.size(), expected, nodes.size(), what]]
	history.record_sprites(brush, serialized, false)
	_mark_modified(g)
	return [true, records, verdict]

# What the Symbols mod did, added to a reply.
func _with_verdict(out, verdict):
	if verdict != null:
		out["taken_back"] = verdict["taken_back"]
		out["moved"] = verdict["moved"]
		out["symbol_rules"] = verdict["rules"]
		if verdict["sea_tint"] == false:
			out["sea_tint"] = false
	return _ok(out)

func _cmd_place_symbol(g, canvas, req):
	var done = _place_symbols(g, canvas, [req], req)
	if not done[0]:
		return _err(done[1])
	if done[2] != null and done[2].has("needs_water"):
		return _ok({"needs_water": true})
	if done[1].empty():
		return _with_verdict({"placed": 0}, done[2])
	var record = done[1][0][1]
	var asset = done[1][0][2]
	var at = record["position"]
	if done[2] != null:
		at = done[2]["kept"][0].position
	return _with_verdict({"texture": record["texture"], "type": asset["type"],
		"position": {"x": at.x, "y": at.y},
		"radius": record["radius"], "layer": record["z_index"]}, done[2])

# Compact batch: `textures` once, then per symbol [texture index, x, y,
# rotation, scale, mirror, layer], so MAX_BATCH symbols fit in one 16 KiB
# request (the bridge hashes requests in GDScript; the cap keeps that cheap).
func _cmd_place_symbols(g, canvas, req):
	var textures = _dget(req, "textures", null)
	if typeof(textures) != TYPE_ARRAY:
		return _err("textures must be a list of texture paths")
	var rows = _dget(req, "symbols", null)
	if typeof(rows) != TYPE_ARRAY:
		return _err("symbols must be a list of [texture index, x, y, rotation, scale, mirror, layer]")
	if rows.size() < 1:
		return _err("place at least 1 symbol")
	if rows.size() > MAX_BATCH:
		return _err("at most %d symbols per call" % MAX_BATCH)
	var keys = ["x", "y", "rotation", "scale", "mirror", "layer"]
	var requests = []
	for i in range(rows.size()):
		var row = rows[i]
		var index = row[0] if typeof(row) == TYPE_ARRAY and row.size() == 7 else null
		if typeof(index) != TYPE_INT and typeof(index) != TYPE_REAL:
			return _err("symbol %d: must be [texture index, x, y, rotation, scale, mirror, layer]" % i)
		if index != floor(index) or index < 0 or index >= textures.size():
			return _err("symbol %d: texture index %s is not in textures" % [i, index])
		var entry = {"texture": textures[int(index)]}
		for k in range(keys.size()):
			entry[keys[k]] = row[k + 1]
		for shared in ["colors"]:
			if req.has(shared) and _dget(req, shared, null) != null:
				entry[shared] = _dget(req, shared, null)
		requests.append(entry)
	var done = _place_symbols(g, canvas, requests, req)
	if not done[0]:
		return _err(done[1])
	if done[2] == null:
		return _ok({"placed": done[1].size()})
	if done[2].has("needs_water"):
		return _ok({"needs_water": true})
	return _with_verdict({"placed": done[2]["kept"].size()}, done[2])

# The symbol's drawn Sprite child, or null.
func _sprite_child(node):
	for child in node.get_children():
		if child is Sprite:
			return child
	return null

func _cmd_list_symbols(canvas, req):
	if not canvas.has_node("Sprites"):
		return _err("Wonderdraft changed: no Sprites layer under the canvas")
	var nodes = []
	for node in canvas.get_node("Sprites").get_children():
		if node is Node2D:
			nodes.append(node)
	var offset = _clamp_param(req, "offset", 0, 0, 1000000)
	var limit = _clamp_param(req, "limit", 200, 1, 1000)
	var symbols = []
	# Encode only the requested page (the map may hold thousands).
	for i in range(offset, min(nodes.size(), offset + limit)):
		var node = nodes[i]
		var sprite = _sprite_child(node)
		var kind = _oget(node, "type") if _has_property(node, "type") else ""
		symbols.append({
			"texture": sprite.texture.resource_path if sprite != null and sprite.texture != null else "",
			"type": kind,
			"x": node.position.x,
			"y": node.position.y,
			"rotation": rad2deg(node.rotation),
			"scale": node.scale.x,
			"layer": node.z_index,

			"mirror": sprite != null and sprite.flip_h,

			"radius": _oget(node, "radius") if _has_property(node, "radius") else null,
			# Its editor id: delete_items(ids) and resample_symbols take it.
			"id": _oget(node, "id") if _has_property(node, "id") else null,
		})
		if not node.visible:
			symbols[symbols.size() - 1]["hidden"] = true

		if sprite != null and sprite.texture != null:
			var rect = null
			if sprite.has_method("get_aabb"):
				rect = sprite.get_aabb()
			if typeof(rect) == TYPE_RECT2:
				rect = Rect2(rect.position * sprite.scale + sprite.position, rect.size * sprite.scale.abs())
			else:
				var size = sprite.texture.get_size() * sprite.scale.abs()
				var origin = sprite.offset * sprite.scale
				if sprite.centered:
					origin -= size / 2.0
				rect = Rect2(origin + sprite.position, size)
			var sc = node.scale.abs()
			var centre = node.position + ((rect.position + rect.size / 2.0) * node.scale).rotated(node.rotation)
			symbols[symbols.size() - 1]["w"] = stepify(rect.size.x * sc.x, 0.1)
			symbols[symbols.size() - 1]["h"] = stepify(rect.size.y * sc.y, 0.1)
			symbols[symbols.size() - 1]["cx"] = stepify(centre.x, 0.1)
			symbols[symbols.size() - 1]["cy"] = stepify(centre.y, 0.1)
	var page = _page(symbols, {"limit": limit}, limit)
	return _ok({"symbols": page[0], "total": nodes.size(),
		"truncated": offset + page[0].size() < nodes.size()})

# The undo stack: counts, and the fields of the next record to undo, shallow
# (objects are named, not followed). For discovery and for "can I undo that?".
func _cmd_history_view(canvas):
	var history = _oget(canvas, "history") if _has_property(canvas, "history") else null
	if typeof(history) != TYPE_OBJECT or history == null or not _has_property(history, "records") or not _has_property(history, "undone_count"):
		return _err("Wonderdraft changed: the canvas history has no records or undone_count")
	var records = _oget(history, "records")
	var undone = int(_oget(history, "undone_count"))
	var out = {"records": records.size(), "undone": undone,
		"can_undo": undone < records.size(), "can_redo": undone > 0}
	# The newest live record's identity: a command that records a frame later
	# (the land lasso) is checked by watching this change.
	var top = _top_record(history)
	out["top_id"] = 0
	out["live_records"] = records.size() - undone
	if typeof(top) == TYPE_OBJECT and top != null:
		out["top_id"] = top.get_instance_id()
	elif typeof(top) == TYPE_DICTIONARY:
		out["top_id"] = hash(top)
	if undone < records.size():
		var record = records[records.size() - 1 - undone]
		var fields = {}
		if typeof(record) == TYPE_DICTIONARY:
			for key in record.keys():
				fields[str(key)] = _enc(record[key], 1, false)
		elif typeof(record) == TYPE_OBJECT and record != null:
			for entry in record.get_property_list():
				var name = str(entry["name"])
				if name == "" or name == "script" or int(entry["usage"]) & PROPERTY_USAGE_CATEGORY:
					continue
				fields[name] = _enc(_oget(record, name), 1, false)
			out["next_undo_script"] = _script_path(record)
		out["next_undo"] = {"fields": fields}
	return _ok(out)

func _cmd_history(canvas, cmd):
	var method = "on_" + cmd
	var missing = _missing(canvas, [method], ["history"])
	if missing != "":
		return _err(missing)
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not _has_property(history, "undone_count") or not _has_property(history, "records"):
		return _err("Wonderdraft changed: the canvas history has no undone_count or records")
	var before = int(_oget(history, "undone_count"))
	var records = _oget(history, "records").size()
	if cmd == "undo" and before >= records:
		return _err("nothing to undo")
	if cmd == "redo" and before == 0:
		return _err("nothing to redo")
	canvas.call(method)
	var after = int(_oget(history, "undone_count"))
	if after == before:
		return _err("%s changed nothing" % cmd)
	return _ok({"undone": after})

const MAX_LABEL_TEXT = 200
const MIN_LABEL_SIZE = 8
const MAX_LABEL_SIZE = 400

# [true, Color] for "#rrggbb", else [false, message].
func _hex_color(value):
	var ok = typeof(value) == TYPE_STRING and value.length() == 7 and value.begins_with("#")
	if ok:
		for i in range(1, 7):
			if "0123456789abcdefABCDEF".find(value.substr(i, 1)) < 0:
				ok = false
	if not ok:
		return [false, "color must be \"#rrggbb\""]
	return [true, Color(value.substr(1, 6))]

func _cmd_add_label(g, canvas, req):
	if not canvas.has_node("Labels"):
		return _err("Wonderdraft changed: no Labels layer under the canvas")
	var labels = canvas.get_node("Labels")
	var missing = _missing(labels, ["create_label", "set_text"], ["instance", "size", "color"])
	if missing == "":
		missing = _missing(canvas, ["on_label", "unset_tool", "set_tool"], ["current_tool"])
	if missing == "":
		missing = _missing(g, ["set_modified"], ["map_width", "map_height", "is_modified"])
	if missing != "":
		return _err(missing)
	var text = _dget(req, "text", null)
	if typeof(text) != TYPE_STRING:
		return _err("text must be a string")
	if text.strip_edges() == "" or text.length() > MAX_LABEL_TEXT:
		return _err("text must be 1 to %d characters" % MAX_LABEL_TEXT)
	var values = {}
	for key in ["x", "y"]:
		var got = _num_param(req, key, -1)
		if not got[0]:
			return _err(got[1])
		values[key] = got[1]
	var x = values["x"]
	var y = values["y"]
	if x < 0 or y < 0 or x > float(_oget(g, "map_width")) or y > float(_oget(g, "map_height")):
		return _err("(%s, %s) is outside the map (%s x %s)" % [x, y, _oget(g, "map_width"), _oget(g, "map_height")])
	var size = null
	if req.has("size") and _dget(req, "size", null) != null:
		var got_size = _num_param(req, "size", 0)
		if not got_size[0]:
			return _err(got_size[1])
		size = got_size[1]
		if size != floor(size) or size < MIN_LABEL_SIZE or size > MAX_LABEL_SIZE:
			return _err("size must be a whole number from %d to %d" % [MIN_LABEL_SIZE, MAX_LABEL_SIZE])
	var color = null
	if req.has("color") and _dget(req, "color", null) != null:
		var got_color = _hex_color(_dget(req, "color", null))
		if not got_color[0]:
			return _err(got_color[1])
		color = got_color[1]

	var styles = {}
	for key in LABEL_STYLE_KEYS:
		if req.has(key) and _dget(req, key, null) != null:
			styles[key] = _dget(req, key, null)
	var style_ops = _label_ops(styles)
	if not style_ops[0]:
		return _err(style_ops[1])
	var previous_tool = _oget(canvas, "current_tool")
	var saved_size = _oget(labels, "size")
	var saved_color = _oget(labels, "color")

	var before_ids = {}
	for child in labels.get_children():
		before_ids[child.get_instance_id()] = true
	canvas.on_label()
	if size != null:
		labels.set("size", int(size))
	if color != null:
		labels.set("color", color)
	labels.create_label(Vector2(x, y))
	labels.set("size", saved_size)
	labels.set("color", saved_color)
	var label = null
	var added = 0
	for child in labels.get_children():
		if not before_ids.has(child.get_instance_id()):
			label = child
			added += 1
	if label == null or added != 1 or _oget(labels, "instance") != label:
		canvas.unset_tool()
		if typeof(previous_tool) == TYPE_OBJECT and previous_tool != null and previous_tool != labels:
			canvas.set_tool(previous_tool)
		return _err("Wonderdraft did not create the label")
	labels.set_text(text)

	if label.has_method("cache_data"):
		label.cache_data()
	var final_size = _oget(label, "size") if _has_property(label, "size") else size
	canvas.unset_tool()
	if typeof(previous_tool) == TYPE_OBJECT and previous_tool != null and previous_tool != labels:
		canvas.set_tool(previous_tool)
	var styled = false
	if style_ops[1].size() > 0:
		var problem = _edit_one_label(canvas, labels, label, style_ops[1])
		if problem != "":
			_mark_modified(g)
			return _err("the label was added, but styling it failed: " + problem)
		styled = true
		if labels.get_children().has(label):
			text = label.get_text()
	_mark_modified(g)
	return _ok({"text": text, "x": x, "y": y, "size": final_size, "styled": styled})

const LABEL_PANEL = "Label_Scroll/Label_Margin/Label_Panel"
const MAX_LABEL_EDITS = 20
const LABEL_TOOL_VARS = ["font", "size", "color", "outline_size", "outline_color", "glow_size", "glow_color", "extra_spacing_char",
	"align", "curvature", "custom_z_index", "custom_z_index_enabled"]
const LABEL_NUMBERS = {"size": ["set_size", MIN_LABEL_SIZE, MAX_LABEL_SIZE], "outline_width": ["set_outline_size", 0, 32],
	"glow_width": ["set_glow_size", 0, 32], "letter_spacing": ["set_letter_spacing", -512, 512]}
const LABEL_COLORS = {"color": "set_color", "outline_color": "set_outline_color", "glow_color": "set_glow_color"}
# Label panel controls (paths under LABEL_PANEL) an edit may drive, as a user
# does with the label selected.
const LABEL_CURVE = "Label_Curvature_Container/Curve_Spin_Slider/Slider"
const LABEL_SHARPEN = "SharpenFonts_CheckButton"
const LABEL_LAYER = "Layer/Layer_Options"
const LABEL_PRESET = "Label_Preset_Container/Label_Preset_Options"
const LABEL_ALIGNS = {"left": "Alignment_Container/Align_Left", "center": "Alignment_Container/Align_Center",
	"right": "Alignment_Container/Align_Right"}
const LABEL_NAMER = "Name_Generator_Container/Name_Generator_Options"
const LABEL_NAMER_BUTTON = "Name_Generator_Container/Name_Generator_Button"
const LABEL_NAME_KINDS = {"water": "Bodies Of Water", "settlement": "Settlements"}
# Every key edit_labels / add_label take for styling.
const LABEL_STYLE_KEYS = ["font", "outline_width", "outline_color", "glow_width", "glow_color", "letter_spacing",
	"curvature", "align", "layer", "preset", "rotation", "generate_name"]
# edit_labels only: move_to [x, y].

func _label_panel_control(rel):
	var path = PANELS_PATH + "/" + LABEL_PANEL + "/" + rel
	if has_node(path):
		return get_node(path)
	return null

func _option_items(control):
	var out = []
	for i in range(control.get_item_count()):
		out.append(control.get_item_text(i))
	return out

# The values of a panel's option controls, by path, for _sync_panel.
func _panel_values(panel_name):
	var out = {}
	var path = PANELS_PATH + "/" + panel_name
	if not has_node(path):
		return out
	var controls = []
	_panel_controls(get_node(path), "", controls)
	for item in controls:
		var control = item[1]
		if control is Range:
			out[item[0]] = control.value
		elif control is OptionButton:
			out[item[0]] = control.selected
		elif control is ColorPickerButton:
			out[item[0]] = control.color
		elif control is BaseButton and control.toggle_mode:
			out[item[0]] = control.pressed
	return out

# The font names in the label panel's list.
func _label_fonts():
	var path = PANELS_PATH + "/" + LABEL_PANEL + "/Font_Options"
	var out = []
	if has_node(path):
		var options = get_node(path)
		for i in range(options.get_item_count()):
			out.append(options.get_item_text(i))
	return out

# Restyle or rename labels: [true, ops] from the request, or [false, message].
func _label_ops(req):
	var ops = []
	for key in LABEL_NUMBERS.keys():
		if req.has(key) and _dget(req, key, null) != null:
			var spec = LABEL_NUMBERS[key]
			var got = _num_param(req, key, 0)
			if not got[0] or got[1] != floor(got[1]) or got[1] < spec[1] or got[1] > spec[2]:
				return [false, "%s must be a whole number from %d to %d" % [key, spec[1], spec[2]]]
			ops.append([spec[0], int(got[1])])
	for key in LABEL_COLORS.keys():
		if req.has(key) and _dget(req, key, null) != null:
			var got_color = _hex_color(_dget(req, key, null))
			if not got_color[0]:
				return [false, "%s: %s" % [key, got_color[1]]]
			ops.append([LABEL_COLORS[key], got_color[1]])
	if req.has("font") and _dget(req, "font", null) != null:
		var font = _dget(req, "font", null)
		var fonts = _label_fonts()
		if typeof(font) != TYPE_STRING or not fonts.has(font):
			return [false, "font must be one of: %s" % PoolStringArray(fonts).join(", ")]
		ops.append(["font", fonts.find(font)])
	if req.has("new_text") and _dget(req, "new_text", null) != null:
		var text = _dget(req, "new_text", null)
		if typeof(text) != TYPE_STRING or text.strip_edges() == "" or text.length() > MAX_LABEL_TEXT:
			return [false, "new_text must be 1 to %d characters" % MAX_LABEL_TEXT]
		ops.append(["text", text])
	if req.has("curvature") and _dget(req, "curvature", null) != null:
		var curve = _num_param(req, "curvature", 0)
		if not curve[0] or curve[1] < -1 or curve[1] > 1:
			return [false, "curvature must be a number from -1 to 1 (0 is straight)"]
		var curve_control = _label_panel_control(LABEL_CURVE)
		if curve_control == null or not (curve_control is Range):
			return [false, "Wonderdraft changed: no curvature slider in the label panel"]
		if curve[1] < curve_control.min_value or curve[1] > curve_control.max_value:
			return [false, "curvature must be from %s to %s" % [curve_control.min_value, curve_control.max_value]]
		ops.append(["panel", LABEL_CURVE, curve[1]])
	if req.has("align") and _dget(req, "align", null) != null:
		var align = _dget(req, "align", null)
		if typeof(align) != TYPE_STRING or not LABEL_ALIGNS.has(align):
			return [false, "align must be left, center or right"]
		if _label_panel_control(LABEL_ALIGNS[align]) == null:
			return [false, "Wonderdraft changed: no %s in the label panel" % LABEL_ALIGNS[align]]
		ops.append(["panel", LABEL_ALIGNS[align], true])
	if req.has("sharpen") and _dget(req, "sharpen", null) != null:
		return [false, "sharpen applies to every label on the map: use set_map_style(sharpen_labels=...)"]
	if req.has("layer") and _dget(req, "layer", null) != null:
		var layer = _num_param(req, "layer", 0)
		if not layer[0] or layer[1] != floor(layer[1]) or abs(layer[1]) > 5:
			return [false, "layer must be a whole number from -5 to 5 (0 is Default)"]
		var item = "Default"
		if layer[1] > 0:
			item = "+%d" % int(layer[1])
		elif layer[1] < 0:
			item = "%d" % int(layer[1])
		var layer_control = _label_panel_control(LABEL_LAYER)
		if layer_control == null or not (layer_control is OptionButton) or not _option_items(layer_control).has(item):
			return [false, "Wonderdraft changed: the label panel's layer list has no %s" % item]
		ops.append(["panel", LABEL_LAYER, item])
	if req.has("move_to") and _dget(req, "move_to", null) != null:
		var m = _dget(req, "move_to", null)
		var ok = typeof(m) == TYPE_ARRAY and m.size() == 2
		if ok:
			for v in m:
				if typeof(v) != TYPE_INT and typeof(v) != TYPE_REAL:
					ok = false
		if not ok:
			return [false, "move_to must be [x, y], the label's new centre in map pixels"]
		ops.append(["move", Vector2(float(m[0]), float(m[1]))])
	if req.has("rotation") and _dget(req, "rotation", null) != null:
		var turn = _num_param(req, "rotation", 0)
		if not turn[0] or turn[1] < -360 or turn[1] > 360:
			return [false, "rotation must be degrees from -360 to 360"]
		ops.append(["rotation", turn[1]])
	if req.has("generate_name") and _dget(req, "generate_name", null) != null:
		var kind = _dget(req, "generate_name", null)
		if typeof(kind) != TYPE_STRING or not LABEL_NAME_KINDS.has(kind):
			return [false, "generate_name must be water or settlement"]
		if req.has("new_text") and _dget(req, "new_text", null) != null:
			return [false, "pass new_text or generate_name, not both"]
		var namer = _label_panel_control(LABEL_NAMER)
		if namer == null or _label_panel_control(LABEL_NAMER_BUTTON) == null or not _option_items(namer).has(LABEL_NAME_KINDS[kind]):
			return [false, "Wonderdraft changed: no %s name generator in the label panel" % LABEL_NAME_KINDS[kind]]
		ops.append(["generate", LABEL_NAME_KINDS[kind]])
	# A preset goes first, so styles passed with it override it.
	if req.has("preset") and _dget(req, "preset", null) != null:
		var preset = _dget(req, "preset", null)
		var control = _label_panel_control(LABEL_PRESET)
		var presets = _option_items(control) if control != null else []
		if typeof(preset) != TYPE_STRING or not presets.has(preset):
			return [false, "preset must be one of: %s" % PoolStringArray(presets).join(", ")]
		ops.push_front(["panel", LABEL_PRESET, preset])
	return [true, ops]

func _edit_one_label(canvas, labels, label, ops):

	if _oget(canvas, "current_tool") == labels:
		canvas.unset_tool()
	var pressed = _press_tool(canvas, "label")
	if not pressed[0]:
		return pressed[1]
	var saved = {}
	for key in LABEL_TOOL_VARS:
		if _has_property(labels, key):
			saved[key] = _oget(labels, key)
	var font_options = get_node(PANELS_PATH + "/" + LABEL_PANEL + "/Font_Options") if has_node(PANELS_PATH + "/" + LABEL_PANEL + "/Font_Options") else null
	var font_index = font_options.selected if font_options != null else -1
	var panel_before = _panel_values(LABEL_PANEL)
	if label.has_method("cache_data"):
		label.cache_data()
	labels.set("instance", label)
	var problem = ""
	for op in ops:
		if op[0] == "font":
			if font_options == null:
				continue
			font_options.select(op[1])
			font_options.emit_signal("item_selected", op[1])
		elif op[0] == "text":
			labels.set_text(op[1])
			if _has_property(label, "dirty"):
				label.set("dirty", true)
		elif op[0] == "panel":
			var control = _label_panel_control(op[1])
			if control == null:
				problem = "Wonderdraft changed: no %s in the label panel" % op[1]
				break
			# A button already pressed emits nothing; press it anyway.
			if control is BaseButton and not (control is CheckButton) and control.toggle_mode and op[2] == true:
				control.set_block_signals(true)
				control.pressed = true
				control.set_block_signals(false)
				control.emit_signal("pressed")
			else:
				var bad = _apply_option(control, op[1], op[2])
				if bad != "":
					problem = bad
					break
			if _has_property(label, "dirty"):
				label.set("dirty", true)
		elif op[0] == "move":
			if label.has_method("set_true_position"):
				label.set_true_position(op[1])
			else:
				label.rect_position = op[1] - label.rect_size / 2.0
			if _has_property(label, "dirty"):
				label.set("dirty", true)
		elif op[0] == "rotation":

			label.set("rect_rotation", op[1])
			if _has_property(label, "dirty"):
				label.set("dirty", true)
		elif op[0] == "generate":
			var namer = _label_panel_control(LABEL_NAMER)
			var button = _label_panel_control(LABEL_NAMER_BUTTON)
			if namer == null or button == null:
				problem = "Wonderdraft changed: no name generator in the label panel"
				break
			var bad_kind = _apply_option(namer, LABEL_NAMER, op[1])
			if bad_kind != "":
				problem = bad_kind
				break
			button.emit_signal("pressed")
			if _has_property(label, "dirty"):
				label.set("dirty", true)
		else:
			labels.call(op[0], op[1])

			if _has_property(label, "dirty"):
				label.set("dirty", true)
	_reselect(canvas, pressed[2])
	labels.set("instance", null)
	for key in saved.keys():
		labels.set(key, saved[key])
	if font_options != null and font_index >= 0:
		_sync_panel(LABEL_PANEL, {"Font_Options": font_index})
	_sync_panel(LABEL_PANEL, panel_before)
	return problem

func _cmd_edit_labels(g, canvas, req):
	if not canvas.has_node("Labels"):
		return _err("Wonderdraft changed: no Labels layer under the canvas")
	var labels = canvas.get_node("Labels")
	var missing = _missing(labels, ["set_text", "set_size", "set_color", "set_outline_size", "set_outline_color", "set_glow_size", "set_glow_color", "set_letter_spacing"], ["instance"])
	if missing != "":
		return _err(missing)
	var rect = _rect_param(req)
	if not rect[0]:
		return _err(rect[1])
	var text = _dget(req, "text", null)
	if text != null and typeof(text) != TYPE_STRING:
		return _err("text must be a string (an exact label text to match)")
	var got = _label_ops(req)
	if not got[0]:
		return _err(got[1])
	if got[1].size() == 0:
		return _err("pass at least one of new_text, size, color, font, outline_width, outline_color, glow_width, glow_color, letter_spacing, curvature, align, layer, preset, rotation, generate_name, move_to")
	var chosen = []
	for node in labels.get_children():
		if not _item_inside("labels", node, rect[1]):
			continue
		if text != null and (not node.has_method("get_text") or node.get_text() != text):
			continue
		chosen.append(node)
	if chosen.size() > MAX_LABEL_EDITS:
		return _err("%d labels match; edit at most %d at a time (each is an undo step, and the history keeps only Wonderdraft's undo limit)" % [chosen.size(), MAX_LABEL_EDITS])
	if req.has("move_to") and _dget(req, "move_to", null) != null and chosen.size() > 1:
		return _err("%d labels match; move_to moves one label, so narrow rect or text to one" % chosen.size())
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var done = 0
	for node in chosen:
		var problem = _edit_one_label(canvas, labels, node, got[1])
		if problem != "":
			if done > 0:
				_mark_modified(g)
			return _err("%s (%d of %d labels were edited)" % [problem, done, chosen.size()])
		done += 1
	if chosen.size() > 0:
		_mark_modified(g)
	var edited = []
	# Only labels still on the map (pointer comparison, never dereferencing
	# one that may have been freed).
	for node in labels.get_children():
		if chosen.has(node):
			edited.append(_label_view(node))
	return _ok({"edited": chosen.size(), "labels": edited})

func _label_centre(node):
	if node.has_method("get_true_position"):
		var at = node.get_true_position()
		if typeof(at) == TYPE_VECTOR2:
			return at
	return node.rect_position + node.rect_size / 2.0

# One label: text, centre (x, y), size, rotation (degrees) and the rest of
# its save data (font, colours as "#rrggbbaa", curvature, align...).
func _label_view(child):
	var centre = _label_centre(child)
	var out = {
		"text": child.text,
		"x": centre.x,
		"y": centre.y,
		"size": _oget(child, "size") if _has_property(child, "size") else null,
		"rotation": child.rect_rotation,
	}

	var box = child.get_box() if child.has_method("get_box") else null
	if typeof(box) == TYPE_RECT2:
		out["w"] = stepify(box.size.x, 0.1)
		out["h"] = stepify(box.size.y, 0.1)
	else:
		out["w"] = stepify(child.rect_size.x, 0.1)
		out["h"] = stepify(child.rect_size.y, 0.1)
	if child.has_method("save"):
		var data = child.save()
		if typeof(data) == TYPE_DICTIONARY:
			for key in data.keys():
				if out.has(key) or key == "position":
					continue
				var value = data[key]
				var t = typeof(value)
				if t == TYPE_COLOR:
					out[key] = _color_text(value)
				elif t == TYPE_NIL or t == TYPE_BOOL or t == TYPE_INT or t == TYPE_REAL or t == TYPE_STRING:
					out[key] = value
	return out

# Labels on the map: text, centre (x, y), size and rotation (degrees).
func _cmd_list_labels(canvas, req):
	if not canvas.has_node("Labels"):
		return _err("Wonderdraft changed: no Labels layer under the canvas")
	var items = []
	for child in canvas.get_node("Labels").get_children():
		if not (child is Control) or not _has_property(child, "text"):
			continue
		items.append(_label_view(child))
	var page = _page(items, req, 200)
	return _ok({"labels": page[0], "total": items.size(), "truncated": page[1]})

const MIN_ZOOM = 0.05
const MAX_ZOOM = 50.0
const ZOOM_OPTIONS_PATH = "/root/Editor/VBoxContainer/Menu_Bar/HBoxContainer/Menu_Bar_Shelf/Zoom_Options"
const MAX_OUTLINE_POINTS = 2000
const OUTLINE_MARGIN = 0.1

func _cmd_fill_land(g, canvas, req):
	if not canvas.has_node("Landmass/Landmass_Lasso"):
		return _err("Wonderdraft changed: no Landmass/Landmass_Lasso under the canvas")
	var lasso = canvas.get_node("Landmass/Landmass_Lasso")
	var missing = _missing(lasso, ["finish", "fill", "erase"], ["points", "closed", "is_pasted"])
	if missing == "":
		missing = _missing(canvas, ["on_landmass_lasso", "unset_tool", "set_tool"], ["current_tool"])
	if missing == "":
		missing = _missing(g, ["set_modified"], ["map_width", "map_height", "is_modified"])
	if missing != "":
		return _err(missing)
	var erasing = _bool_param(req, "erase", false)
	if not erasing[0]:
		return _err(erasing[1])
	var raw = _dget(req, "points", null)
	if typeof(raw) != TYPE_ARRAY:
		return _err("points must be a list of [x, y] pairs")
	if raw.size() < 3:
		return _err("an outline needs at least 3 points")
	if raw.size() > MAX_OUTLINE_POINTS:
		return _err("an outline can have at most %d points" % MAX_OUTLINE_POINTS)
	var width = float(_oget(g, "map_width"))
	var height = float(_oget(g, "map_height"))
	var points = PoolVector2Array()
	for pair in raw:
		var ok = typeof(pair) == TYPE_ARRAY and pair.size() == 2
		if ok:
			for v in pair:
				if typeof(v) != TYPE_INT and typeof(v) != TYPE_REAL:
					ok = false
		if not ok:
			return _err("each point must be [x, y] with two numbers")
		var x = float(pair[0])
		var y = float(pair[1])
		if x < -width * OUTLINE_MARGIN or x > width * (1 + OUTLINE_MARGIN) or y < -height * OUTLINE_MARGIN or y > height * (1 + OUTLINE_MARGIN):
			return _err("(%s, %s) is outside the map (%s x %s, plus 10%%)" % [x, y, width, height])
		points.append(Vector2(x, y))
	if Geometry.triangulate_polygon(points).size() == 0:
		return _err("the outline could not be triangulated: its edges must not cross")
	var held = _lasso_held(canvas)
	if held != "" or _oget(lasso, "points").size() > 0 or _oget(lasso, "is_pasted") == true:
		return _err("the landmass lasso is in use in Wonderdraft; finish or cancel it first")
	var previous_tool = _oget(canvas, "current_tool")
	canvas.on_landmass_lasso()
	lasso.set("points", points)
	lasso.finish()
	var indices = _oget(lasso, "indices") if _has_property(lasso, "indices") else null
	var triangulated = typeof(indices) == TYPE_INT_ARRAY or typeof(indices) == TYPE_ARRAY
	if _oget(lasso, "closed") != true or not triangulated or indices.size() == 0:
		lasso.set("points", PoolVector2Array())
		if previous_tool != lasso:
			canvas.unset_tool()
			if typeof(previous_tool) == TYPE_OBJECT and previous_tool != null:
				canvas.set_tool(previous_tool)
		return _err("Wonderdraft did not accept the outline")
	if erasing[1]:
		lasso.erase()
	else:
		lasso.fill()

	if previous_tool != lasso:
		canvas.unset_tool()
		if typeof(previous_tool) == TYPE_OBJECT and previous_tool != null:
			canvas.set_tool(previous_tool)
	_mark_modified(g)
	return _ok({"points": points.size(), "erase": erasing[1]})

const MAX_PATH_POINTS = 1000
const MAX_PATH_WIDTH = 64

const MIN_PATH_WIDTH = 1.5
const MAX_ROUGHNESS = 1.0

func _path_styles(g):
	var out = []
	var styles = _oget(g, "path_styles") if _has_property(g, "path_styles") else null
	if typeof(styles) == TYPE_ARRAY:
		for texture in styles:
			if typeof(texture) == TYPE_OBJECT and texture != null and texture is Texture:
				out.append(texture.resource_path)
	return out

# [true, PoolVector2Array] or [false, message]: [[x, y], ...] in the map plus
# a 10% margin, with at least `low` and at most `high` points.
func _outline_param(g, req, low, high):
	var raw = _dget(req, "points", null)
	if typeof(raw) != TYPE_ARRAY:
		return [false, "points must be a list of [x, y] pairs"]
	if raw.size() < low:
		return [false, "need at least %d points" % low]
	if raw.size() > high:
		return [false, "at most %d points" % high]
	var width = float(_oget(g, "map_width"))
	var height = float(_oget(g, "map_height"))
	var points = PoolVector2Array()
	for pair in raw:
		var ok = typeof(pair) == TYPE_ARRAY and pair.size() == 2
		if ok:
			for v in pair:
				if typeof(v) != TYPE_INT and typeof(v) != TYPE_REAL:
					ok = false
		if not ok:
			return [false, "each point must be [x, y] with two numbers"]
		var x = float(pair[0])
		var y = float(pair[1])
		if x < -width * OUTLINE_MARGIN or x > width * (1 + OUTLINE_MARGIN) or y < -height * OUTLINE_MARGIN or y > height * (1 + OUTLINE_MARGIN):
			return [false, "(%s, %s) is outside the map (%s x %s, plus 10%%)" % [x, y, width, height]]
		points.append(Vector2(x, y))
	return [true, points]

func _cmd_draw_path(g, canvas, req):
	if not canvas.has_node("Path_Tools/Draw_Path") or not canvas.has_node("Paths"):
		return _err("Wonderdraft changed: no Path_Tools/Draw_Path or Paths under the canvas")
	var tool_node = canvas.get_node("Path_Tools/Draw_Path")
	var layer = canvas.get_node("Paths")
	var missing = _missing(tool_node, ["load_path"], ["color", "start_size", "roughness"])
	if missing == "":
		missing = _missing(g, ["set_modified"], ["map_width", "map_height", "is_modified", "path_styles"])
	if missing == "":
		missing = _missing(canvas, [], ["history"])
	if missing != "":
		return _err(missing)
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not history.has_method("record_path_v2"):
		return _err("Wonderdraft changed: the canvas history has no record_path_v2")
	var got = _outline_param(g, req, 2, MAX_PATH_POINTS)
	if not got[0]:
		var message = got[1]
		if message.begins_with("need"):
			message = "a path needs at least 2 points"
		return _err(message)
	var style = _dget(req, "style", "path_blended")
	if typeof(style) != TYPE_STRING:
		return _err("style must be a string; see list_path_styles")
	style = _resolve_style(style, "res://textures/paths/", _path_styles(g))
	if not _path_styles(g).has(style):
		return _err("%s is not a path style; see list_path_styles" % style)
	var width = _num_param(req, "width", _oget(tool_node, "start_size"))
	if not width[0]:
		return _err(width[1])
	if width[1] < MIN_PATH_WIDTH or width[1] > MAX_PATH_WIDTH:
		return _err("width must be from %s to %d" % [MIN_PATH_WIDTH, MAX_PATH_WIDTH])
	var roughness = _num_param(req, "roughness", _oget(tool_node, "roughness"))
	if not roughness[0]:
		return _err(roughness[1])
	if roughness[1] < 0 or roughness[1] > MAX_ROUGHNESS:
		return _err("roughness must be from 0 to %s" % MAX_ROUGHNESS)
	var straight = _bool_param(req, "straight", false)
	if not straight[0]:
		return _err(straight[1])

	var over = _bool_param(req, "over_symbols", false)
	if not over[0]:
		return _err(over[1])
	var path_layer = _path_layer_param(req)
	if not path_layer[0]:
		return _err(path_layer[1])
	if path_layer[1] != null and over[1]:
		return _err("pass layer or over_symbols, not both")
	var color = _oget(tool_node, "color")
	if req.has("color") and _dget(req, "color", null) != null:
		var got_color = _hex_color(_dget(req, "color", null))
		if not got_color[0]:
			return _err(got_color[1])
		color = got_color[1]
	var as_array = []
	for point in got[1]:
		as_array.append(point)
	var record = {
		"position": Vector2(0, 0),
		"points": var2str(as_array),
		"color": color,
		"style": style,
		"width": width[1],
		"roughness": roughness[1],
		"noise_seed": randi() % 1000000,
		"z_index": PATH_OVER_SYMBOLS if over[1] else (_path_layer_z(path_layer[1]) if path_layer[1] != null else 0),
		"straight": straight[1],
	}
	var before = layer.get_child_count()
	tool_node.load_path(record)
	if layer.get_child_count() != before + 1:
		return _err("Wonderdraft did not add the path")
	var node = layer.get_child(before)

	node.set_meta("draw_in_front", over[1])
	history.record_path_v2(node)
	_mark_modified(g)
	var drawn = {"points": got[1].size(), "style": style, "width": width[1]}
	if path_layer[1] != null:
		drawn["layer"] = path_layer[1]
		drawn["layer_eyes"] = _layers_refresh()
	return _ok(drawn)

# Paths on the map: points (map pixels), color, roughness, straight.
func _cmd_list_paths(canvas, req):
	if not canvas.has_node("Paths"):
		return _err("Wonderdraft changed: no Paths layer under the canvas")
	var items = []
	for node in canvas.get_node("Paths").get_children():
		if not _has_property(node, "points") or not _has_property(node, "roughness"):
			continue
		var points = []
		var at = _item_offset(node)
		for point in _oget(node, "points"):
			points.append([point.x + at.x, point.y + at.y])
		items.append({
			"points": points,
			"color": _enc(_oget(node, "color"), 1, false),
			"roughness": _oget(node, "roughness"),
			"straight": _oget(node, "straight") == true,
			"over_symbols": node.z_index >= PATH_OVER_SYMBOLS if node is Node2D else false,
			"layer": _path_z_layer(node.z_index) if node is Node2D else null,
		})
		# Width and style from its own save data (the UAT found width missing).
		var data = node.save() if node.has_method("save") else null
		if typeof(data) == TYPE_DICTIONARY:
			for key in ["width", "style"]:
				if data.has(key) and (typeof(data[key]) == TYPE_REAL or typeof(data[key]) == TYPE_INT or typeof(data[key]) == TYPE_STRING):
					items[items.size() - 1][key] = data[key]
	var page = _page(items, req, 50)
	return _ok({"paths": page[0], "total": items.size(), "truncated": page[1]})

const WIZARD_PATH = "/root/Editor/VBoxContainer/HBoxContainer/Contextual_Panel/HBoxContainer/Panel_V/Wizard_Panel"
const MAX_SEED = 999999

func _cmd_generate_land(g, req):
	if not has_node(WIZARD_PATH):
		return _err("Wonderdraft changed: no Wizard panel at %s" % WIZARD_PATH)
	var wizard = get_node(WIZARD_PATH)
	var parts = ["Pattern_Options", "Roughness_Slider/Slider", "Detail_Slider/Slider",
		"Water_Level_Slider/Slider", "Seed_Box/Align/Seed_CheckBox", "Seed_Box/Align/Seed_SpinBox", "Generate_Button"]
	for part in parts:
		if not wizard.has_node(part):
			return _err("Wonderdraft changed: the Wizard panel has no %s" % part)
	var options = wizard.get_node("Pattern_Options")
	var names = []
	for i in range(options.get_item_count()):
		names.append(options.get_item_text(i))
	var pattern = _dget(req, "pattern", null)
	var index = -1
	if typeof(pattern) == TYPE_STRING:
		for i in range(names.size()):
			if names[i].to_lower() == pattern.to_lower():
				index = i
	if index < 0:
		return _err("pattern must be one of: %s" % PoolStringArray(names).join(", "))
	var values = {}
	var sliders = {"roughness": "Roughness_Slider/Slider", "detail": "Detail_Slider/Slider", "water_level": "Water_Level_Slider/Slider"}
	for key in sliders.keys():
		var slider = wizard.get_node(sliders[key])
		var got = _num_param(req, key, slider.value)
		if not got[0]:
			return _err(got[1])
		if got[1] < slider.min_value or got[1] > slider.max_value:
			return _err("%s must be from %s to %s" % [key, slider.min_value, slider.max_value])
		values[key] = got[1]
	if values["detail"] != floor(values["detail"]):
		return _err("detail must be a whole number")
	var seed_value = randi() % (MAX_SEED + 1)
	if req.has("seed") and _dget(req, "seed", null) != null:
		var got_seed = _num_param(req, "seed", 0)
		if not got_seed[0]:
			return _err(got_seed[1])
		if got_seed[1] != floor(got_seed[1]) or got_seed[1] < 0 or got_seed[1] > MAX_SEED:
			return _err("seed must be a whole number from 0 to %d" % MAX_SEED)
		seed_value = int(got_seed[1])
	var noise = _noise_params(req, values["detail"])
	if not noise[0]:
		return _err(noise[1])
	noise = noise[1]
	var landmass_node = get_node(CANVAS_PATH + "/Landmass") if has_node(CANVAS_PATH + "/Landmass") else null
	var mode = null
	if not noise.empty():
		if landmass_node == null:
			return _err("Wonderdraft changed: no Landmass beside the canvas")
		var missing = _missing(landmass_node, ["generate", "record_mask"], [])
		if missing == "":
			missing = _missing(wizard, ["get_density"], [])
		if missing != "":
			return _err(missing)
		mode = _pattern_mode(wizard, index, names[index])
		if mode == null:
			return _err("Wonderdraft changed: the Wizard's pattern %s has no generator mode" % names[index])
	var seed_check = wizard.get_node("Seed_Box/Align/Seed_CheckBox")
	var seed_box = wizard.get_node("Seed_Box/Align/Seed_SpinBox")
	if landmass_node != null and _has_property(landmass_node, "old_water_level") and _has_property(landmass_node, "water_level"):
		# As set_sea_level: an undone level change leaves old_water_level stale.
		landmass_node.set("old_water_level", _oget(landmass_node, "water_level"))
	if not noise.empty():
		options.select(index)
		for key in sliders.keys():
			wizard.get_node(sliders[key]).value = values[key]
		if landmass_node.has_method("record_water_level") and _has_property(landmass_node, "old_water_level"):
			if _oget(landmass_node, "old_water_level") != _oget(landmass_node, "water_level"):
				landmass_node.record_water_level()
		return _generate_direct(g, wizard, landmass_node, mode, seed_value, noise, names[index], sliders)
	if _wizard_restore.empty():
		_wizard_restore = {"check": seed_check.get_instance_id(), "box": seed_box.get_instance_id(), "pressed": seed_check.pressed,
			"seed": seed_box.value, "frames": 2}
	options.select(index)
	for key in sliders.keys():
		wizard.get_node(sliders[key]).value = values[key]

	var landmass = get_node(CANVAS_PATH + "/Landmass") if has_node(CANVAS_PATH + "/Landmass") else null
	if landmass != null and landmass.has_method("record_water_level") and _has_property(landmass, "old_water_level"):
		if _oget(landmass, "old_water_level") != _oget(landmass, "water_level"):
			landmass.record_water_level()
	seed_check.pressed = true
	seed_box.value = seed_value
	wizard.get_node("Generate_Button").emit_signal("pressed")

	return _ok({"pattern": names[index], "seed": seed_value,
		"roughness": wizard.get_node(sliders["roughness"]).value,
		"detail": int(wizard.get_node(sliders["detail"]).value),
		"water_level": wizard.get_node(sliders["water_level"]).value,
		"generating": _busy(g) == "generating"})

var _wizard_restore = {}

func _restore_wizard():
	if _wizard_restore.empty():
		return
	if _wizard_restore["frames"] > 0:
		_wizard_restore["frames"] -= 1
		return
	if has_node(GLOBAL_PATH) and _oget(get_node(GLOBAL_PATH), "is_generating") == true:
		return
	var saved = _wizard_restore
	_wizard_restore = {}
	# By instance id: a new map rebuilds the panel, and its old controls are
	# freed then (instance_from_id gives null, never a freed object).
	var check = instance_from_id(saved["check"])
	var box = instance_from_id(saved["box"])
	if check == null or box == null or not (check is BaseButton) or not (box is Range):
		return
	# Switched off, Wonderdraft shows the last seed it used, so the box keeps
	# ours; switched on, it is the user's own seed and comes back.
	if saved["pressed"]:
		box.value = saved["seed"]
	check.pressed = saved["pressed"]

const OCTAVES_RANGE = [1, 10]
const PERSISTENCE_RANGE = [0.1, 0.9]

# [true, {octaves, persistence}] (empty when neither is given), or [false, why].
func _noise_params(req, detail):
	var out = {}
	var given_octaves = req.has("octaves") and _dget(req, "octaves", null) != null
	var given_persistence = req.has("persistence") and _dget(req, "persistence", null) != null
	if not given_octaves and not given_persistence:
		return [true, out]
	out["octaves"] = int(detail) + 3
	out["persistence"] = 0.5
	if given_octaves:
		var got = _num_param(req, "octaves", 0)
		if not got[0]:
			return [false, got[1]]
		if got[1] != floor(got[1]) or got[1] < OCTAVES_RANGE[0] or got[1] > OCTAVES_RANGE[1]:
			return [false, "octaves must be a whole number from %d to %d" % OCTAVES_RANGE]
		if req.has("detail") and _dget(req, "detail", null) != null and int(got[1]) != int(detail) + 3:
			return [false, "give detail or octaves, not both (octaves = detail + 3)"]
		out["octaves"] = int(got[1])
	if given_persistence:
		var got_p = _num_param(req, "persistence", 0.5)
		if not got_p[0]:
			return [false, got_p[1]]
		if got_p[1] < PERSISTENCE_RANGE[0] or got_p[1] > PERSISTENCE_RANGE[1]:
			return [false, "persistence must be from %s to %s" % PERSISTENCE_RANGE]
		out["persistence"] = got_p[1]
	return [true, out]

func _pattern_mode(wizard, index, name):
	var enums = _oget(wizard, "pattern_enums")
	if typeof(enums) == TYPE_ARRAY and index < enums.size() and typeof(enums[index]) == TYPE_INT:
		return enums[index]
	var constant = "GENERATE_MODE_" + name.to_upper()
	if ClassDB.class_get_integer_constant_list("Image").has(constant):
		return ClassDB.class_get_integer_constant("Image", constant)
	return null

var _generate_thread = null
var _generate_started = 0
var _generate_run_id = 0
# Worker threads the watchdog let go, by "<kind>:<run>": joined when (if)
# they report back, their late result dropped.
var _abandoned_threads = {}
# How long a worker thread may run before _busy lets it go. The stock-Godot
# fixture shortens it with the project setting THREAD_EXPIRE_SETTING.
const THREAD_EXPIRE_MS = 300000
const THREAD_EXPIRE_SETTING = "worldmap_mcp/thread_expire_ms"

func _thread_expire_ms():
	if ProjectSettings.has_setting(THREAD_EXPIRE_SETTING):
		return int(ProjectSettings.get_setting(THREAD_EXPIRE_SETTING))
	return THREAD_EXPIRE_MS

func _abandon_generate(g):
	_abandoned_threads["generate:%d" % _generate_run_id] = _generate_thread
	_generate_thread = null
	if g != null:
		g.set("is_generating", false)
	_log("generate_land: the generator thread ran past %d ms; no longer waiting for it" % _thread_expire_ms())

func _abandon_coast():
	_abandoned_threads["coast:%d" % _coast_run_id] = _coast_thread
	_coast_thread = null
	_coast_result = {"error": "tracing the coast took too long; try again"}
	_log("coast_polygons: the tracing thread ran past %d ms; no longer waiting for it" % _thread_expire_ms())

# True (and the thread joined) when `key` names a thread the watchdog let go.
func _join_abandoned(key):
	if not _abandoned_threads.has(key):
		return false
	_abandoned_threads[key].wait_to_finish()
	_abandoned_threads.erase(key)
	return true

func _generate_direct(g, wizard, landmass, mode, seed_value, noise, pattern_name, sliders):
	if _generate_thread != null:
		return _err("Wonderdraft is generating; try again when it finishes")
	var density = wizard.get_density()
	g.set("is_generating", true)
	_generate_thread = Thread.new()
	_generate_run_id += 1
	_generate_started = OS.get_ticks_msec()
	var args = [landmass, density, noise["octaves"], noise["persistence"], mode, seed_value, _generate_run_id]
	if _generate_thread.start(self, "_generate_run", args) != OK:
		_generate_thread = null
		g.set("is_generating", false)
		return _err("could not start the generator")
	return _ok({"pattern": pattern_name, "seed": seed_value,
		"roughness": wizard.get_node(sliders["roughness"]).value,
		"water_level": wizard.get_node(sliders["water_level"]).value,
		"octaves": noise["octaves"], "persistence": noise["persistence"],
		"generating": true})

func _generate_run(args):
	_generate_work(args)
	call_deferred("_generate_done", args[0], args[6])

func _generate_work(args):
	args[0].generate(args[1], args[2], args[3], args[4], args[5])

func _generate_done(landmass, run):
	if _join_abandoned("generate:%d" % run):
		# Let go by the watchdog, but the land did change: record it.
		landmass.record_mask()
		return
	if _generate_thread != null:
		_generate_thread.wait_to_finish()
		_generate_thread = null
	landmass.record_mask()
	var g = get_node(GLOBAL_PATH) if has_node(GLOBAL_PATH) else null
	if g != null:
		g.set("is_generating", false)
		_mark_modified(g)

const MAX_RIVER_POINTS = 200
const INPUT_FRAMES = 3
const MAP_CONTAINER_PATH = "/root/Editor/VBoxContainer/HBoxContainer/Map_Container"

var _inject_last = null
# Frames a lazy queue waits first: a tool button's side panel can resize
# the view over several frames (3 were not enough for Move Windrose).
const PANEL_SETTLE_FRAMES = 12

func _inject(kind, screen, button, mask):
	var event = null
	if kind == "move":
		event = InputEventMouseMotion.new()
		event.button_mask = mask
		var from = _inject_last if typeof(_inject_last) == TYPE_VECTOR2 else get_viewport().get_mouse_position()
		event.relative = screen - from
		event.speed = event.relative * 60.0
	else:
		event = InputEventMouseButton.new()
		event.button_index = button
		event.pressed = kind == "press" or kind == "dpress"
		event.doubleclick = kind == "dpress"
	event.position = screen
	event.global_position = screen
	_inject_last = screen
	Input.parse_input_event(event)

const RIVER_OPTIONS = {"width": "Size_Spin_Slider/SpinBox", "roughness": "Roughness_Spin_Slider/SpinBox",
	"meander": "Meander_Distance_Spin_Slider/SpinBox", "fade_in": "Fade_In_CheckButton"}
const RIVER_MIN_SQUARE = 16.0

const MOUSE_SLACK = 2.0

const EDGE_SCROLL_WIDTH = 64

# The part of the map view queued input may use: all of it, or with edge
# scrolling on, all but the edge band.
func _input_area(container):
	var area = container.get_global_rect()
	if _has_property(container, "edge_scrolling") and _oget(container, "edge_scrolling") == true:
		area = area.grow(-(EDGE_SCROLL_WIDTH + 2))
	return area

func _edge_note(container):
	if _has_property(container, "edge_scrolling") and _oget(container, "edge_scrolling") == true:
		return " (or within 66 px of its edge, where Wonderdraft's edge scrolling would move it)"
	return ""

func _cmd_carve_river(g, canvas, req):
	if not canvas.has_node("Rasterizer_Tools/River_Tool") or not has_node(MAP_CONTAINER_PATH):
		return _err("Wonderdraft changed: no Rasterizer_Tools/River_Tool or Map_Container")
	var river = canvas.get_node("Rasterizer_Tools/River_Tool")
	var missing = _missing(river, ["cancel"], [])
	if missing == "":
		missing = _missing(canvas, ["on_carve_river", "unset_tool", "set_tool"], ["current_tool", "history"])
	if missing == "":
		missing = _missing(g, ["set_modified"], ["map_width", "map_height", "is_modified"])
	if missing != "":
		return _err(missing)
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not _has_property(history, "records") or not _has_property(history, "undone_count"):
		return _err("Wonderdraft changed: the canvas history has no records or undone_count")
	if _dget(req, "width", null) != null and _dget(req, "widths", null) != null:
		return _err("pass width or widths, not both")

	var width_range = _river_width(canvas)
	var low = 2.0 if width_range == null else width_range["min"]
	var high = 16.0 if width_range == null else width_range["max"]
	var one_width = _dget(req, "width", null)
	if one_width != null and (typeof(one_width) == TYPE_INT or typeof(one_width) == TYPE_REAL) and (one_width < low or one_width > high):
		return _err("width must be from %s to %s (the river tool's range here)" % [low, high])

	var river_options = []
	var river_panel_path = PANELS_PATH + "/River_Panel"
	for key in RIVER_OPTIONS.keys():
		var given = _dget(req, key, null)
		if given == null:
			continue
		var path = RIVER_OPTIONS[key]
		if not has_node(river_panel_path + "/" + path):
			return _err("Wonderdraft changed: no %s in the River panel" % path)
		var control = get_node(river_panel_path + "/" + path)
		if control is Range:
			if (typeof(given) != TYPE_INT and typeof(given) != TYPE_REAL) or given < control.min_value or given > control.max_value:
				return _err("%s must be from %s to %s" % [key, control.min_value, control.max_value])

			if key == "roughness" and float(given) != floor(float(given)):
				return _err("roughness must be a whole number from %s to %s" % [control.min_value, control.max_value])
		elif typeof(given) != TYPE_BOOL:
			return _err("%s must be true or false" % key)
		river_options.append([control, path, given])
	var got = _outline_param(g, req, 2, MAX_RIVER_POINTS)
	if not got[0]:
		var message = got[1]
		if message.begins_with("need"):
			message = "a river needs at least 2 points"
		return _err(message)

	var kept = [got[1][0]]
	for i in range(1, got[1].size()):
		if got[1][i].distance_squared_to(kept[kept.size() - 1]) >= RIVER_MIN_SQUARE:
			kept.append(got[1][i])
	if kept.size() < 2:
		return _err("a river needs at least 2 points 4 px or more apart")

	var widths = null
	if req.has("widths") and _dget(req, "widths", null) != null:
		var raw_widths = _dget(req, "widths", null)
		if typeof(raw_widths) != TYPE_ARRAY or raw_widths.size() != got[1].size():
			return _err("widths must be a list with one width per point (%d)" % got[1].size())
		if not _has_property(river, "end_size") or not river.has_method("set_size"):
			return _err("Wonderdraft changed: the river tool has no end_size or set_size")
		widths = [float(raw_widths[0])]
		var last_kept = got[1][0]
		for i in range(raw_widths.size()):
			var w = raw_widths[i]
			if (typeof(w) != TYPE_INT and typeof(w) != TYPE_REAL) or w < low or w > high:
				return _err("each width must be from %s to %s (the river tool's range here)" % [low, high])
			if i > 0 and got[1][i].distance_squared_to(last_kept) >= RIVER_MIN_SQUARE:
				widths.append(float(w))
				last_kept = got[1][i]

	var meander_seed = null
	if req.has("seed") and _dget(req, "seed", null) != null:
		var got_seed = _num_param(req, "seed", 0)
		if not got_seed[0] or got_seed[1] != floor(got_seed[1]) or got_seed[1] < 0 or got_seed[1] > MAX_LAKE_SEED:
			return _err("seed must be a whole number from 0 to %d" % MAX_LAKE_SEED)
		if not river.has_method("next_noise") or not _has_property(river, "noise_seeds") or not _has_property(river, "noise_index"):
			return _err("Wonderdraft changed: the river tool has no next_noise, noise_seeds or noise_index")
		meander_seed = int(got_seed[1])
	var container = get_node(MAP_CONTAINER_PATH)
	var area = _input_area(container)
	var transform = canvas.get_viewport().canvas_transform
	var screens = []
	for point in kept:
		var screen = container.rect_global_position + transform.xform(point)
		if not area.has_point(screen):
			return _err("(%s, %s) is outside the current view%s; frame the river with set_view first" % [point.x, point.y, _edge_note(container)])
		# Map points, converted as each event fires (see _input_queue_for).
		screens.append({"map": point})
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var held = _lasso_held(canvas)
	if held != "":
		return _err(held)
	var steps = history.records.size() - int(_oget(history, "undone_count"))
	var previous_tool = _oget(canvas, "current_tool")
	canvas.on_carve_river()
	river.cancel()
	for option in river_options:
		var problem = _apply_option(option[0], option[1], option[2])
		if problem != "":
			_reselect(canvas, previous_tool)
			return _err(problem)
	var river_vars = {}
	if widths != null:
		river_vars["end_size"] = _oget(river, "end_size")
	_input_queue = [["wait", null, 0, 0, PANEL_SETTLE_FRAMES], ["move", screens[0], 0, 0, INPUT_FRAMES]]
	for i in range(screens.size()):
		var screen = screens[i]
		if widths != null:
			# Before the mouse moves on, so the tool draws the segment at it.
			_input_queue.append(["call", null, [river, "set_size", [widths[i]]], 0, 0])
		_input_queue.append(["move", screen, 0, 0, INPUT_FRAMES])
		_input_queue.append(["press", screen, BUTTON_LEFT, 0, INPUT_FRAMES])
		_input_queue.append(["release", screen, BUTTON_LEFT, 0, INPUT_FRAMES])
		if i == 0 and meander_seed != null:
			var seeds = []
			for k in range(10):
				seeds.append((meander_seed + k * 7919) % (MAX_LAKE_SEED + 1))
			_input_queue.append(["call", null, [river, "set", ["noise_seeds", seeds]], 0, 0])
			_input_queue.append(["call", null, [river, "set", ["noise_index", seeds.size() - 1]], 0, 0])
			# next_noise wraps the index to 0 and remakes the noise from it.
			_input_queue.append(["call", null, [river, "next_noise", []], 0, 0])
	var last = screens[screens.size() - 1]
	_input_queue.append(["press", last, BUTTON_RIGHT, 0, INPUT_FRAMES])
	_input_queue.append(["release", last, BUTTON_RIGHT, 0, INPUT_FRAMES])
	_input_queue.append(["finish", last, 0, 0, 0])
	_input_wait = 0
	_input_after = {"canvas": canvas, "tool": river, "previous": previous_tool, "steps": steps,
		"history": history, "global": g, "lazy": true}
	if not river_vars.empty():
		_input_after["vars"] = river_vars
	_input_started(_input_after)
	var out = {"points": screens.size(), "carving": true, "steps_before": steps}
	if widths != null:
		out["widths"] = widths
	if meander_seed != null:
		out["seed"] = meander_seed
	return _ok(out)

# The newest undo record (or null): a new one after the queue means it worked.
func _top_record(history):
	var records = history.records
	var live = records.size() - int(_oget(history, "undone_count"))
	if live <= 0:
		return null
	return records[live - 1]

func _input_started(after):
	_inject_last = null
	after["canvas_id"] = after["canvas"].get_instance_id()
	after["top"] = _top_record(after["history"])
	# Lazy queues (map points) take the view as it is at their first event.
	after["transform"] = null if after.has("lazy") else after["canvas"].get_viewport().canvas_transform
	after["last_screen"] = null
	after["pressed"] = false
	_input_last = {"ok": false, "done": false, "reason": "running"}

func _input_check():
	var after = _input_after
	var canvas = after["canvas"]
	if _oget(canvas, "current_tool") != after["tool"]:
		return "you switched tools in Wonderdraft"
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return "a dialog or menu is open in Wonderdraft"

	var settling = after.has("lazy") and not after.has("press_settled")
	if after.has("lazy") and after["pressed"]:
		after["press_settled"] = true
	if after["transform"] == null or settling:
		after["transform"] = canvas.get_viewport().canvas_transform
	if canvas.get_viewport().canvas_transform != after["transform"]:
		var was = after["transform"]
		var now = canvas.get_viewport().canvas_transform
		return "the view moved (origin %s scale %s to origin %s scale %s)" % [Vector2(round(was.origin.x), round(was.origin.y)), stepify(was.get_scale().x, 0.001), Vector2(round(now.origin.x), round(now.origin.y)), stepify(now.get_scale().x, 0.001)]
	var last = after["last_screen"]
	if last != null:
		var mouse = get_viewport().get_mouse_position()
		if mouse.distance_to(last) > MOUSE_SLACK:
			return "the mouse moved over Wonderdraft (from %s to %s in its window)" % [last.round(), mouse.round()]
	return ""

func _dialog_open():
	return _open_dialog() != ""

func _open_dialog():
	if not has_node("/root/Editor"):
		return ""
	for child in get_node("/root/Editor").get_children():
		if child is Popup and child.visible:
			return str(child.name)
	return ""

func _input_abort(reason):
	var after = _input_after
	_input_queue = []
	_input_after = {}
	_input_cleanup(after)
	var canvas = after["canvas"]
	var same_tool = _oget(canvas, "current_tool") == after["tool"]
	if same_tool:
		# Our tool is still active: finish a press it saw, then drop the
		# half-made stroke or river and put the user's tool back.
		if after["pressed"] and after["last_screen"] != null and reason != "a dialog or menu is open in Wonderdraft":
			_inject("release", after["last_screen"], BUTTON_LEFT, 0)
		# Not for a tool we only borrow (the user's own, the lasso holding a
		# pasted piece, the symbol move tool): its cancel may drop their work.
		if after["tool"].has_method("cancel") and not after.has("no_cancel"):
			after["tool"].cancel()
		_restore_tools(after)
	else:

		_restore_settings(after)
		_forget_panels()
	var top = _top_record(after["history"])
	if int(_oget(after["history"], "undone_count")) == 0 and top != null and top != after["top"]:
		_input_last = {"ok": false, "done": true, "reason": reason + " after Wonderdraft recorded a step; check it with get_history (undo removes it)"}
	else:
		_input_last = {"ok": false, "done": true, "reason": reason + "; nothing was finished, check with get_history"}

# Feed the queued input, one event every few frames, checking first.
func _pump_input():
	if _input_queue.size() == 0:
		return

	if not _input_after.empty() and _input_after.has("canvas_id") and instance_from_id(_input_after["canvas_id"]) == null:
		_input_queue = []
		_input_after = {}
		_forget_panels()
		_input_last = {"ok": false, "done": true, "reason": "the map was replaced (a new or opened map) before the input finished"}
		return
	if _input_wait > 0:
		_input_wait -= 1
		return
	# A lazy queue's opening wait lets a swapped side panel settle before the
	# view is taken.
	if _input_after.has("lazy") and _input_after["transform"] == null and _input_queue[0][0] == "wait":
		_input_wait = _input_queue.pop_front()[4]
		return
	var reason = _input_check()
	if reason != "":
		_input_abort(reason)
		return
	var item = _input_queue.pop_front()
	_input_wait = item[4]
	if item[0] == "finish":
		_input_finish()
	elif item[0] == "wait":
		pass
	elif item[0] == "call":
		# A tool's own method between events (the river's width before a
		# click), checked when the queue was built.
		var spec_call = item[2]
		spec_call[0].callv(spec_call[1], spec_call[2])
	elif item[0] == "require":
		var spec = item[2]
		var value = _oget(spec[0], spec[1])
		var met = false
		if typeof(spec[2]) == TYPE_ARRAY:
			met = spec[2].has(value)
		else:
			met = typeof(value) == typeof(spec[2]) and value == spec[2]
		if not met:
			_input_abort(spec[3])
	else:
		var kind = item[0]
		var mask = item[3]
		var where = item[1]
		if typeof(where) == TYPE_DICTIONARY:
			var container = get_node(MAP_CONTAINER_PATH)
			var origin = container.rect_global_position
			var view = _input_after["canvas"].get_viewport().canvas_transform
			var screen = origin + view.xform(where["map"])

			if not _input_area(container).has_point(screen):
				_input_abort("a point is outside the view now (the view changed)%s" % _edge_note(container))
				return
			# The move since the last event, in today's view: a view shift
			# between events must not count as a drag.
			if _input_after.has("last_map"):
				_inject_last = origin + view.xform(_input_after["last_map"])
			_input_after["last_map"] = where["map"]
			where = screen
		if kind == "callpress":

			mask[0].call(mask[1])
			kind = "press"
			mask = 0
		_inject(kind, where, item[2], mask)
		_input_after["last_screen"] = where
		if (kind == "press" or kind == "dpress") and item[2] == BUTTON_LEFT:
			_input_after["pressed"] = true
		elif item[0] == "release" and item[2] == BUTTON_LEFT:
			_input_after["pressed"] = false

# After the queued clicks: switch the tool off, reselect the user's, and mark
# the map modified if a step was recorded (or cancel a half-made river).
func _input_finish():
	var after = _input_after
	_input_after = {}
	if after.empty():
		return
	_input_cleanup(after)
	var canvas = after["canvas"]
	var history = after["history"]

	var top = _top_record(history)
	var carved = int(_oget(history, "undone_count")) == 0 and top != null and top != after["top"]
	if after.has("generic"):
		# Not every tool records a step (the grid, the view): report, don't judge.
		_restore_tools(after)
		if carved:
			_mark_modified(after["global"])
		_input_last = {"ok": true, "done": true, "reason": "", "recorded": carved}
		return
	if not carved and after["tool"].has_method("cancel"):
		after["tool"].cancel()
	_restore_tools(after)
	if carved:
		_mark_modified(after["global"])
	if carved:
		_input_last = {"ok": true, "done": true, "reason": ""}
	else:
		_input_last = {"ok": false, "done": true, "reason": _no_step_reason(history)}

# Put the brush's size and colour back, and the user's tool: switch ours off
# and reselect theirs, unless theirs was this same tool, which then stays on.
func _restore_tools(after):
	_restore_settings(after)
	var canvas = after["canvas"]
	var previous_tool = after["previous"]
	var theirs = _ui_before["button"] if _ui_before.has("button") else null
	var ours = _ui_before["ours"] if _ui_before.has("ours") else null

	if previous_tool == after["tool"] and (after.has("keep") or theirs == null or theirs == ours):
		_forget_panels()
		return
	_reselect(canvas, previous_tool)

# Put back the size, colour and variables a command set on its tool.
func _restore_settings(after):
	if after.has("size"):
		after["tool"].set_size(after["size"])
	if after.has("color"):
		after["tool"].set("color", after["color"])
	if after.has("vars"):
		for key in after["vars"].keys():
			after["tool"].set(key, after["vars"][key])

const BRUSHES = {
	"land": ["on_paint_landmass", "Landmass/Paint_Landmass"],
	"erase_land": ["on_erase_landmass", "Landmass/Erase_Landmass"],
	"raise": ["on_raise_landmass", "Landmass/Raise_Landmass"],
	"lower": ["on_lower_landmass", "Landmass/Raise_Landmass"],
	"ground": ["on_paint_ground", "Landmass/Paint_Ground"],
	"freshwater": ["on_freshwater_brush", "Landmass/Freshwater_Brush"],
	"erase_freshwater": ["on_erase_freshwater", "Landmass/Erase_Freshwater"],
	"water": ["on_paint_water", "Water_Tools/Paint_Water"],
	"lake": ["on_lake", "Landmass/Lake_Tool"],
}
const COLOR_BRUSHES = ["ground", "water"]
const MAX_STROKE_EVENTS = 1500

const NO_FILL_IN = ["raise", "lower", "freshwater"]
const LAND_SPRITE_LAYERS = 7
# The brush settings a stroke's shape options change, put back after it.
const BRUSH_SHAPE_VARS = {"roughness": ["roughness"], "detail": ["detail"], "seed": ["lake_seeds", "lake_seed_id"], "both": ["lower_mode"]}

const RAISE_ROUGHNESS = [0.1, 2.0]
const LAKE_ROUGHNESS = [0.0, 1.0]
const LAKE_DETAIL = [1, 3]
const MAX_LAKE_SEED = 2147483647

func _brush_shape_params(brush, tool_name, req):
	var out = {}
	var raise_like = tool_name == "raise" or tool_name == "lower"
	for key in ["stamps", "both"]:
		var flag = _dget(req, key, null)
		if flag == null or (typeof(flag) == TYPE_BOOL and not flag):
			continue
		if typeof(flag) != TYPE_BOOL:
			return [false, "%s must be true or false" % key]
		if key == "both" and not raise_like:
			return [false, "both applies only to the raise and lower brushes"]
		if key == "stamps" and tool_name == "lake":
			continue
		out[key] = true
	if req.has("roughness") and _dget(req, "roughness", null) != null:
		if not raise_like and tool_name != "lake":
			return [false, "roughness applies only to the raise, lower and lake brushes"]
		var limits = RAISE_ROUGHNESS if raise_like else LAKE_ROUGHNESS
		var got = _num_param(req, "roughness", 0)
		if not got[0]:
			return [false, got[1]]
		if got[1] < limits[0] or got[1] > limits[1]:
			return [false, "roughness must be from %s to %s for this brush" % [limits[0], limits[1]]]
		if not brush.has_method("set_roughness") or not _has_property(brush, "roughness"):
			return [false, "Wonderdraft changed: the %s brush has no set_roughness or roughness" % tool_name]
		out["roughness"] = got[1]
	for key in ["detail", "seed"]:
		if not req.has(key) or _dget(req, key, null) == null:
			continue
		if tool_name != "lake":
			return [false, "%s applies only to the lake brush" % key]
		var got_n = _num_param(req, key, 0)
		if not got_n[0]:
			return [false, got_n[1]]
		var low = LAKE_DETAIL[0] if key == "detail" else 0
		var high = LAKE_DETAIL[1] if key == "detail" else MAX_LAKE_SEED
		if got_n[1] != floor(got_n[1]) or got_n[1] < low or got_n[1] > high:
			return [false, "%s must be a whole number from %d to %d" % [key, low, high]]
		out[key] = int(got_n[1])
	if tool_name == "lake" and not out.empty():
		var missing = _missing(brush, ["generate"], ["detail", "lake_seeds", "lake_seed_id"])
		if missing != "":
			return [false, missing]
		var seeds = _oget(brush, "lake_seeds")
		var slot = _oget(brush, "lake_seed_id")
		if typeof(seeds) != TYPE_ARRAY or typeof(slot) != TYPE_INT or slot < 0 or slot >= seeds.size():
			return [false, "Wonderdraft changed: the lake brush's lake_seeds or lake_seed_id"]
	return [true, out]

const GROUND_FILTERS = {"ground": 0, "symbols": 1, "trees": 2, "mountains": 4}

const BRUSH_OPACITY = [0.1, 1.0]

func _brush_tips():
	var out = {}
	if not has_node("/root/cache"):
		return out
	var paths = _oget(get_node("/root/cache"), "brush_paths")
	if typeof(paths) != TYPE_ARRAY:
		return out
	for path in paths:
		if typeof(path) == TYPE_STRING:
			out[path.get_file().get_basename()] = path
	return out

func _brush_paint_params(brush, tool_name, req):
	var out = {}
	for key in ["opacity", "brush", "filter"]:
		if not req.has(key) or _dget(req, key, null) == null:
			continue
		if not COLOR_BRUSHES.has(tool_name):
			return [false, "%s applies only to the ground and water brushes" % key]
		if key == "filter" and tool_name != "ground":
			return [false, "filter applies only to the ground brush"]
	if req.has("opacity") and _dget(req, "opacity", null) != null:
		var got = _num_param(req, "opacity", 1.0)
		if not got[0]:
			return [false, got[1]]
		if got[1] < BRUSH_OPACITY[0] or got[1] > BRUSH_OPACITY[1]:
			return [false, "opacity must be from %s to %s" % BRUSH_OPACITY]
		out["opacity"] = got[1]
	if req.has("brush") and _dget(req, "brush", null) != null:
		var tips = _brush_tips()
		var name = _dget(req, "brush", null)
		if tips.empty():
			return [false, "Wonderdraft changed: no brush list (cache.brush_paths)"]
		if typeof(name) != TYPE_STRING or not tips.has(name):
			return [false, "brush must be one of: %s" % PoolStringArray(tips.keys()).join(", ")]
		if not brush.has_method("set_brush") or not _has_property(brush, "brush_file"):
			return [false, "Wonderdraft changed: the %s brush has no set_brush or brush_file" % tool_name]
		out["brush"] = tips[name]
	if req.has("filter") and _dget(req, "filter", null) != null:
		var filter = _dget(req, "filter", null)
		if typeof(filter) != TYPE_ARRAY or filter.size() == 0:
			return [false, "filter must be a list of: %s" % PoolStringArray(GROUND_FILTERS.keys()).join(", ")]
		var layers = 0
		var ground = false
		for item in filter:
			if typeof(item) != TYPE_STRING or not GROUND_FILTERS.has(item):
				return [false, "filter must be a list of: %s" % PoolStringArray(GROUND_FILTERS.keys()).join(", ")]
			if item == "ground":
				ground = true
			else:
				layers = layers | GROUND_FILTERS[item]
		out["filter"] = [ground, layers]
	return [true, out]

func _cmd_brush_stroke(g, canvas, req):
	var tool_name = _dget(req, "tool", null)
	if typeof(tool_name) != TYPE_STRING or not BRUSHES.has(tool_name):
		return _err("tool must be one of: %s" % PoolStringArray(BRUSHES.keys()).join(", "))
	var spec = BRUSHES[tool_name]
	if not canvas.has_node(spec[1]):
		return _err("Wonderdraft changed: no %s under the canvas" % spec[1])
	var brush = canvas.get_node(spec[1])
	var missing = _missing(brush, ["set_size", "paint", "record_history"], ["brush_size", "min_brush_size", "max_brush_size", "painting", "prev_mouse_pos", "pressure"])
	if missing == "":
		missing = _missing(canvas, [spec[0], "unset_tool", "set_tool"], ["current_tool", "history"])
	if missing == "":
		missing = _missing(g, ["set_modified"], ["map_width", "map_height", "is_modified"])
	if missing == "" and (tool_name == "raise" or tool_name == "lower"):
		missing = _missing(brush, [], ["lower_mode", "last_stamp"])
	if missing == "" and COLOR_BRUSHES.has(tool_name):
		missing = _missing(brush, [], ["color", "eraser", "opacity", "velocity", "last_stamp"])
	if missing == "" and tool_name == "ground":
		missing = _missing(brush, [], ["is_painting_ground", "resampled_sprites"])
	if missing != "":
		return _err(missing)
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not _has_property(history, "records") or not _has_property(history, "undone_count"):
		return _err("Wonderdraft changed: the canvas history has no records or undone_count")
	var got = _outline_param(g, req, 1, MAX_PATH_POINTS)
	if not got[0]:
		var message = got[1]
		if message.begins_with("need"):
			message = "a stroke needs at least 1 point"
		return _err(message)
	var size = float(_oget(brush, "brush_size"))
	if req.has("size") and _dget(req, "size", null) != null:
		var got_size = _num_param(req, "size", size)
		if not got_size[0]:
			return _err(got_size[1])
		if got_size[1] < float(_oget(brush, "min_brush_size")) or got_size[1] > float(_oget(brush, "max_brush_size")):
			return _err("size must be from %s to %s for this brush" % [_oget(brush, "min_brush_size"), _oget(brush, "max_brush_size")])
		size = got_size[1]
	var color = null
	if req.has("color") and _dget(req, "color", null) != null:
		if not COLOR_BRUSHES.has(tool_name):
			return _err("color applies only to the %s brushes" % PoolStringArray(COLOR_BRUSHES).join(" and "))
		var got_color = _hex_color(_dget(req, "color", null))
		if not got_color[0]:
			return _err(got_color[1])
		color = got_color[1]
	var shape = _brush_shape_params(brush, tool_name, req)
	if not shape[0]:
		return _err(shape[1])
	shape = shape[1]
	var paint = _brush_paint_params(brush, tool_name, req)
	if not paint[0]:
		return _err(paint[1])
	paint = paint[1]
	var stamps = shape.has("stamps")

	var path = []
	if tool_name == "lake" or stamps:
		for point in got[1]:
			path.append(point)
	else:
		var spacing = max(2.0, size * 0.25)
		path.append(got[1][0])
		for i in range(1, got[1].size()):
			var a = got[1][i - 1]
			var b = got[1][i]
			var count = int(ceil(a.distance_to(b) / spacing))
			for k in range(1, count + 1):
				path.append(a.linear_interpolate(b, float(k) / count))
	var passes = 2 if shape.has("both") else 1
	if path.size() * passes > MAX_STROKE_EVENTS:
		return _err("the stroke is too long for this brush size; split it or use a bigger size")
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var previous_tool = _oget(canvas, "current_tool")
	if previous_tool == brush and _has_property(brush, "brush_pressed") and _oget(brush, "brush_pressed") == true:
		return _err("you are painting with that brush in Wonderdraft; let go first")
	if tool_name == "lake":
		var held = _lasso_held(canvas)
		if held != "":
			return _err(held)
	var top_before = _top_record(history)
	# The brush's own settings, put back after the stroke.
	var saved = {}
	var keys = ["painting", "prev_mouse_pos", "pressure"]
	if tool_name == "raise" or tool_name == "lower":
		keys += ["lower_mode", "last_stamp"]
	if COLOR_BRUSHES.has(tool_name):
		keys += ["color", "eraser", "opacity", "velocity", "last_stamp"]
	if tool_name == "ground":
		keys.append("is_painting_ground")
	for key in shape.keys():
		if BRUSH_SHAPE_VARS.has(key):
			keys += BRUSH_SHAPE_VARS[key]
	for key in keys:
		saved[key] = _oget(brush, key)
	var saved_size = _oget(brush, "brush_size")
	var saved_tip = _oget(brush, "brush_file") if paint.has("brush") else null
	var cursor = _oget(canvas, "cursor") if _has_property(canvas, "cursor") else null

	var cursor_radius = null
	if typeof(cursor) == TYPE_OBJECT and cursor != null and _has_property(cursor, "radius") and cursor.has_method("set_radius"):
		cursor_radius = _oget(cursor, "radius")

	var cursor_layer = null
	if COLOR_BRUSHES.has(tool_name) and typeof(cursor) == TYPE_OBJECT and cursor != null and _has_property(cursor, "layer"):
		cursor_layer = _oget(cursor, "layer")
		cursor.set("layer", 0)
	var cursor_saved = null
	if tool_name == "lake" and previous_tool != brush and typeof(cursor) == TYPE_OBJECT and cursor != null:

		cursor_saved = {"mode": _oget(cursor, "mode")}
		var cursor_sprite = _oget(cursor, "sprite") if _has_property(cursor, "sprite") else null
		if typeof(cursor_sprite) == TYPE_OBJECT and cursor_sprite != null:
			cursor_saved["sprite"] = cursor_sprite
			for key in ["texture", "centered", "position", "scale", "offset"]:
				cursor_saved[key] = _oget(cursor_sprite, key)
	var switched = false
	if tool_name == "lake" and previous_tool != brush:
		canvas.call(spec[0])
		switched = true
	brush.set_size(size)
	brush.set("pressure", 1.0)
	if tool_name == "raise" or tool_name == "lower":
		brush.set("lower_mode", tool_name == "lower")
	if paint.has("brush"):
		brush.set_brush(paint["brush"])
		brush.set_size(size)
	if COLOR_BRUSHES.has(tool_name):
		brush.set("eraser", false)
		brush.set("opacity", paint["opacity"] if paint.has("opacity") else 1.0)
		brush.set("velocity", 1.0)
		if color != null:
			brush.set("color", color)
	var filter = paint["filter"] if paint.has("filter") else [true, LAND_SPRITE_LAYERS]
	if tool_name == "ground":
		brush.set("is_painting_ground", filter[0])
	if shape.has("roughness"):
		brush.set_roughness(shape["roughness"])
	if shape.has("detail"):
		brush.set("detail", shape["detail"])
	# Map pixels to the brush's own coordinates (the same on today's maps).
	var to_brush = brush.get_global_transform().affine_inverse() * canvas.get_global_transform()
	for pass_index in range(passes):
		if pass_index == 1:
			# The second pass of `both`: the same stamps the other way (raise
			# then lower), all in the one undo record.
			brush.set("lower_mode", not (tool_name == "lower"))
		var last = null
		var lake_index = 0
		for point in path:
			var local = to_brush.xform(point)
			if _has_property(brush, "last_stamp"):
				brush.set("last_stamp", 0)
			if tool_name == "lake" and (shape.has("seed") or shape.has("detail") or shape.has("roughness")):

				if shape.has("seed"):
					var seeds = []
					for s in _oget(brush, "lake_seeds"):
						seeds.append(s)
					seeds[int(_oget(brush, "lake_seed_id"))] = shape["seed"] + lake_index
					brush.set("lake_seeds", seeds)
				brush.generate()
				lake_index += 1
			if tool_name == "lake" or stamps or NO_FILL_IN.has(tool_name) or last == null:
				brush.set("painting", false)
			else:
				brush.set("painting", true)
				brush.set("prev_mouse_pos", last)
			brush.paint(local)
			last = local
	var recolored = 0
	if tool_name == "ground" and filter[0]:
		recolored = _resample_under_stroke(g, canvas, brush, path, size * 0.5, filter[1])
	elif tool_name == "ground":
		recolored = _color_under_stroke(g, canvas, brush, path, size * 0.5, filter[1])
	brush.record_history()
	# Put the brush back as it was.
	if saved_tip != null:
		brush.set("brush_file", saved_tip)
	brush.set_size(saved_size)
	if cursor_layer != null:
		cursor.set("layer", cursor_layer)
	for key in saved.keys():
		brush.set(key, saved[key])
	if tool_name == "lake" and (shape.has("seed") or shape.has("detail") or shape.has("roughness")):
		# The user's own lake shape back on the brush (and its cursor).
		brush.generate()
	if switched:
		if cursor_saved != null:
			if cursor.has_method("set_mode"):
				cursor.set_mode(cursor_saved["mode"])
			if cursor_saved.has("sprite"):
				for key in ["texture", "centered", "position", "scale", "offset"]:
					cursor_saved["sprite"].set(key, cursor_saved[key])
		canvas.unset_tool()
		if typeof(previous_tool) == TYPE_OBJECT and previous_tool != null:
			canvas.set_tool(previous_tool)
	if cursor_radius != null:
		cursor.set_radius(cursor_radius)
	var top = _top_record(history)
	var recorded = int(_oget(history, "undone_count")) == 0 and top != null and top != top_before
	_mark_modified(g)
	var out = {"tool": tool_name, "points": got[1].size(), "events": path.size() * passes, "size": size,
		"done": true, "recorded": recorded}
	for key in shape.keys():
		out[key] = shape[key]
	if paint.has("opacity"):
		out["opacity"] = paint["opacity"]
	if paint.has("brush"):
		out["brush"] = _dget(req, "brush", "")
	if tool_name == "ground":
		out["symbols_recolored"] = recolored
	if not recorded:
		if tool_name == "ground" and not filter[0] and recolored == 0:
			out["reason"] = "no symbols that take the ground's colour were under the stroke"
		else:
			out["reason"] = _no_step_reason(history)
	return _ok(out)

func _resample_under_stroke(g, canvas, brush, path, radius, layers):
	var count = 0
	for sprite in _sampling_sprites_near(g, canvas, brush, path, radius, layers):
		var resampled = _oget(brush, "resampled_sprites")
		var id = _oget(sprite, "id")
		if not resampled.has(id):
			resampled[id] = [_oget(sprite, "sample"), null]
		resampled[id][1] = sprite.resample()
		count += 1
	return count

func _color_under_stroke(g, canvas, brush, path, radius, layers):
	var count = 0
	var color = _oget(brush, "color")
	var opacity = float(_oget(brush, "opacity"))
	for sprite in _sampling_sprites_near(g, canvas, brush, path, radius, layers):
		if not sprite.has_method("set_sample"):
			continue
		var resampled = _oget(brush, "resampled_sprites")
		var id = _oget(sprite, "id")
		var sample = _oget(sprite, "sample")
		if not resampled.has(id):
			resampled[id] = [sample, null]
		var blended = sample.linear_interpolate(color, opacity * opacity)
		sprite.set_sample(blended)
		resampled[id][1] = blended
		count += 1
	return count

# The symbols that take the ground's colour (sample set), visible and not
# locked, of the given type bits, within the brush's reach of a point.
func _sampling_sprites_near(g, canvas, brush, path, radius, layers):
	var out = []
	if not canvas.has_node("Sprites") or typeof(_oget(brush, "resampled_sprites")) != TYPE_DICTIONARY:
		return out
	for sprite in canvas.get_node("Sprites").get_children():
		if not (sprite is Node2D) or not sprite.is_visible_in_tree() or not sprite.has_method("resample"):
			continue
		if not _has_property(sprite, "sample") or not _has_property(sprite, "layer") or not _has_property(sprite, "id") or not _has_property(sprite, "radius"):
			continue
		var sample = _oget(sprite, "sample")
		var layer = _oget(sprite, "layer")
		var sprite_radius = _oget(sprite, "radius")
		if sample == null or typeof(layer) != TYPE_INT or (layer & layers) == 0:
			continue
		if typeof(sprite_radius) != TYPE_INT and typeof(sprite_radius) != TYPE_REAL:
			continue
		if g.has_method("is_object_locked") and g.is_object_locked(sprite):
			continue
		var reach = float(sprite_radius) * sprite.scale.x + radius
		var hit = false
		for point in path:
			if point.distance_squared_to(sprite.position) < reach * reach:
				hit = true
				break
		if hit:
			out.append(sprite)
	return out

func _no_step_reason(history):
	if _has_property(history, "max_undos") and int(_oget(history, "max_undos")) == 0:
		return "Wonderdraft's undo limit is 0 (Preferences), so it records no undo steps; the change was made"
	return "Wonderdraft recorded no undo step"

func _lasso_held(canvas):
	if not canvas.has_node("Landmass/Landmass_Lasso"):
		return ""
	var lasso = canvas.get_node("Landmass/Landmass_Lasso")
	if _oget(canvas, "current_tool") != lasso:
		return ""
	if _has_property(lasso, "clipping") and _oget(lasso, "clipping") != null:
		return "a piece of land is lifted or pasted with the land lasso in Wonderdraft; confirm or cancel it first"
	if _has_property(lasso, "is_pasted") and _oget(lasso, "is_pasted") == true:
		return "a piece of land is pasted with the land lasso in Wonderdraft; confirm or cancel it first"
	if _has_property(lasso, "points") and _oget(lasso, "points").size() > 0:
		return "an outline is being drawn with the land lasso in Wonderdraft; finish or clear it first"
	return ""

const TOOLS_CONTAINER_PATH = "/root/Editor/VBoxContainer/HBoxContainer/Tools_Panel/Tools_Sort/Tools_Scroll/Tools_Container"
const INPUT_TOOLS = {
	"territory": "Territories_Tools/Territory Button",
	"edit_territory": "Territories_Tools/Edit Territory Button",
	"windrose": "Water_Tools/Windrose Tool Button",
	"move_windrose": "Water_Tools/Move Windrose Button",
	"lake": "Water_Tools/Lake Tool Button",
	"box": "Label_Tools/Box Button",
	"move_label": "Label_Tools/Move Label Button",
	"move_path": "Paths_Tools/Move Paths Button",
	"move_symbol": "Symbol_Tools/Symbol Move Button",
	"erase_symbol": "Symbol_Tools/Symbol Eraser Button",
	"trace": "Overlay_Tools/Trace Button",
	"grid": "Overlay_Tools/Grid Button",
	"frame": "Overlay_Tools/Frame Button",
	"scale": "Overlay_Tools/Scale Creator Button",
	"measure": "Overlay_Tools/Measuring Tool Button",
	"water_appearance": "Water_Tools/Water Appearance Button",
	"river": "Water_Tools/River Tool Button",
	"freshwater": "Water_Tools/Freshwater Brush Button",
	"water_color": "Water_Tools/Water Color Brush",
	"wizard": "Land_Tools/Wizard Button",
	"land_brush": "Land_Tools/Paint Button",
	"lasso": "Land_Tools/Lasso Button",
	"ground_brush": "Land_Tools/Ground Button",
	"path": "Paths_Tools/Draw Paths Button",
	"symbol": "Symbol_Tools/Symbol Tool Button",
	"tree": "Symbol_Tools/Tree Tool Button",
	"mountain": "Symbol_Tools/Mountain Tool Button",
	"label": "Label_Tools/Label Button",
}
const INPUT_ACTIONS = ["move", "click", "right_click", "double_click", "press", "release", "drag_to", "wait"]
const MAX_INPUT_STEPS = 400

func _cmd_tool_input(g, canvas, req):
	var tool_name = _dget(req, "tool", null)
	if typeof(tool_name) != TYPE_STRING or (tool_name != "current" and not INPUT_TOOLS.has(tool_name)):
		return _err("tool must be current or one of: %s" % PoolStringArray(INPUT_TOOLS.keys()).join(", "))
	# "current": the tool already selected gets the events, no button pressed
	# (pressing again may reset it, e.g. a pasted lasso piece).
	var tool_button = null
	if tool_name != "current":
		var button_path = TOOLS_CONTAINER_PATH + "/" + INPUT_TOOLS[tool_name]
		if not has_node(MAP_CONTAINER_PATH) or not has_node(button_path):
			return _err("Wonderdraft changed: no Map_Container or no toolbar button %s" % INPUT_TOOLS[tool_name])
		tool_button = get_node(button_path)
		if not (tool_button is BaseButton):
			return _err("Wonderdraft changed: %s is not a button" % INPUT_TOOLS[tool_name])
	elif not has_node(MAP_CONTAINER_PATH):
		return _err("Wonderdraft changed: no Map_Container")
	var missing = _missing(canvas, ["unset_tool", "set_tool"], ["current_tool", "history"])
	if missing == "":
		missing = _missing(g, ["set_modified"], ["is_modified"])
	if missing != "":
		return _err(missing)
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not _has_property(history, "records") or not _has_property(history, "undone_count"):
		return _err("Wonderdraft changed: the canvas history has no records or undone_count")
	var keep = _bool_param(req, "keep_tool", false)
	if not keep[0]:
		return _err(keep[1])
	var steps = _dget(req, "steps", null)
	if typeof(steps) != TYPE_ARRAY or steps.size() == 0:
		return _err("steps must be a non-empty list of {action, x, y}")
	if steps.size() > MAX_INPUT_STEPS:
		return _err("at most %d steps per call" % MAX_INPUT_STEPS)
	var built = _input_queue_for(canvas, steps, null)
	if not built[0]:
		return _err(built[1])
	var queue = [["wait", null, 0, 0, PANEL_SETTLE_FRAMES]] + built[1]
	var last = built[2]
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var steps_before = history.records.size() - int(_oget(history, "undone_count"))
	var previous_tool = _oget(canvas, "current_tool")
	if tool_button == null:
		if typeof(previous_tool) != TYPE_OBJECT or previous_tool == null:
			return _err("no tool is selected in Wonderdraft; name one with tool")
		_forget_panels()
	else:
		var held = _lasso_held(canvas)
		if held != "":
			return _err(held)
		_snapshot_panels()
		_ui_before["ours"] = tool_button
		tool_button.emit_signal("pressed")
	var chosen = _oget(canvas, "current_tool")
	if typeof(chosen) != TYPE_OBJECT or chosen == null:
		canvas.unset_tool()
		if typeof(previous_tool) == TYPE_OBJECT and previous_tool != null:
			canvas.set_tool(previous_tool)
		return _err("Wonderdraft selected no tool for %s" % tool_name)
	queue.append(["finish", last, 0, 0, 0])
	_input_queue = queue
	_input_wait = 0
	_input_after = {"canvas": canvas, "tool": chosen, "previous": chosen if keep[1] else previous_tool,
		"steps": steps_before, "history": history, "global": g, "generic": true, "lazy": true}
	if tool_button == null:
		_input_after["no_cancel"] = true
	if keep[1]:
		_input_after["keep"] = true
	_input_started(_input_after)
	return _ok({"tool": tool_name, "events": queue.size() - 1, "running": true, "steps_before": steps_before})

# Steps [{action, x, y}] in map pixels to queued engine events:
# [true, queue, last screen point] or [false, message]. With `checked` (a
# tool), internal "require" steps check its state between events.
func _input_queue_for(canvas, steps, checked):
	var container = get_node(MAP_CONTAINER_PATH)
	var area = _input_area(container)
	var transform = canvas.get_viewport().canvas_transform
	var queue = []
	var held = false
	var last = null
	var waited = 0
	for step in steps:
		if typeof(step) != TYPE_DICTIONARY:
			return [false, "each step must be an object {action, x, y}"]
		var action = _dget(step, "action", null)
		if checked != null and action == "require":
			# Internal: stop unless the tool's property has this value now
			# (after the moves before it), e.g. a handle under the mouse.
			queue.append(["require", last, [checked, step["property"], step["value"], step["why"]], 0, 0])
			continue
		if typeof(action) != TYPE_STRING or not INPUT_ACTIONS.has(action):
			return [false, "action must be one of: %s" % PoolStringArray(INPUT_ACTIONS).join(", ")]
		if action == "wait":
			var frames = _num_param(step, "frames", 10)
			if not frames[0] or frames[1] < 1 or frames[1] > 120:
				return [false, "wait frames must be from 1 to 120"]
			waited += int(frames[1])
			if waited > 600:
				return [false, "at most 600 wait frames in all (about 10 seconds)"]
			queue.append(["wait", last, 0, 0, int(frames[1])])
			continue
		var x = _num_param(step, "x", null)
		var y = _num_param(step, "y", null)
		if not x[0] or not y[0]:
			return [false, "each %s step needs numbers x and y (map pixels)" % action]
		var point = Vector2(x[1], y[1])

		var screen = {"map": point}
		if not area.has_point(container.rect_global_position + transform.xform(point)):
			return [false, "(%s, %s) is outside the current view%s; frame it with set_view first" % [point.x, point.y, _edge_note(container)]]
		var mask = BUTTON_MASK_LEFT if held else 0
		if action == "move" or action == "drag_to":
			if action == "drag_to" and not held:
				queue.append(["press", screen if last == null else last, BUTTON_LEFT, 0, INPUT_FRAMES])
				held = true
			queue.append(["move", screen, 0, BUTTON_MASK_LEFT if held else 0, 1 if held else INPUT_FRAMES])
		elif action == "press":
			queue.append(["move", screen, 0, mask, INPUT_FRAMES])
			if checked != null and step.has("call"):
				# Internal: call the tool's method as the press fires.
				queue.append(["callpress", screen, BUTTON_LEFT, [checked, step["call"]], INPUT_FRAMES])
			else:
				queue.append(["press", screen, BUTTON_LEFT, 0, INPUT_FRAMES])
			held = true
		elif action == "release":
			queue.append(["move", screen, 0, mask, INPUT_FRAMES])
			queue.append(["release", screen, BUTTON_LEFT, 0, INPUT_FRAMES])
			held = false
		else:
			if held:
				queue.append(["release", screen if last == null else last, BUTTON_LEFT, 0, INPUT_FRAMES])
				held = false
			var button = BUTTON_RIGHT if action == "right_click" else BUTTON_LEFT
			queue.append(["move", screen, 0, 0, INPUT_FRAMES])
			queue.append(["press", screen, button, 0, INPUT_FRAMES])
			queue.append(["release", screen, button, 0, INPUT_FRAMES])
			if action == "double_click":
				queue.append(["dpress", screen, button, 0, INPUT_FRAMES])
				queue.append(["release", screen, button, 0, INPUT_FRAMES])
		last = screen
	if held:
		queue.append(["release", last, BUTTON_LEFT, 0, INPUT_FRAMES])
	return [true, queue, last]

const MAX_GROUP_SYMBOLS = 200
# A merge nobody finished (the server gone) is finished after this long, so
# Wonderdraft isn't left "merging" for good.
const MERGE_EXPIRE_MS = 30000
var _merge_previous = null
var _merge_pending = false
var _merge_tool = null
var _merge_canvas = null
var _merge_before = ""
var _merge_started = 0

func _merge_recorded():
	return _merge_canvas != null and _history_steps(_merge_canvas) != _merge_before

# Unselect the merge's symbols and give the user their tool back, unless they
# chose another tool meanwhile (their choice stands).
func _merge_done():
	if _merge_pending and _merge_canvas != null:
		if _merge_tool != null and _has_property(_merge_tool, "selected"):
			_clear_move_selection(_merge_tool)
		if _oget(_merge_canvas, "current_tool") == _merge_tool:
			_reselect(_merge_canvas, _merge_previous)
	_merge_pending = false
	_merge_previous = null
	_merge_tool = null
	_merge_canvas = null

func _cmd_symbol_group(g, canvas, req):
	var action = _dget(req, "action", null)
	if typeof(action) != TYPE_STRING or not ["clone", "merge", "state", "done"].has(action):
		return _err("action must be clone, merge, state or done")
	if action == "state":
		return _ok({"pending": _merge_pending, "recorded": _merge_pending and _merge_recorded()})
	if action == "done":
		_merge_done()
		return _ok({"done": true})
	if not canvas.has_node("Sprites"):
		return _err("Wonderdraft changed: no Sprites layer under the canvas")
	if _input_queue.size() > 0 or _merge_pending:
		return _err("Wonderdraft is still busy with an earlier edit; wait for it")
	var rect = _rect_param(req)
	if not rect[0]:
		return _err(rect[1])
	var texture = _dget(req, "texture", null)
	if texture != null and typeof(texture) != TYPE_STRING:
		return _err("texture must be a texture path from list_symbols")
	var offset = Vector2()
	if action == "clone":
		var m = _dget(req, "offset", null)
		if typeof(m) != TYPE_ARRAY or m.size() != 2 or (typeof(m[0]) != TYPE_INT and typeof(m[0]) != TYPE_REAL) or (typeof(m[1]) != TYPE_INT and typeof(m[1]) != TYPE_REAL):
			return _err("offset must be [dx, dy] in map pixels")
		offset = Vector2(float(m[0]), float(m[1]))
		if offset.length() < 1:
			return _err("offset must move the copies at least 1 pixel")
	var found = _symbols_in(g, canvas, rect[1], texture)
	var chosen = found[0]
	if chosen.size() == 0:
		if found[1] > 0:
			return _err("the %d symbols inside rect are on hidden or locked symbol layers; show or unlock them first (set_symbol_layers)" % found[1])
		return _err("no symbols inside rect")
	if action == "merge" and chosen.size() < 2:
		return _err("merge needs at least 2 symbols inside rect")
	if chosen.size() > MAX_GROUP_SYMBOLS:
		return _err("%d symbols match; at most %d at a time" % [chosen.size(), MAX_GROUP_SYMBOLS])
	var missing = _missing(canvas, [], ["history"])
	if missing != "":
		return _err(missing)
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not _has_property(history, "records") or not _has_property(history, "undone_count"):
		return _err("Wonderdraft changed: the canvas history has no records or undone_count")
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	if action == "clone":
		return _clone_symbols(g, canvas, chosen, offset, found[1])
	var pressed = _press_tool(canvas, "move_symbol")
	if not pressed[0]:
		return _err(pressed[1])
	var tool_node = pressed[1]
	if _missing(tool_node, ["merge"], ["selected", "highlighted"]) != "":
		var why = _missing(tool_node, ["merge"], ["selected", "highlighted"])
		_reselect(canvas, pressed[2])
		return _err(why)
	var selected = {}
	for node in chosen:
		selected[node] = true
	tool_node.set("selected", selected)
	var before = _history_steps(canvas)
	_merge_previous = pressed[2]
	_merge_pending = true
	_merge_tool = tool_node
	_merge_canvas = canvas
	_merge_before = before
	_merge_started = OS.get_ticks_msec()
	tool_node.merge()
	_mark_modified(g)
	return _ok(_with_skipped({"merging": chosen.size(), "steps_before": before}, found[1]))

# The clone itself, by the move tool's methods (see above). The tool is not
# selected: begin_clone and end_clone work on `selected` and the brush only,
# so the user's tool and its selection are put back as they were.
func _clone_symbols(g, canvas, chosen, offset, skipped):
	var path = "Sprite_Tools/Move_Sprite"
	var brush_path = "Sprite_Tools/Paint_Sprite"
	if not canvas.has_node(path) or not canvas.has_node(brush_path):
		return _err("Wonderdraft changed: no symbol move tool at %s/%s" % [CANVAS_PATH, path])
	var tool_node = canvas.get_node(path)
	var brush = canvas.get_node(brush_path)
	var missing = _missing(tool_node, ["begin_clone", "end_clone"], ["selected", "clone_list"])
	if missing == "":
		missing = _missing(brush, ["move_sprite"], [])
	if missing != "":
		return _err(missing)
	for node in chosen:
		if not _has_property(node, "id") or typeof(_oget(node, "id")) != TYPE_INT:
			return _err("Wonderdraft changed: a symbol has no id")
	var before_count = canvas.get_node("Sprites").get_child_count()
	var steps_before = _history_steps(canvas)
	var user_selected = _oget(tool_node, "selected")
	var selected = {}
	for node in chosen:
		selected[node] = true
	tool_node.set("selected", selected)
	tool_node.begin_clone()
	var copies = canvas.get_node("Sprites").get_child_count() - before_count
	var cloned = _oget(tool_node, "clone_list")
	if typeof(cloned) != TYPE_ARRAY or cloned.size() != chosen.size() or copies != chosen.size():
		# The copies (if any) are on the map without a record: say so rather
		# than guess at removing them.
		tool_node.set("clone_list", null)
		tool_node.set("selected", user_selected)
		_mark_modified(g)
		return _err("Wonderdraft changed: begin_clone made %d copies of %d symbols, not recorded; check list_symbols and delete them" % [copies, chosen.size()])
	for node in chosen:
		brush.move_sprite(_oget(node, "id"), offset)
	tool_node.end_clone(selected, offset)
	# The user's own selection, minus anything that is gone.
	var keep = {}
	if typeof(user_selected) == TYPE_DICTIONARY:
		var live = canvas.get_node("Sprites").get_children()
		for node in user_selected.keys():
			if live.has(node):
				keep[node] = true
	tool_node.set("selected", keep)
	_mark_modified(g)
	return _ok(_with_skipped({"cloned": chosen.size(), "steps": 1 if _history_steps(canvas) != steps_before else 0}, skipped))

# What a queue leaves on its tool, put back when it finishes or stops.
func _input_cleanup(after):
	if after.empty():
		return
	var tool_node = after["tool"]
	if after.has("tints"):
		var tints = after["tints"]
		if _has_property(tool_node, "highlighted") and tints.has(_oget(tool_node, "highlighted")):
			tool_node.set("highlighted", null)
		var live = after["canvas"].get_node("Sprites").get_children() if after["canvas"].has_node("Sprites") else []
		for node in tints.keys():
			if live.has(node):
				node.modulate = tints[node]
	if after.has("clear_selected") and _has_property(tool_node, "selected"):
		tool_node.set("selected", {})

const MAX_TERRITORY_POINTS = 1000

const MIN_REGION_WIDTH = 2
const MAX_REGION_WIDTH = 20
const BORDER_STYLE_DIR = "res://textures/borders/"

# A style as the caller named it: a full name (res:// built in, user:// from a
# custom asset pack) is kept; a bare name is the built-in style of that name,
# else the one custom style whose file has that name.
func _resolve_style(style, builtin_dir, styles):
	if style.find("://") != -1:
		return style
	if styles.has(builtin_dir + style):
		return builtin_dir + style
	var found = ""
	for name in styles:
		if str(name).get_file() == style:
			if found != "":
				return builtin_dir + style
			found = str(name)
	if found == "":
		return builtin_dir + style
	return found

# Texture names (resource paths) in one of global's style lists.
func _texture_names(list):
	var out = []
	if typeof(list) == TYPE_ARRAY:
		for texture in list:
			if typeof(texture) == TYPE_OBJECT and texture != null and texture is Texture:
				out.append(texture.resource_path)
	elif typeof(list) == TYPE_DICTIONARY:
		for key in list.keys():
			out.append(str(key))
	return out

# Wonderdraft's style lists, by kind: path and border textures (resource
# paths), frame and box styles (names), fonts (names).
func _cmd_list_styles(g, req):
	var kinds = {"path": "path_styles", "border": "border_styles", "frame": "frame_textures",
		"box": "box_textures", "font": "fonts"}
	var out = {}
	for kind in kinds.keys():
		var name = kinds[kind]
		out[kind] = _texture_names(_oget(g, name)) if _has_property(g, name) else []
	# The label panel's font names are what add_label and edit_labels take.
	var panel_fonts = _label_fonts()
	if panel_fonts.size() > 0:
		out["font"] = panel_fonts
	return _ok(out)

# [true, Rect2] for rect [x, y, w, h] (w, h > 0), else [false, message].
func _rect_param(req):
	var raw = _dget(req, "rect", null)
	var ok = typeof(raw) == TYPE_ARRAY and raw.size() == 4
	if ok:
		for v in raw:
			if typeof(v) != TYPE_INT and typeof(v) != TYPE_REAL:
				ok = false
	if not ok or float(raw[2]) <= 0 or float(raw[3]) <= 0:
		return [false, "rect must be [x, y, w, h] in map pixels, w and h above 0"]
	return [true, Rect2(float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))]

func _cmd_add_territory(g, canvas, req):
	if not canvas.has_node("Territories"):
		return _err("Wonderdraft changed: no Territories layer under the canvas")
	var layer = canvas.get_node("Territories")
	var missing = _missing(layer, ["load_territory"], ["width", "smoothing"])
	if missing == "":
		missing = _missing(g, ["set_modified"], ["map_width", "map_height", "is_modified", "border_styles"])
	if missing == "":
		missing = _missing(canvas, [], ["history"])
	if missing != "":
		return _err(missing)
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not history.has_method("record_create_territory"):
		return _err("Wonderdraft changed: the canvas history has no record_create_territory")
	var got = _outline_param(g, req, 3, MAX_TERRITORY_POINTS)
	if not got[0]:
		var message = got[1]
		if message.begins_with("need"):
			message = "a region needs at least 3 points"
		return _err(message)
	var styles = _texture_names(_oget(g, "border_styles"))
	var style = _dget(req, "style", "border_dash")
	if typeof(style) != TYPE_STRING:
		return _err("style must be a string; see list_styles")
	style = _resolve_style(style, BORDER_STYLE_DIR, styles)
	if not styles.has(style):
		return _err("%s is not a border style; see list_styles" % style)
	var width = _num_param(req, "width", _oget(layer, "width"))
	if not width[0]:
		return _err(width[1])
	if width[1] < MIN_REGION_WIDTH or width[1] > MAX_REGION_WIDTH:
		return _err("width must be from %d to %d" % [MIN_REGION_WIDTH, MAX_REGION_WIDTH])
	var smoothing = _num_param(req, "smoothing", _oget(layer, "smoothing"))
	if not smoothing[0]:
		return _err(smoothing[1])
	if smoothing[1] < 0 or smoothing[1] > 1:
		return _err("smoothing must be from 0 to 1")
	var opacity = _num_param(req, "opacity", 0.25)
	if not opacity[0]:
		return _err(opacity[1])
	if opacity[1] < 0 or opacity[1] > 1:
		return _err("opacity must be from 0 to 1")
	var color = Color(0, 0.34, 0.7)
	if req.has("color") and _dget(req, "color", null) != null:
		var got_color = _hex_color(_dget(req, "color", null))
		if not got_color[0]:
			return _err(got_color[1])
		color = got_color[1]
	var as_array = []
	for point in got[1]:
		as_array.append(point)
	var record = {
		"position": Vector2(0, 0),
		"points": var2str(as_array),
		"smoothing": smoothing[1],
		"color": color,
		"opacity": opacity[1],
		"style": style,
		"width": width[1],
		"z_index": 0,
	}
	var before = layer.get_child_count()
	layer.load_territory(record, null)
	if layer.get_child_count() != before + 1:
		return _err("Wonderdraft did not add the region")
	var node = layer.get_child(before)
	history.record_create_territory(node)
	_mark_modified(g)
	return _ok({"points": got[1].size(), "style": style, "width": width[1], "opacity": opacity[1]})

func _cmd_list_territories(canvas, req):
	if not canvas.has_node("Territories"):
		return _err("Wonderdraft changed: no Territories layer under the canvas")
	var items = []
	for node in canvas.get_node("Territories").get_children():
		if not _has_property(node, "points") or not _has_property(node, "_color"):
			continue
		var points = []
		var at = _item_offset(node)
		for point in _oget(node, "points"):
			points.append([point.x + at.x, point.y + at.y])
		var color = _oget(node, "_color")
		items.append({
			"points": points,
			"color": "#" + color.to_html(false) if typeof(color) == TYPE_COLOR else null,
			"opacity": _oget(node, "_alpha"),
			"smoothing": _oget(node, "smoothing"),
		})
	var page = _page(items, req, 50)
	return _ok({"regions": page[0], "total": items.size(), "truncated": page[1]})

const OVERLAY_TOOLS_PATH = "Overlay_Tools"
const GRID_PATTERNS = ["none", "square", "flat_hex", "pointed_hex"]
const GRID_LAYERS = ["default", "below_symbols", "water_only"]

func _grid_view(data):
	var color = data["color"]
	return {"pattern": GRID_PATTERNS[int(data["pattern"])] if int(data["pattern"]) < GRID_PATTERNS.size() else data["pattern"],
		"size": data["size"], "line_width": data["line_width"],
		"color": "#" + color.to_html(false) if typeof(color) == TYPE_COLOR else null,
		"opacity": color.a if typeof(color) == TYPE_COLOR else null,
		"layer": GRID_LAYERS[int(data["layer"])] if int(data["layer"]) < GRID_LAYERS.size() else data["layer"],
		"offset": [data["offset"].x, data["offset"].y] if data.has("offset") and typeof(data["offset"]) == TYPE_VECTOR2 else null}

func _cmd_set_grid(g, canvas, req):
	var path = OVERLAY_TOOLS_PATH + "/Grid_Tool"
	if not canvas.has_node(path):
		return _err("Wonderdraft changed: no %s under the canvas" % path)
	var grid = canvas.get_node(path)
	var missing = _missing(grid, ["load_data", "clear", "set_size"], ["pattern", "layer", "size", "line_width", "color", "min_size", "max_size"])
	if missing != "":
		return _err(missing)
	var old = {"pattern": _oget(grid, "pattern"), "layer": _oget(grid, "layer"), "size": _oget(grid, "size"),
		"line_width": _oget(grid, "line_width"), "color": _oget(grid, "color"), "offset": Vector2(0, 0)}

	var saved_grid = grid.save() if grid.has_method("save") else null
	if typeof(saved_grid) == TYPE_DICTIONARY and saved_grid.has("offset"):
		old["offset"] = saved_grid["offset"]
	var data = _dict_copy(old)
	if req.has("pattern"):
		var pattern = _dget(req, "pattern", null)
		if typeof(pattern) != TYPE_STRING or not GRID_PATTERNS.has(pattern):
			return _err("pattern must be one of: %s" % PoolStringArray(GRID_PATTERNS).join(", "))
		data["pattern"] = GRID_PATTERNS.find(pattern)
	if req.has("layer"):
		var layer = _dget(req, "layer", null)
		if typeof(layer) != TYPE_STRING or not GRID_LAYERS.has(layer):
			return _err("layer must be one of: %s" % PoolStringArray(GRID_LAYERS).join(", "))
		data["layer"] = GRID_LAYERS.find(layer)
	if req.has("size"):
		var size = _num_param(req, "size", 0)
		if not size[0] or size[1] < float(_oget(grid, "min_size")) or size[1] > float(_oget(grid, "max_size")):
			return _err("size must be a number from %s to %s" % [_oget(grid, "min_size"), _oget(grid, "max_size")])
		data["size"] = size[1]
	if req.has("line_width"):
		var lw = _num_param(req, "line_width", 0)
		if not lw[0] or lw[1] < 2 or lw[1] > 10:
			return _err("line_width must be a number from 2 to 10")
		data["line_width"] = lw[1]
	var color = data["color"]
	if req.has("color"):
		var got_color = _hex_color(_dget(req, "color", null))
		if not got_color[0]:
			return _err(got_color[1])
		color = Color(got_color[1].r, got_color[1].g, got_color[1].b, color.a)
	if req.has("opacity"):
		var opacity = _num_param(req, "opacity", 0)
		if not opacity[0] or opacity[1] < 0 or opacity[1] > 1:
			return _err("opacity must be a number from 0 to 1")
		color.a = opacity[1]
	data["color"] = color
	var old_size = float(old["size"])
	if float(data["size"]) != old_size:
		grid.set_size(data["size"])
		if old_size > 0 and typeof(data["offset"]) == TYPE_VECTOR2:
			data["offset"] = data["offset"] * (float(data["size"]) / old_size)
	grid.clear()
	grid.load_data(data)
	var pattern_index = int(data["pattern"])
	_sync_panel("Grid_Panel", {"Pattern_OptionButton": pattern_index, "Layer_OptionButton": int(data["layer"]),
		"Size_Spin_Slider/Slider": data["size"], "Size_Spin_Slider/SpinBox": data["size"],
		"Line_Width_Spin_Slider/Slider": data["line_width"], "Line_Width_Spin_Slider/SpinBox": data["line_width"],
		"Color_Picker": data["color"]})
	_mark_modified(g)
	_unrecorded_changes = true
	return _ok({"grid": _grid_view(data), "previous": _grid_view(old)})

func _cmd_set_frame(g, canvas, req):
	var path = OVERLAY_TOOLS_PATH + "/Frame_Tool"
	if not canvas.has_node(path):
		return _err("Wonderdraft changed: no %s under the canvas" % path)
	var frame = canvas.get_node(path)
	var missing = _missing(frame, ["load_data", "save"], [])
	if missing == "":
		missing = _missing(g, [], ["frame_textures"])
	if missing != "":
		return _err(missing)
	var old = frame.save()
	if typeof(old) != TYPE_DICTIONARY or not old.has("enabled") or not old.has("texture") or not old.has("size") or not old.has("tint"):
		return _err("Wonderdraft changed: the frame's settings are not {enabled, texture, size, tint}")
	var data = _dict_copy(old)
	if req.has("enabled"):
		var enabled = _bool_param(req, "enabled", true)
		if not enabled[0]:
			return _err(enabled[1])
		data["enabled"] = enabled[1]
	if req.has("style"):
		var style = _dget(req, "style", null)
		if typeof(style) != TYPE_STRING or not _oget(g, "frame_textures").has(style):
			return _err("style must be a frame name from list_styles")
		data["texture"] = style
	if req.has("scale"):
		var scale = _num_param(req, "scale", 1)
		if not scale[0] or scale[1] < 0.25 or scale[1] > 2:
			return _err("scale must be a number from 0.25 to 2")
		data["size"] = scale[1]
	if req.has("tint"):
		var got_color = _hex_color(_dget(req, "tint", null))
		if not got_color[0]:
			return _err("tint: " + got_color[1])
		data["tint"] = got_color[1]
	frame.load_data(data)
	_sync_panel("Frame_Panel", {"Enable_CheckButton": data["enabled"], "Tint_Color_Picker": data["tint"],
		"Scale_Spin_Slider/Slider": data["size"], "Scale_Spin_Slider/SpinBox": data["size"]})

	if has_node(PANELS_PATH + "/Frame_Panel/Style_ItemList") and get_node(PANELS_PATH + "/Frame_Panel/Style_ItemList") is ItemList:
		var styles = get_node(PANELS_PATH + "/Frame_Panel/Style_ItemList")
		for i in range(styles.get_item_count()):
			if styles.get_item_metadata(i) == data["texture"]:
				styles.select(i)
	_mark_modified(g)
	_unrecorded_changes = true
	return _ok({"frame": _frame_view(data), "previous": _frame_view(old)})

# Show values in a panel's controls without running their handlers (signals
# blocked), so the panel matches what a command set. Missing controls are
# skipped: this is display only.
func _sync_panel(panel_name, values):
	var path = PANELS_PATH + "/" + panel_name
	if not has_node(path):
		return
	var panel = get_node(path)
	for key in values.keys():
		if not panel.has_node(key):
			continue
		var control = panel.get_node(key)
		var value = values[key]
		control.set_block_signals(true)
		if control is Range and (typeof(value) == TYPE_INT or typeof(value) == TYPE_REAL):
			control.value = value
		elif control is OptionButton and typeof(value) == TYPE_INT and value < control.get_item_count():
			control.select(value)
		elif control is ColorPickerButton and typeof(value) == TYPE_COLOR:
			control.color = value
		elif control is BaseButton and typeof(value) == TYPE_BOOL:
			control.pressed = value
		control.set_block_signals(false)

func _frame_view(data):
	var tint = data["tint"]
	return {"enabled": data["enabled"], "style": data["texture"], "scale": data["size"],
		"tint": "#" + tint.to_html(false) if typeof(tint) == TYPE_COLOR else null}

# Press one of Wonderdraft's toolbar buttons (INPUT_TOOLS) as a click does,
# which also sets up the tool's side panel. [true, tool, previous] or
# [false, message].
func _press_tool(canvas, tool_name):
	var button_path = TOOLS_CONTAINER_PATH + "/" + INPUT_TOOLS[tool_name]
	if not has_node(button_path) or not (get_node(button_path) is BaseButton):
		return [false, "Wonderdraft changed: no toolbar button %s" % INPUT_TOOLS[tool_name]]
	var held = _lasso_held(canvas)
	if held != "":
		return [false, held]
	var previous = _oget(canvas, "current_tool")
	_snapshot_panels()
	_ui_before["ours"] = get_node(button_path)
	get_node(button_path).emit_signal("pressed")
	var chosen = _oget(canvas, "current_tool")
	if typeof(chosen) != TYPE_OBJECT or chosen == null:
		_reselect(canvas, previous)
		return [false, "Wonderdraft selected no tool for %s" % tool_name]
	return [true, chosen, previous]

const SPRITE_BUTTONS = ["Symbol Tool Button", "Tree Tool Button", "Mountain Tool Button"]
const SPRITE_BRUSH_VARS = ["radius", "sampling", "custom_color_mode", "custom_colors", "mirror", "brush_intensity"]

func _reselect(canvas, previous):
	var theirs = _ui_before["button"] if _ui_before.has("button") else null
	var ours = _ui_before["ours"] if _ui_before.has("ours") else null
	var press = theirs != null and theirs != ours and _toolbar_button_ok(theirs)
	if press and SPRITE_BUTTONS.has(str(theirs.name)) and (ours == null or not SPRITE_BUTTONS.has(str(ours.name))):
		press = false
	if press:
		theirs.emit_signal("pressed")
		if SPRITE_BUTTONS.has(str(theirs.name)) and _ui_before.has("brush") and canvas.has_node("Sprite_Tools/Paint_Sprite"):
			var brush = canvas.get_node("Sprite_Tools/Paint_Sprite")
			var saved = _ui_before["brush"]
			for key in saved.keys():
				brush.set(key, saved[key])
		if _oget(canvas, "current_tool") != previous:
			press = false
	if not press:
		canvas.unset_tool()
		if typeof(previous) == TYPE_OBJECT and previous != null:
			canvas.set_tool(previous)
	_restore_panels()

func _pressed_toolbar_button():
	if not has_node("/root/Editor"):
		return null
	var editor = get_node("/root/Editor")
	if not _has_property(editor, "toolbar_group"):
		return null
	var group = _oget(editor, "toolbar_group")
	if typeof(group) != TYPE_OBJECT or group == null or not group.has_method("get_pressed_button"):
		return null
	return group.get_pressed_button()

# A button still under the toolbar (never a freed one).
func _toolbar_button_ok(button):
	return has_node(TOOLS_CONTAINER_PATH) and get_node(TOOLS_CONTAINER_PATH).is_a_parent_of(button) and button is BaseButton

var _panels_before = {}
var _ui_before = {}
const CONTEXTUAL_PANEL_PATH = "/root/Editor/VBoxContainer/HBoxContainer/Contextual_Panel"

func _snapshot_panels():
	_panels_before = {}
	_ui_before = {"button": _pressed_toolbar_button()}
	if has_node(CANVAS_PATH + "/Sprite_Tools/Paint_Sprite"):
		var brush = get_node(CANVAS_PATH + "/Sprite_Tools/Paint_Sprite")
		var saved = {}
		for key in SPRITE_BRUSH_VARS:
			if _has_property(brush, key):
				saved[key] = _oget(brush, key)
		_ui_before["brush"] = saved
	if not has_node(PANELS_PATH):
		return
	for child in get_node(PANELS_PATH).get_children():
		if child is CanvasItem:
			_panels_before[child] = child.visible
	if has_node(CONTEXTUAL_PANEL_PATH):
		var contextual = get_node(CONTEXTUAL_PANEL_PATH)
		for key in ["current_panel", "current_tool_panel"]:
			if _has_property(contextual, key):
				_ui_before[key] = _oget(contextual, key)
	if has_node(PANELS_PATH + "/Panel_Buttons/Tool_Button"):
		_ui_before["tool_tab"] = get_node(PANELS_PATH + "/Panel_Buttons/Tool_Button").visible

func _restore_panels():
	for panel in _panels_before.keys():
		if is_instance_valid_ref(panel):
			panel.visible = _panels_before[panel]
	if has_node(CONTEXTUAL_PANEL_PATH):
		var contextual = get_node(CONTEXTUAL_PANEL_PATH)
		for key in ["current_panel", "current_tool_panel"]:
			if _ui_before.has(key) and _has_property(contextual, key):
				var value = _ui_before[key]
				if value == null or (value is Node and is_instance_valid_ref(value)):
					contextual.set(key, value)
	if _ui_before.has("tool_tab") and has_node(PANELS_PATH + "/Panel_Buttons/Tool_Button"):
		get_node(PANELS_PATH + "/Panel_Buttons/Tool_Button").visible = _ui_before["tool_tab"]
	_forget_panels()

func _forget_panels():
	_panels_before = {}
	_ui_before = {}

# The panels are children of the editor for its whole life, but check the
# reference is still a node in the tree before touching it.
func is_instance_valid_ref(node):
	return has_node(PANELS_PATH) and get_node(PANELS_PATH).is_a_parent_of(node)

func _set_toggle(button, value):
	if button.pressed == value:
		return
	button.set_block_signals(true)
	button.pressed = value
	button.set_block_signals(false)
	button.emit_signal("toggled", value)

# Map changes Wonderdraft records no undo step for (grid, frame, water,
# theme, layers) since the map was opened or created: unsaved work too.
var _unrecorded_changes = false

const DELETE_KINDS = {"symbols": ["Sprites", "move_symbol"], "labels": ["Labels", "move_label"],
	"paths": ["Paths", "move_path"]}

# Whether a map item lies inside rect: a symbol by its position, a label by its
# centre, a path when all its points are inside.
func _item_inside(kind, node, rect):
	if kind == "symbols":
		return node is Node2D and _area_has(rect, node.position)
	if kind == "labels":
		return node is Control and _area_has(rect, _label_centre(node))
	if not _has_property(node, "points"):
		return false
	var points = _oget(node, "points")
	if points.size() == 0:
		return false
	var at = _item_offset(node)
	for point in points:
		if not _area_has(rect, point + at):
			return false
	return true

func _area_has(area, point):
	if typeof(area) == TYPE_RECT2:
		return area.has_point(point)
	var inside = false
	var n = area.size()
	var j = n - 1
	for i in range(n):
		var a = area[i]
		var b = area[j]
		if (a.y > point.y) != (b.y > point.y) and point.x < (b.x - a.x) * (point.y - a.y) / (b.y - a.y) + a.x:
			inside = not inside
		j = i
	return inside

func _area_param(g, req):
	var polygon = _dget(req, "polygon", null)
	if polygon == null:
		return _rect_param(req)
	if _dget(req, "rect", null) != null:
		return [false, "pass rect or polygon, not both"]
	var got = _outline_param(g, {"points": polygon}, 3, MAX_OUTLINE_POINTS)
	if not got[0]:
		return [false, "polygon: " + got[1]]
	if Geometry.triangulate_polygon(got[1]).size() == 0:
		return [false, "the polygon could not be triangulated: its edges must not cross"]
	return [true, got[1]]

func _item_offset(node):
	if node is Node2D:
		return node.position
	return Vector2(0, 0)

func _cmd_delete_items(g, canvas, req):
	var kind = _dget(req, "kind", null)
	var ids = _dget(req, "ids", null)
	if ids != null and kind != "symbols":
		return _err("ids pick symbols only")
	if typeof(kind) == TYPE_STRING and SINGLE_DELETES.has(kind):
		var area = _area_param(g, req)
		if not area[0]:
			return _err(area[1])
		if _dget(req, "texture", null) != null or _dget(req, "text", null) != null:
			return _err("texture and text filter symbols and labels only")
		return _delete_singles(g, canvas, kind, area[1])
	if typeof(kind) != TYPE_STRING or not DELETE_KINDS.has(kind):
		return _err("kind must be one of: %s" % PoolStringArray(DELETE_KINDS.keys() + SINGLE_DELETES.keys()).join(", "))
	var spec = DELETE_KINDS[kind]
	if not canvas.has_node(spec[0]):
		return _err("Wonderdraft changed: no %s layer under the canvas" % spec[0])
	var rect = [true, null]
	if ids == null or _dget(req, "rect", null) != null or _dget(req, "polygon", null) != null:
		rect = _area_param(g, req)
	if not rect[0]:
		return _err(rect[1])
	if ids != null:
		if typeof(ids) != TYPE_ARRAY or ids.size() == 0 or ids.size() > MAX_BATCH:
			return _err("ids must be a list of 1 to %d symbol ids from list_symbols" % MAX_BATCH)
		for id in ids:
			if (typeof(id) != TYPE_INT and typeof(id) != TYPE_REAL) or id != floor(id):
				return _err("ids must be whole numbers (symbol ids from list_symbols)")
	var texture = _dget(req, "texture", null)
	var text = _dget(req, "text", null)
	if texture != null and (typeof(texture) != TYPE_STRING or kind != "symbols"):
		return _err("texture is a string filter for symbols only")
	if text != null and (typeof(text) != TYPE_STRING or kind != "labels"):
		return _err("text is a string filter for labels only")
	var chosen = []
	var skipped = 0
	if kind == "symbols":
		var found = _symbols_in(g, canvas, rect[1], texture, ids)
		chosen = found[0]
		skipped = found[1]
	else:
		for node in canvas.get_node(spec[0]).get_children():
			if not _item_inside(kind, node, rect[1]):
				continue
			if text != null and (not node.has_method("get_text") or node.get_text() != text):
				continue
			chosen.append(node)
	if chosen.size() == 0:
		return _ok(_with_skipped({"deleted": 0}, skipped))
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var pressed = _press_tool(canvas, spec[1])
	if not pressed[0]:
		return _err(pressed[1])
	var tool_node = pressed[1]
	if not tool_node.has_method("delete") or not _has_property(tool_node, "selected"):
		_reselect(canvas, pressed[2])
		return _err("Wonderdraft changed: the %s tool has no delete or selected" % spec[1])
	var selected = {}
	for node in chosen:
		selected[node] = true
	tool_node.set("selected", selected)
	tool_node.delete()
	tool_node.set("selected", {})
	_reselect(canvas, pressed[2])
	_mark_modified(g)
	return _ok(_with_skipped({"deleted": chosen.size()}, skipped))

func _dict_copy(d):
	var out = {}
	for key in d.keys():
		out[key] = d[key]
	return out

const PANELS_PATH = "/root/Editor/VBoxContainer/HBoxContainer/Contextual_Panel/HBoxContainer/Panel_V"
const WATER_SLIDERS = {"hue": "Water_Hue_Slider", "saturation": "Water_Saturation_Slider",
	"value": "Water_Value_Slider", "stain": "Stain_Amount_Slider"}

func _cmd_set_water(g, canvas, req):
	var panel_path = PANELS_PATH + "/Water_Panel"
	if not has_node(panel_path) or not canvas.has_node("Water"):
		return _err("Wonderdraft changed: no Water_Panel or Water layer")
	var water = canvas.get_node("Water")
	var missing = _missing(water, [], ["h", "s", "v", "stain"])
	if missing != "":
		return _err(missing)
	var sliders = {}
	var spins = {}
	for key in WATER_SLIDERS.keys():
		var path = panel_path + "/" + WATER_SLIDERS[key] + "/Slider"
		if not has_node(path) or not (get_node(path) is Range):
			return _err("Wonderdraft changed: no slider %s" % WATER_SLIDERS[key])
		sliders[key] = get_node(path)
		spins[key] = get_node(panel_path + "/" + WATER_SLIDERS[key])
		if not _has_signal(spins[key], "edit_completed"):
			return _err("Wonderdraft changed: %s has no edit_completed" % WATER_SLIDERS[key])
	var wanted = {}
	for key in WATER_SLIDERS.keys():
		if not req.has(key) or _dget(req, key, null) == null:
			continue
		var got = _num_param(req, key, 0)
		var slider = sliders[key]
		if not got[0] or got[1] < slider.min_value or got[1] > slider.max_value:
			return _err("%s must be a number from %s to %s" % [key, slider.min_value, slider.max_value])
		wanted[key] = got[1]
	if wanted.empty():
		return _err("pass at least one of hue, saturation, value, stain")
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var before = _history_steps(canvas)
	var old = {}
	for key in sliders.keys():
		old[key] = sliders[key].value
	for key in wanted.keys():
		# An unchanged value emits nothing; emit it so the water is set anyway.
		if sliders[key].value == wanted[key]:
			sliders[key].emit_signal("value_changed", wanted[key])
		else:
			sliders[key].value = wanted[key]
	var colour_changed = false
	for key in ["hue", "saturation", "value"]:
		if wanted.has(key) and wanted[key] != old[key]:
			colour_changed = true
	if colour_changed:
		spins["hue"].emit_signal("edit_completed", sliders["hue"].value)
	if wanted.has("stain") and wanted["stain"] != old["stain"]:
		spins["stain"].emit_signal("edit_completed", sliders["stain"].value)
	_mark_modified(g)
	var now = {}
	for key in sliders.keys():
		now[key] = sliders[key].value
	var recorded = _history_steps(canvas) != before
	if not recorded:
		_unrecorded_changes = true
	return _ok({"water": now, "previous": old, "recorded": recorded})

# Whether an object has a signal (its class's or its script's).
func _has_signal(obj, name):
	for item in obj.get_signal_list():
		if item["name"] == name:
			return true
	return false

func _queue_tool(g, canvas, tool_name, vars, queue, options = []):
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return [false, "a dialog or menu is open in Wonderdraft; close it first"]
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not _has_property(history, "records") or not _has_property(history, "undone_count"):
		return [false, "Wonderdraft changed: the canvas history has no records or undone_count"]
	var steps_before = history.records.size() - int(_oget(history, "undone_count"))
	var pressed = _press_tool(canvas, tool_name)
	if not pressed[0]:
		return [false, pressed[1]]
	var tool_node = pressed[1]
	var saved = {}
	for key in vars.keys():
		if not _has_property(tool_node, key):
			_reselect(canvas, pressed[2])
			return [false, "Wonderdraft changed: the %s tool has no %s" % [tool_name, key]]
		saved[key] = _oget(tool_node, key)
	for key in vars.keys():
		tool_node.set(key, vars[key])
	# Panel options ([panel node, control path, value]) after the press: the
	# windrose tool's preview takes them (they stay, as a user's would).
	for option in options:
		var problem = _apply_option(option[0].get_node(option[1]), option[1], option[2])
		if problem != "":
			for key in saved.keys():
				tool_node.set(key, saved[key])
			_reselect(canvas, pressed[2])
			return [false, problem]
	_input_queue = [["wait", null, 0, 0, PANEL_SETTLE_FRAMES]] + queue
	_input_wait = 0
	_input_after = {"canvas": canvas, "tool": tool_node, "previous": pressed[2], "steps": steps_before,
		"history": history, "global": g, "vars": saved, "lazy": true}
	_input_started(_input_after)
	return [true, steps_before]

func _screen_point(canvas, point):
	var container = get_node(MAP_CONTAINER_PATH)
	var screen = container.rect_global_position + canvas.get_viewport().canvas_transform.xform(point)
	if not _input_area(container).has_point(screen):
		return [false, "(%s, %s) is outside the current view%s; frame it with set_view first" % [point.x, point.y, _edge_note(container)]]
	return [true, {"map": point}]

const WINDROSE_OPTIONS = {"divisions": ["Windrose_Directions_SpinBox", 4, 32],
	"line_width": ["Windrose_Width_SpinBox", 2, 16], "inner_radius": ["Windrose_Inner_Radius_SpinBox", 0, 1024],
	"outer_radius": ["Windrose_Outer_Radius_SpinBox", 32, 9999], "circles": ["Windrose_Inner_Circles_Slider", 0, 2]}
const WINDROSE_GRAB = 30

func _cmd_add_windrose(g, canvas, req):
	var panel_path = PANELS_PATH + "/Windrose_Panel"
	if not has_node(panel_path):
		return _err("Wonderdraft changed: no Windrose_Panel")
	var panel = get_node(panel_path)
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not history.has_method("record_windrose"):
		return _err("Wonderdraft changed: the canvas history has no record_windrose")
	var x = _num_param(req, "x", null)
	var y = _num_param(req, "y", null)
	if not x[0] or not y[0]:
		return _err("x and y must be numbers (map pixels)")
	if x[1] < 0 or y[1] < 0 or x[1] > float(_oget(g, "map_width")) or y[1] > float(_oget(g, "map_height")):
		return _err("(%s, %s) is outside the map (%s x %s)" % [x[1], y[1], _oget(g, "map_width"), _oget(g, "map_height")])
	var options = []
	var color = null
	for key in WINDROSE_OPTIONS.keys():
		var spec = WINDROSE_OPTIONS[key]
		if not panel.has_node(spec[0]):
			return _err("Wonderdraft changed: no %s in the Windrose panel" % spec[0])
		if req.has(key) and _dget(req, key, null) != null:
			var got = _num_param(req, key, 0)
			if not got[0] or got[1] < spec[1] or got[1] > spec[2]:
				return _err("%s must be a number from %s to %s" % [key, spec[1], spec[2]])
			options.append([spec[0], got[1]])
	if req.has("fade_out") and _dget(req, "fade_out", null) != null:
		var fade = _bool_param(req, "fade_out", false)
		if not fade[0]:
			return _err(fade[1])
		if not panel.has_node("Windrose_Fade_Out_CheckButton"):
			return _err("Wonderdraft changed: no fade-out button in the Windrose panel")
		options.append(["Windrose_Fade_Out_CheckButton", fade[1]])
	var opacity = _num_param(req, "opacity", 0.55)
	if not opacity[0] or opacity[1] < 0 or opacity[1] > 1:
		return _err("opacity must be a number from 0 to 1")

	var alpha_only = (not req.has("color") or _dget(req, "color", null) == null) and req.has("opacity") and _dget(req, "opacity", null) != null
	if req.has("color") and _dget(req, "color", null) != null:
		var got_color = _hex_color(_dget(req, "color", null))
		if not got_color[0]:
			return _err(got_color[1])
		color = Color(got_color[1].r, got_color[1].g, got_color[1].b, opacity[1])
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var pressed = _press_tool(canvas, "windrose")
	if not pressed[0]:
		return _err(pressed[1])
	var tool_node = pressed[1]
	var missing = _missing(tool_node, ["paint", "set_color"], ["instance"])
	if missing != "":
		_reselect(canvas, pressed[2])
		return _err(missing)
	for option in options:
		var problem = _apply_option(panel.get_node(option[0]), option[0], option[1])
		if problem != "":
			_reselect(canvas, pressed[2])
			return _err(problem)
	if alpha_only:
		var base = _oget(tool_node, "color") if _has_property(tool_node, "color") else null
		if typeof(base) == TYPE_COLOR:
			color = Color(base.r, base.g, base.b, opacity[1])

	if color != null:
		tool_node.set_color(color)
		_sync_panel("Windrose_Panel", {"Windrose_Color_Picker": color})
	var preview = _oget(tool_node, "instance")
	if typeof(preview) != TYPE_OBJECT or preview == null or not (preview is Node2D):
		_reselect(canvas, pressed[2])
		return _err("Wonderdraft made no windrose preview")
	var steps_before = _history_steps(canvas)
	preview.position = Vector2(x[1], y[1])
	# Its update() shows the preview only while the pointer is over the map.
	preview.visible = true
	tool_node.paint(preview.position)
	_reselect(canvas, pressed[2])
	if _history_steps(canvas) == steps_before:
		return _err("Wonderdraft recorded no step for the windrose (%s)" % _no_step_reason(history))
	_mark_modified(g)
	return _ok({"x": x[1], "y": y[1], "placed": true})

func _windrose_preview(canvas):
	var tool_node = null
	if _has_property(canvas, "windrose_tool"):
		tool_node = _oget(canvas, "windrose_tool")
	elif canvas.has_node("Water_Tools/Windrose_Tool"):
		tool_node = canvas.get_node("Water_Tools/Windrose_Tool")
	if typeof(tool_node) != TYPE_OBJECT or tool_node == null or not _has_property(tool_node, "instance"):
		return null
	if _oget(canvas, "current_tool") != tool_node:
		return null
	return _oget(tool_node, "instance")

func _map_windroses(canvas):
	var out = []
	if not canvas.has_node("Water"):
		return out
	var preview = _windrose_preview(canvas)
	for node in canvas.get_node("Water").get_children():
		if node is Node2D and node != preview and _script_path(node).get_file().get_basename() == "windrose":
			out.append(node)
	return out

func _cmd_move_windrose(g, canvas, req):
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not history.has_method("record_move_object"):
		return _err("Wonderdraft changed: the canvas history has no record_move_object")
	var values = {}
	for key in ["x", "y", "to_x", "to_y"]:
		var got = _num_param(req, key, null)
		if not got[0]:
			return _err("x, y, to_x and to_y must be numbers (map pixels)")
		values[key] = got[1]
	if values["to_x"] < 0 or values["to_y"] < 0 or values["to_x"] > float(_oget(g, "map_width")) or values["to_y"] > float(_oget(g, "map_height")):
		return _err("(%s, %s) is outside the map" % [values["to_x"], values["to_y"]])
	var near = []
	for node in _map_windroses(canvas):
		if abs(node.position.x - values["x"]) <= WINDROSE_GRAB and abs(node.position.y - values["y"]) <= WINDROSE_GRAB:
			near.append(node)
	if near.size() != 1:
		return _err("%d windroses within %d pixels of (%s, %s); get_overlays lists them" % [near.size(), WINDROSE_GRAB, values["x"], values["y"]])
	var node = near[0]
	if not node.has_meta("id"):
		return _err("Wonderdraft changed: the windrose has no id")
	var old = node.position
	var new = Vector2(values["to_x"], values["to_y"])
	if old == new:
		return _ok({"x": new.x, "y": new.y, "moved": false})
	node.position = new
	history.record_move_object(node, old, new)
	_mark_modified(g)
	return _ok({"x": new.x, "y": new.y, "moved": true})

func _cmd_add_box(g, canvas, req):
	var rect = _rect_param(req)
	if not rect[0]:
		return _err(rect[1])
	if rect[1].size.x < 16 or rect[1].size.y < 16:
		return _err("a box must be at least 16 x 16 map pixels")
	var map_rect = Rect2(0, 0, float(_oget(g, "map_width")), float(_oget(g, "map_height")))
	if not map_rect.encloses(rect[1]):
		return _err("the box must lie on the map (%s x %s)" % [map_rect.size.x, map_rect.size.y])
	if not canvas.has_node("Boxes"):
		return _err("Wonderdraft changed: no Boxes layer under the canvas")
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not history.has_method("record_create_object"):
		return _err("Wonderdraft changed: the canvas history has no record_create_object")
	var vars = {}
	if req.has("style") and _dget(req, "style", null) != null:
		var style = _dget(req, "style", null)
		if typeof(style) != TYPE_STRING or not _has_property(g, "box_textures") or not _oget(g, "box_textures").has(style):
			return _err("style must be a box name from list_styles")
		vars["texture"] = style
	if req.has("tint") and _dget(req, "tint", null) != null:
		var got_color = _hex_color(_dget(req, "tint", null))
		if not got_color[0]:
			return _err("tint: " + got_color[1])
		vars["tint"] = got_color[1]
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var pressed = _press_tool(canvas, "box")
	if not pressed[0]:
		return _err(pressed[1])
	var tool_node = pressed[1]
	var missing = _missing(tool_node, ["create_box"], ["texture", "tint", "selected", "drag_start_position"])
	if missing != "":
		_reselect(canvas, pressed[2])
		return _err(missing)
	var saved = {}
	for key in vars.keys():
		saved[key] = _oget(tool_node, key)
		tool_node.set(key, vars[key])
	var boxes = canvas.get_node("Boxes")
	var before = boxes.get_child_count()
	tool_node.set("drag_start_position", rect[1].position)
	tool_node.create_box()
	for key in saved.keys():
		tool_node.set(key, saved[key])
	if boxes.get_child_count() != before + 1 or not (boxes.get_child(before) is Control):
		tool_node.set("selected", null)
		_reselect(canvas, pressed[2])
		return _err("Wonderdraft did not add the box")
	var box = boxes.get_child(before)
	box.rect_position = rect[1].position
	box.rect_size = rect[1].size
	history.record_create_object(box)
	tool_node.set("selected", null)
	_reselect(canvas, pressed[2])
	_mark_modified(g)
	return _ok({"rect": [box.rect_position.x, box.rect_position.y, box.rect_size.x, box.rect_size.y], "placed": true})

# Controls whose handler killed Wonderdraft when driven this way, and what
# to use instead.
const UNSAFE_OPTIONS = {"Windrose_Panel/Windrose_Color_Picker": "use add_windrose's color"}
const OPTION_CLASSES = ["HSlider", "VSlider", "SpinBox", "OptionButton", "CheckBox", "CheckButton",
	"Button", "ColorPickerButton", "LineEdit"]

func _cmd_list_panels():
	if not has_node(PANELS_PATH):
		return _err("Wonderdraft changed: no panels at %s" % PANELS_PATH)
	var out = []
	for child in get_node(PANELS_PATH).get_children():
		if child is Container and str(child.name) != "Panel_Buttons":
			out.append({"panel": str(child.name), "visible": child.visible})
	return _ok({"panels": out})

func _panel_param(req):
	var name = _dget(req, "panel", null)
	if typeof(name) != TYPE_STRING or name == "" or name.find("/") >= 0 or name.find(".") >= 0 or name.find(":") >= 0:
		return [false, "panel must be a panel name from list_panels"]
	var path = PANELS_PATH + "/" + name
	if not has_node(path):
		return [false, "no panel %s; see list_panels" % name]
	return [true, get_node(path)]

# The option controls under a panel, depth-first; the engine's own inner
# controls (named @@...) and a SpinBox's LineEdit are skipped.
func _panel_controls(node, base, out):
	for child in node.get_children():
		var name = str(child.name)
		if name.begins_with("@@") or name.begins_with("_"):
			continue
		var path = name if base == "" else base + "/" + name
		if OPTION_CLASSES.has(child.get_class()):
			out.append([path, child])
		if child.get_child_count() > 0 and not (child is SpinBox):
			_panel_controls(child, path, out)

func _control_view(path, control, label):
	var out = {"control": path, "kind": control.get_class(), "visible": control.is_visible_in_tree()}
	if label != "":
		out["label"] = label
	if control is Range:
		out["value"] = control.value
		out["min"] = control.min_value
		out["max"] = control.max_value
	elif control is OptionButton:
		var items = []
		for i in range(control.get_item_count()):
			items.append(control.get_item_text(i))
		out["items"] = items
		out["selected"] = control.get_item_text(control.selected) if control.selected >= 0 else null
	elif control is ColorPickerButton:
		out["value"] = _color_text(control.color)
	elif control is LineEdit:
		out["value"] = control.text
	elif control is BaseButton:
		if control.toggle_mode:
			out["value"] = control.pressed
		out["text"] = control.text
		if control.hint_tooltip != "":
			out["tooltip"] = control.hint_tooltip
	return out

# The Label just before a control, or before the wrapper it sits in, names it.
func _control_label(panel, control):
	var holder = control
	for i in range(2):
		var parent = holder.get_parent()
		var index = holder.get_index()
		if index > 0 and parent.get_child(index - 1) is Label:
			return parent.get_child(index - 1).text
		if parent == panel:
			break
		holder = parent
	return ""

func _cmd_tool_options(req):
	var panel = _panel_param(req)
	if not panel[0]:
		return _err(panel[1])
	var controls = []
	_panel_controls(panel[1], "", controls)
	var out = []
	for item in controls:
		out.append(_control_view(item[0], item[1], _control_label(panel[1], item[1])))
	return _ok({"panel": str(panel[1].name), "visible": panel[1].visible, "controls": out})

func _cmd_set_tool_option(req):
	var panel = _panel_param(req)
	if not panel[0]:
		return _err(panel[1])
	var path = _dget(req, "control", null)
	if typeof(path) != TYPE_STRING or path == "" or path.find(".") >= 0 or path.find(":") >= 0 or path.begins_with("/"):
		return _err("control must be a control path from tool_options")
	if not panel[1].has_node(path):
		return _err("no control %s in %s; see tool_options" % [path, panel[1].name])
	var control = panel[1].get_node(path)
	if UNSAFE_OPTIONS.has(str(panel[1].name) + "/" + path):
		return _err("%s can't be set this way (it killed Wonderdraft in testing); %s" % [path, UNSAFE_OPTIONS[str(panel[1].name) + "/" + path]])
	if not OPTION_CLASSES.has(control.get_class()):
		return _err("%s is a %s, not an option control" % [path, control.get_class()])

	if not panel[1].visible:
		return _err("%s is not showing; select its tool first (select_tool)" % panel[1].name)
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	if _input_queue.size() > 0:
		return _err("Wonderdraft is carving; try again when it finishes")

	var popup = null
	if control is ColorPickerButton and _hex_color_alpha(_dget(req, "value", null))[0]:
		popup = control.get_popup()
		popup.emit_signal("about_to_show")
	var problem = _apply_option(control, path, _dget(req, "value", null))
	if problem != "":
		return _err(problem)
	if popup != null:
		popup.emit_signal("popup_hide")
	if control is Range and not (control is SpinBox) and _has_signal(control.get_parent(), "edit_completed"):
		control.get_parent().emit_signal("edit_completed", control.value)
	return _ok(_control_view(path, control, ""))

# Set one option control as a user does and run its handler; "" or the problem.
func _apply_option(control, path, value):
	if control is Range:
		if typeof(value) != TYPE_INT and typeof(value) != TYPE_REAL:
			return ("%s takes a number from %s to %s" % [path, control.min_value, control.max_value])
		if float(value) < control.min_value or float(value) > control.max_value:
			return ("%s takes a number from %s to %s" % [path, control.min_value, control.max_value])
		control.value = float(value)
	elif control is OptionButton:
		var index = -1
		for i in range(control.get_item_count()):
			if typeof(value) == TYPE_STRING and control.get_item_text(i) == value:
				index = i
		if index < 0:
			return ("%s takes one of its items; see tool_options" % path)
		control.select(index)
		control.emit_signal("item_selected", index)
	elif control is ColorPickerButton:
		var got = _hex_color_alpha(value)
		if not got[0]:
			return ("%s takes a colour \"#rrggbb\" or \"#rrggbbaa\"" % path)
		control.color = got[1]
		control.emit_signal("color_changed", got[1])
	elif control is LineEdit:
		if typeof(value) != TYPE_STRING or value.length() > 500:
			return ("%s takes text (up to 500 characters)" % path)
		control.text = value
		control.emit_signal("text_changed", value)
		control.emit_signal("text_entered", value)
	elif control is BaseButton:
		if control.toggle_mode:
			if typeof(value) != TYPE_BOOL:
				return ("%s takes true or false" % path)
			_set_toggle(control, value)
		else:
			control.emit_signal("pressed")
	return ""

# "#rrggbbaa" (Godot 3's to_html(true) gives aarrggbb).
func _color_text(color):
	return "#" + color.to_html(false) + ("%02x" % int(round(color.a * 255)))

# [true, Color] for "#rrggbb" or "#rrggbbaa", else [false, message].
func _hex_color_alpha(value):
	if typeof(value) == TYPE_STRING and value.length() == 9:
		var base = _hex_color(value.substr(0, 7))
		var alpha = value.substr(7, 2)
		if base[0] and _hex_color("#" + alpha + "0000")[0]:
			var color = base[1]
			color.a = ("0x" + alpha).hex_to_int() / 255.0
			return [true, color]
		return [false, "color must be \"#rrggbb\" or \"#rrggbbaa\""]
	return _hex_color(value)

func _symbols_in(g, canvas, rect, texture, ids = null):
	var out = []
	var skipped = 0
	var wanted = {}
	if ids != null:
		for id in ids:
			wanted[int(id)] = true
	for node in canvas.get_node("Sprites").get_children():
		if rect != null and not _item_inside("symbols", node, rect):
			continue
		if ids != null and (not _has_property(node, "id") or not wanted.has(int(_oget(node, "id")))):
			continue
		if texture != null:
			var sprite = _sprite_child(node)
			if sprite == null or sprite.texture == null or sprite.texture.resource_path != texture:
				continue
		if not _symbol_editable(g, node):
			skipped += 1
			continue
		out.append(node)
	return [out, skipped]

func _cmd_edit_symbols(g, canvas, req):
	if not canvas.has_node("Sprites"):
		return _err("Wonderdraft changed: no Sprites layer under the canvas")
	var rect = _rect_param(req)
	if not rect[0]:
		return _err(rect[1])
	var texture = _dget(req, "texture", null)
	if texture != null and typeof(texture) != TYPE_STRING:
		return _err("texture must be a texture path from list_symbols")
	var ops = []
	if req.has("rotate_by") and _dget(req, "rotate_by", null) != null:
		var r = _num_param(req, "rotate_by", 0)
		if not r[0] or r[1] < -360 or r[1] > 360:
			return _err("rotate_by must be degrees from -360 to 360")
		ops.append(["change_rotation", [r[1]]])
	var reset = _bool_param(req, "reset_rotation", false)
	var flip = _bool_param(req, "mirror", false)
	if not reset[0]:
		return _err(reset[1])
	if not flip[0]:
		return _err(flip[1])
	if reset[1]:
		ops.push_front(["reset_rotation", []])
	if flip[1]:
		ops.append(["mirror", []])
	if req.has("scale") and _dget(req, "scale", null) != null:
		var s = _num_param(req, "scale", 1)
		if not s[0]:
			return _err("scale must be a number")
		var in_limits = _scale_in_limits(canvas, s[1], "scale")
		if not in_limits[0]:
			return _err(in_limits[1])
		ops.append(["override_scale", [s[1]]])
	if req.has("layer_by") and _dget(req, "layer_by", null) != null:
		var l = _num_param(req, "layer_by", 0)
		if not l[0] or l[1] != floor(l[1]) or abs(l[1]) > MAX_LAYER:
			return _err("layer_by must be a whole number from -%d to %d" % [MAX_LAYER, MAX_LAYER])
		ops.append(["adjust_z_index", [int(l[1])]])
	if req.has("move_by") and _dget(req, "move_by", null) != null:
		var m = _dget(req, "move_by", null)
		var ok = typeof(m) == TYPE_ARRAY and m.size() == 2
		if ok:
			for v in m:
				if typeof(v) != TYPE_INT and typeof(v) != TYPE_REAL:
					ok = false
		if not ok:
			return _err("move_by must be [dx, dy] in map pixels")
		ops.append(["nudge", [Vector2(float(m[0]), float(m[1]))]])
	var recolor = null
	if req.has("colors") and _dget(req, "colors", null) != null:
		var got_colors = _three_colors(_dget(req, "colors", null))
		if not got_colors[0]:
			return _err(got_colors[1])
		recolor = got_colors[1]
	if ops.size() == 0 and recolor == null:
		return _err("pass at least one of rotate_by, reset_rotation, mirror, scale, layer_by, move_by, colors")
	var found = _symbols_in(g, canvas, rect[1], texture)
	var chosen = found[0]
	if recolor != null:
		# Only colourable symbols take colours; the rest are left alone.
		var colourable = []
		for node in chosen:
			if _symbol_color_mode(node) > 0:
				colourable.append(node)
		if ops.size() == 0:
			chosen = colourable
	if chosen.size() == 0:
		return _ok(_with_skipped({"edited": 0, "steps": 0}, found[1]))
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var pressed = _press_tool(canvas, "move_symbol")
	if not pressed[0]:
		return _err(pressed[1])
	var tool_node = pressed[1]
	for op in ops:
		if not tool_node.has_method(op[0]):
			_reselect(canvas, pressed[2])
			return _err("Wonderdraft changed: the symbol move tool has no %s" % op[0])
	if recolor != null and (not tool_node.has_method("change_custom_color") or not tool_node.has_method("record_custom_colors_change")):
		_reselect(canvas, pressed[2])
		return _err("Wonderdraft changed: the symbol move tool has no change_custom_color")
	if not _has_property(tool_node, "selected"):
		_reselect(canvas, pressed[2])
		return _err("Wonderdraft changed: the symbol move tool has no selected")
	var selected = {}
	for node in chosen:
		selected[node] = true
	tool_node.set("selected", selected)
	for op in ops:
		tool_node.callv(op[0], op[1])
	var recolored = 0
	if recolor != null:
		recolored = _recolor_symbols(tool_node, chosen, recolor)
		if typeof(recolored) == TYPE_STRING:
			tool_node.set("selected", {})
			_reselect(canvas, pressed[2])
			return _err(recolored)
	_clear_move_selection(tool_node)
	_reselect(canvas, pressed[2])
	_mark_modified(g)
	var steps = ops.size()
	if recolor != null and recolored > 0:
		steps += 1
	return _ok(_with_skipped({"edited": chosen.size(), "steps": steps, "recolored": recolored}, found[1]))

# A reply with "skipped" (hidden or locked symbols left alone) when any were.
func _with_skipped(out, skipped):
	if skipped > 0:
		out["skipped"] = skipped
		out["skipped_why"] = "on a hidden or locked symbol layer (Symbol Layers), as Wonderdraft's move tool leaves them"
	return out

func _clear_move_selection(tool_node):
	tool_node.set("selected", {})
	if tool_node.has_method("update_ui"):
		tool_node.update_ui()

func _recolor_symbols(tool_node, nodes, colors):
	if not tool_node.has_method("change_custom_color") or not tool_node.has_method("record_custom_colors_change"):
		return "Wonderdraft changed: the symbol move tool has no change_custom_color"
	var selected = {}
	for node in nodes:
		if _symbol_color_mode(node) > 0:
			selected[node] = true
	if selected.size() == 0:
		return 0
	tool_node.set("selected", selected)
	for i in range(3):
		tool_node.change_custom_color(i, colors[i])
	tool_node.record_custom_colors_change()
	return selected.size()

# A placed symbol's custom colour mode (0 when it takes none).
func _symbol_color_mode(node):
	var mode = null
	if _has_property(node, "custom_color_mode"):
		mode = _oget(node, "custom_color_mode")
	elif node.has_method("save"):
		var data = node.save()
		if typeof(data) == TYPE_DICTIONARY:
			mode = _dget(data, "custom_color_mode", null)
	if typeof(mode) == TYPE_INT or typeof(mode) == TYPE_REAL:
		return int(mode)
	return 0

const SINGLE_DELETES = {
	"regions": ["Territories", "edit_territory", "selected", "delete_selected"],
	"windroses": ["Water", "move_windrose", "highlighted", "delete"],
	"boxes": ["Boxes", "box", "selected", "delete"],
}

func _single_inside(kind, node, rect):
	if kind == "regions":
		return _item_inside("paths", node, rect) and _has_property(node, "_color")
	if kind == "windroses":
		return node is Node2D and _script_path(node).get_file().get_basename() == "windrose" and _area_has(rect, node.position)
	return node is Control and _area_has(rect, node.rect_position + node.rect_size / 2)

func _delete_singles(g, canvas, kind, rect):
	var spec = SINGLE_DELETES[kind]
	if not canvas.has_node(spec[0]):
		return _err("Wonderdraft changed: no %s layer under the canvas" % spec[0])
	var chosen = []

	var preview = _windrose_preview(canvas) if kind == "windroses" else null
	for node in canvas.get_node(spec[0]).get_children():
		if node != preview and _single_inside(kind, node, rect):
			chosen.append(node)
	if chosen.size() == 0:
		return _ok({"deleted": 0})
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var pressed = _press_tool(canvas, spec[1])
	if not pressed[0]:
		return _err(pressed[1])
	# The region tool keeps its selection on the Territories layer itself.
	var holder = canvas.get_node("Territories") if kind == "regions" else pressed[1]
	if not holder.has_method(spec[3]) or not _has_property(holder, spec[2]):
		_reselect(canvas, pressed[2])
		return _err("Wonderdraft changed: the %s tool has no %s or %s" % [spec[1], spec[3], spec[2]])

	var windrose_tool = null
	if kind == "windroses":
		windrose_tool = _oget(holder, "windrose_tool") if _has_property(holder, "windrose_tool") else null
		if typeof(windrose_tool) != TYPE_OBJECT or windrose_tool == null or not _has_property(windrose_tool, "instance"):
			_reselect(canvas, pressed[2])
			return _err("Wonderdraft changed: the windrose move tool has no windrose_tool.instance")
	var own_instance = _oget(windrose_tool, "instance") if windrose_tool != null else null
	var done = 0
	for node in chosen:
		holder.set(spec[2], node)
		if windrose_tool != null:
			windrose_tool.set("instance", node)
		holder.call(spec[3])
		done += 1
	holder.set(spec[2], null)

	if windrose_tool != null:
		windrose_tool.set("instance", null if chosen.has(own_instance) else own_instance)
	_reselect(canvas, pressed[2])
	_mark_modified(g)
	return _ok({"deleted": done})

func _cmd_app_lists(g):
	var out = {}
	for key in ["recently_opened", "default_packs", "custom_packs"]:
		var value = _oget(g, key) if _has_property(g, key) else null
		var items = []
		if typeof(value) == TYPE_ARRAY:
			for item in value:
				items.append(str(item))
		out[key] = items
	return _ok(out)

func _cmd_get_overlays(canvas):
	var out = {"windroses": [], "boxes": []}
	for node in _map_windroses(canvas):
		out["windroses"].append({"x": node.position.x, "y": node.position.y})
	if canvas.has_node("Water"):
		var water = canvas.get_node("Water")
		if _has_property(water, "h"):
			out["water"] = {"hue": _oget(water, "h"), "saturation": _oget(water, "s"),
				"value": _oget(water, "v"), "stain": _oget(water, "stain")}
	if canvas.has_node("Boxes"):
		for node in canvas.get_node("Boxes").get_children():
			if node is Control:
				out["boxes"].append({"x": node.rect_position.x, "y": node.rect_position.y,
					"w": node.rect_size.x, "h": node.rect_size.y})
	if canvas.has_node(OVERLAY_TOOLS_PATH + "/Grid_Tool"):
		var grid = canvas.get_node(OVERLAY_TOOLS_PATH + "/Grid_Tool")
		if _has_property(grid, "pattern") and _has_property(grid, "color"):
			out["grid"] = _grid_view({"pattern": _oget(grid, "pattern"), "layer": _oget(grid, "layer"),
				"size": _oget(grid, "size"), "line_width": _oget(grid, "line_width"), "color": _oget(grid, "color")})
	if canvas.has_node(OVERLAY_TOOLS_PATH + "/Frame_Tool") and canvas.get_node(OVERLAY_TOOLS_PATH + "/Frame_Tool").has_method("save"):
		var data = canvas.get_node(OVERLAY_TOOLS_PATH + "/Frame_Tool").save()
		if typeof(data) == TYPE_DICTIONARY and data.has("tint"):
			out["frame"] = _frame_view(data)
	# The scale bar, or null when the map has none (its save() is null then).
	if canvas.has_node(OVERLAY_TOOLS_PATH + "/Scale_Creator") and canvas.get_node(OVERLAY_TOOLS_PATH + "/Scale_Creator").has_method("save"):
		var bar = canvas.get_node(OVERLAY_TOOLS_PATH + "/Scale_Creator").save()
		out["scale_bar"] = _scale_view(bar) if bar != null else null
	return _ok(out)

const THEME_DIALOG_PATH = "/root/Editor/Theme_Dialog"

func _theme_names(dialog):
	var options = dialog.get_node("VBoxContainer/OptionButton")
	if options.get_item_count() == 0:
		dialog.emit_signal("about_to_show")
	var out = []
	for i in range(options.get_item_count()):
		out.append(options.get_item_text(i))
	return out

func _cmd_apply_theme(g, req):
	if not has_node(THEME_DIALOG_PATH) or not get_node(THEME_DIALOG_PATH).has_node("VBoxContainer/OptionButton") or not get_node(THEME_DIALOG_PATH).has_node("VBoxContainer/HBoxContainer/Apply_Button"):
		return _err("Wonderdraft changed: no Theme_Dialog with an OptionButton and Apply_Button")
	var dialog = get_node(THEME_DIALOG_PATH)
	if not _has_property(dialog, "apply_filters") or typeof(_oget(dialog, "apply_filters")) != TYPE_DICTIONARY:
		return _err("Wonderdraft changed: the theme dialog has no apply_filters")
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var names = _theme_names(dialog)
	var name = _dget(req, "theme", null)
	if typeof(name) != TYPE_STRING or not names.has(name):
		return _err("theme must be one of: %s" % PoolStringArray(names).join(", "))
	var filters = _oget(dialog, "apply_filters")
	var parts = _dget(req, "parts", null)
	if parts != null:
		if typeof(parts) != TYPE_ARRAY or parts.size() == 0:
			return _err("parts must be a list of: %s" % PoolStringArray(filters.keys()).join(", "))
		for part in parts:
			if typeof(part) != TYPE_STRING or not filters.has(part):
				return _err("parts must be a list of: %s" % PoolStringArray(filters.keys()).join(", "))
	var saved = {}
	for key in filters.keys():
		var box = filters[key]
		if typeof(box) == TYPE_OBJECT and box != null and box is BaseButton:
			saved[key] = box.pressed
			if parts != null:
				box.pressed = parts.has(key)
	dialog.popup_centered()
	var options = dialog.get_node("VBoxContainer/OptionButton")
	options.select(names.find(name))
	dialog.get_node("VBoxContainer/HBoxContainer/Apply_Button").emit_signal("pressed")
	dialog.hide()
	for key in saved.keys():
		filters[key].pressed = saved[key]
	_mark_modified(g)
	_unrecorded_changes = true
	var applied = []
	for key in saved.keys():
		if (parts != null and parts.has(key)) or (parts == null and saved[key]):
			applied.append(key)
	return _ok({"theme": name, "parts": applied})

func _unsaved_work(g, canvas):
	if _oget(g, "is_modified") != true:
		return false
	if _oget(g, "map_file_path") != null:
		return true
	if _unrecorded_changes:
		return true
	var history = _oget(canvas, "history")
	if typeof(history) == TYPE_OBJECT and history != null and _has_property(history, "records") and history.records.size() > 0:
		return true
	return not _untouched_made_map(g, canvas)

# The map new_map made: {"old": the old map's history id, "w", "h", "history":
# its own history id once seen (0 until then), "config": the user's New Map
# defaults to put back}.
var _made_map = {}

func _adopt_made_map(g, canvas):
	if _made_map.empty() or _made_map["history"] != 0 or not _map_open() or _busy(g) != "":
		return
	var id = _history_id(canvas)
	if id == 0 or id == _made_map["old"]:
		return
	if int(_oget(g, "map_width")) != _made_map["w"] or int(_oget(g, "map_height")) != _made_map["h"]:
		return
	_made_map["history"] = id
	var config = _oget(g, "config") if _has_property(g, "config") else null
	if typeof(config) == TYPE_OBJECT and config != null and config is ConfigFile:
		for key in _made_map["config"].keys():
			config.set_value("Interface", key, _made_map["config"][key])

func _untouched_made_map(g, canvas):
	_adopt_made_map(g, canvas)
	if _made_map.empty() or _made_map["history"] == 0 or _history_id(canvas) != _made_map["history"]:
		return false
	return int(_oget(g, "map_width")) == _made_map["w"] and int(_oget(g, "map_height")) == _made_map["h"]

const NEW_MAP_DIALOG = "/root/Editor/New_Map_Dialog"
const NEW_MAP_BOX = "/root/Editor/New_Map_Dialog/Margins/Tabs/Settings/Box"
const NEW_MAP_SIZE_BOXES = "CenterContainer/HBoxContainer/GridContainer/SpinBox_"
const MIN_MAP_SIZE = 512
const MAX_MAP_SIZE = 8192

func _size_params(req):
	var w = _num_param(req, "width", null)
	var h = _num_param(req, "height", null)
	if not w[0] or not h[0] or w[1] != floor(w[1]) or h[1] != floor(h[1]):
		return [false, "width and height must be whole numbers of map pixels"]
	if w[1] < MIN_MAP_SIZE or w[1] > MAX_MAP_SIZE or h[1] < MIN_MAP_SIZE or h[1] > MAX_MAP_SIZE:
		return [false, "width and height must be from %d to %d" % [MIN_MAP_SIZE, MAX_MAP_SIZE]]
	return [true, int(w[1]), int(h[1])]

func _cmd_new_map(g, canvas, req):
	var size = _size_params(req)
	if not size[0]:
		return _err(size[1])
	if _map_open() and _unsaved_work(g, canvas):
		if _oget(g, "map_file_path") == null:
			return _err("the open map has never been saved and may have changes; save it first (a new map replaces it)")
		return _err("the open map has unsaved changes; save it first (a new map replaces it)")
	if not has_node(NEW_MAP_DIALOG) or not has_node(NEW_MAP_BOX + "/Button_Container/OK_Button"):
		return _err("Wonderdraft changed: no New Map dialog")
	var dialog = get_node(NEW_MAP_DIALOG)
	var box = get_node(NEW_MAP_BOX)
	for path in [NEW_MAP_SIZE_BOXES + "Width", NEW_MAP_SIZE_BOXES + "Height", "Theme_Options"]:
		if not box.has_node(path):
			return _err("Wonderdraft changed: no %s in the New Map dialog" % path)
	var missing = _missing(g, [], ["owl_mode"])
	if missing != "":
		return _err(missing)
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var owl = _bool_param(req, "owl", false)
	if not owl[0]:
		return _err(owl[1])
	var old_history = _oget(canvas, "history")
	var previous_owl = _oget(g, "owl_mode")
	var defaults = {}
	var config = _oget(g, "config") if _has_property(g, "config") else null
	if typeof(config) == TYPE_OBJECT and config != null and config is ConfigFile:
		for key in ["default_map_width", "default_map_height", "default_theme"]:
			defaults[key] = config.get_value("Interface", key, null)

	g.set("owl_mode", owl[1])
	dialog.popup_centered()
	var themes = box.get_node("Theme_Options")
	var theme = _dget(req, "theme", null)
	if theme != null:
		var names = []
		for i in range(themes.get_item_count()):
			names.append(themes.get_item_text(i))
		if typeof(theme) != TYPE_STRING or not names.has(theme):
			dialog.hide()
			g.set("owl_mode", previous_owl)
			return _err("theme must be one of: %s" % PoolStringArray(names).join(", "))
		themes.select(names.find(theme))
	if box.has_node("CenterContainer/HBoxContainer/Linked_Aspect_Button"):
		_set_toggle(box.get_node("CenterContainer/HBoxContainer/Linked_Aspect_Button"), false)

	var width_box = box.get_node(NEW_MAP_SIZE_BOXES + "Width")
	var height_box = box.get_node(NEW_MAP_SIZE_BOXES + "Height")
	width_box.value = size[1]
	height_box.value = size[2]
	if int(width_box.value) != size[1] or int(height_box.value) != size[2]:
		var got = "%dx%d" % [int(width_box.value), int(height_box.value)]
		dialog.hide()
		g.set("owl_mode", previous_owl)
		return _err("New Map took %s instead of %dx%d; nothing was made" % [got, size[1], size[2]])
	box.get_node("Button_Container/OK_Button").emit_signal("pressed")
	_unrecorded_changes = false
	_made_map = {"old": old_history.get_instance_id() if typeof(old_history) == TYPE_OBJECT and old_history != null else 0,
		"w": size[1], "h": size[2], "history": 0, "config": defaults}
	return _ok({"width": size[1], "height": size[2], "theme": themes.get_item_text(themes.selected) if themes.selected >= 0 else null,
		"creating": true, "owl": owl[1], "old_history": _made_map["old"]})

const RESIZE_BOX = "/root/Editor/Resize_Map_Dialog/MarginContainer/VBoxContainer"
const ANCHORS = ["top_left", "top", "top_right", "left", "center", "right", "bottom_left", "bottom", "bottom_right"]

func _cmd_resize_map(g, canvas, req):
	var size = _size_params(req)
	if not size[0]:
		return _err(size[1])
	var anchor = _dget(req, "anchor", "center")
	if typeof(anchor) != TYPE_STRING or not ANCHORS.has(anchor):
		return _err("anchor must be one of: %s" % PoolStringArray(ANCHORS).join(", "))
	var scale = _bool_param(req, "scale", false)
	if not scale[0]:
		return _err(scale[1])

	if scale[1]:
		var keep_h = float(size[1]) * float(_oget(g, "map_height")) / float(_oget(g, "map_width"))
		if abs(size[2] - keep_h) > 1.0:
			return _err("scale=true must keep the map's shape: for width %d the height is %d (Wonderdraft scales symbols, labels and paths by the width alone)" % [size[1], int(round(keep_h))])
	if _unsaved_work(g, canvas):
		return _err("the map has unsaved changes; save it first (a resize can't be undone and clears the undo history)")
	if not has_node(RESIZE_BOX):
		return _err("Wonderdraft changed: no Resize Map dialog")
	var box = get_node(RESIZE_BOX)
	var anchor_path = "CenterContainer2/Anchor_Container/Button" + ("" if anchor == "top_left" else str(ANCHORS.find(anchor) + 1))
	for path in ["CenterContainer/HBoxContainer/GridContainer/SpinBox_Width", "CenterContainer/HBoxContainer/GridContainer/SpinBox_Height", "CenterContainer/HBoxContainer/Linked_Aspect_Button", "Scale_Map_CheckButton", anchor_path, "Button_Container/OK_Button"]:
		if not box.has_node(path):
			return _err("Wonderdraft changed: no %s in the Resize Map dialog" % path)
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var dialog = get_node("/root/Editor/Resize_Map_Dialog")
	dialog.popup_centered()
	var linked = box.get_node("CenterContainer/HBoxContainer/Linked_Aspect_Button")
	_set_toggle(linked, false)
	var scale_button = box.get_node("Scale_Map_CheckButton")
	_set_toggle(scale_button, scale[1])
	box.get_node("CenterContainer/HBoxContainer/GridContainer/SpinBox_Width").value = size[1]
	box.get_node("CenterContainer/HBoxContainer/GridContainer/SpinBox_Height").value = size[2]
	box.get_node(anchor_path).emit_signal("pressed")
	box.get_node("Button_Container/OK_Button").emit_signal("pressed")
	if dialog.visible:
		dialog.hide()
	return _ok({"width": _oget(g, "map_width"), "height": _oget(g, "map_height"), "anchor": anchor, "scale": scale[1]})

const LAYER_TOGGLES_PATH = "/root/Editor/VBoxContainer/HBoxContainer/Tools_Panel/Tools_Sort/GridContainer"
const LAYER_TOGGLES = {"water": "Water_Vis", "land": "Land_Vis", "paths": "Paths_Vis", "symbols": "Symbols_Vis",
	"regions": "Territories_Vis", "labels": "Labels_Vis", "overlay": "Overlay_Vis"}

# Select one of Wonderdraft's tools as its toolbar button does, and leave it
# selected with its panel showing (for set_tool_option, or to hand back to the
# user).
func _cmd_select_tool(canvas, req):
	var tool_name = _dget(req, "tool", null)
	if typeof(tool_name) != TYPE_STRING or not INPUT_TOOLS.has(tool_name):
		return _err("tool must be one of: %s" % PoolStringArray(INPUT_TOOLS.keys()).join(", "))
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var pressed = _press_tool(canvas, tool_name)
	_forget_panels()
	if not pressed[0]:
		return _err(pressed[1])
	return _ok({"tool": tool_name})

func _cmd_set_layers(req):
	if not has_node(LAYER_TOGGLES_PATH):
		return _err("Wonderdraft changed: no layer checkboxes at %s" % LAYER_TOGGLES_PATH)
	var holder = get_node(LAYER_TOGGLES_PATH)
	var wanted = _dget(req, "layers", {})
	if typeof(wanted) != TYPE_DICTIONARY:
		return _err("layers must be an object {layer: true/false}")
	for key in wanted.keys():
		if not LAYER_TOGGLES.has(key) or typeof(wanted[key]) != TYPE_BOOL:
			return _err("layers takes true/false for: %s" % PoolStringArray(LAYER_TOGGLES.keys()).join(", "))
		if not holder.has_node(LAYER_TOGGLES[key]):
			return _err("Wonderdraft changed: no %s checkbox" % LAYER_TOGGLES[key])
	for key in wanted.keys():
		_set_toggle(holder.get_node(LAYER_TOGGLES[key]), wanted[key])
	if wanted.size() > 0:
		_unrecorded_changes = true
	var out = {}
	for key in LAYER_TOGGLES.keys():
		if holder.has_node(LAYER_TOGGLES[key]):
			out[key] = holder.get_node(LAYER_TOGGLES[key]).pressed
	return _ok({"layers": out})

const SCALE_NUMBERS = ["none", "ends", "every_other", "all"]
const SCALE_FONTS_PATH = "Scale_Creator_Scroll/Margin/Scale_Creator_Panel/Font_Options"

func _scale_view(data):
	if typeof(data) != TYPE_DICTIONARY:
		return null
	var out = {}
	for key in ["segments", "line_width", "segment_distance", "font", "font_size", "units", "outline_width"]:
		if data.has(key):
			out[key] = data[key]
	if data.has("position") and typeof(data["position"]) == TYPE_VECTOR2:
		out["x"] = data["position"].x
		out["y"] = data["position"].y
	if data.has("size") and typeof(data["size"]) == TYPE_VECTOR2:
		out["width"] = data["size"].x
		out["height"] = data["size"].y
	if data.has("numbers_display") and int(data["numbers_display"]) >= 0 and int(data["numbers_display"]) < SCALE_NUMBERS.size():
		out["numbers"] = SCALE_NUMBERS[int(data["numbers_display"])]
	return out

func _cmd_set_scale_bar(g, canvas, req):
	var path = OVERLAY_TOOLS_PATH + "/Scale_Creator"
	if not canvas.has_node(path):
		return _err("Wonderdraft changed: no %s under the canvas" % path)
	var scale = canvas.get_node(path)
	var missing = _missing(scale, ["save", "load_data", "clear"], ["segments", "size", "line_width", "segment_distance", "numbers_display", "font", "font_size", "units", "colors", "font_color", "outline_color", "outline_width"])
	if missing != "":
		return _err(missing)
	var old = scale.save()
	var remove = _bool_param(req, "remove", false)
	if not remove[0]:
		return _err(remove[1])
	if remove[1]:
		if old == null:
			return _ok({"scale_bar": null, "previous": null})
		scale.clear()
		_sync_scale_panel(null)
		_unrecorded_changes = true
		_mark_modified(g)
		return _ok({"scale_bar": null, "previous": _scale_view(old)})
	var data = {}
	if typeof(old) == TYPE_DICTIONARY:
		data = _dict_copy(old)
	else:
		data = {"position": Vector2(float(_oget(g, "map_width")) / 2, float(_oget(g, "map_height")) / 2), "rotation": 0}
		for key in ["segments", "size", "line_width", "segment_distance", "numbers_display", "font", "font_size", "units", "colors", "font_color", "outline_color", "outline_width"]:
			data[key] = _oget(scale, key)
	var numbers = {"segments": [1, 32], "line_width": [2, 8], "segment_distance": [0.1, 10000], "font_size": [8, 256],
		"outline_width": [0, 32], "width": [64, 2048], "height": [4, 256]}
	for key in numbers.keys():
		if req.has(key) and _dget(req, key, null) != null:
			var got = _num_param(req, key, 0)
			if not got[0] or got[1] < numbers[key][0] or got[1] > numbers[key][1]:
				return _err("%s must be a number from %s to %s" % [key, numbers[key][0], numbers[key][1]])
			if ["segments", "line_width", "font_size", "outline_width"].has(key) and got[1] != floor(got[1]):
				return _err("%s must be a whole number" % key)
			if key == "width":
				data["size"] = Vector2(got[1], data["size"].y)
			elif key == "height":
				data["size"] = Vector2(data["size"].x, got[1])
			elif key == "segment_distance":
				data[key] = got[1]
			else:
				data[key] = int(got[1])
	if req.has("x") or req.has("y"):
		var x = _num_param(req, "x", data["position"].x)
		var y = _num_param(req, "y", data["position"].y)
		if not x[0] or not y[0] or x[1] < 0 or y[1] < 0 or x[1] > float(_oget(g, "map_width")) or y[1] > float(_oget(g, "map_height")):
			return _err("x and y must be map pixels inside the map")
		data["position"] = Vector2(x[1], y[1])
	if req.has("units") and _dget(req, "units", null) != null:
		var units = _dget(req, "units", null)
		if typeof(units) != TYPE_STRING or units.length() > 40:
			return _err("units must be text up to 40 characters")
		data["units"] = units
	if req.has("numbers") and _dget(req, "numbers", null) != null:
		var shown = _dget(req, "numbers", null)
		if typeof(shown) != TYPE_STRING or not SCALE_NUMBERS.has(shown):
			return _err("numbers must be one of: %s" % PoolStringArray(SCALE_NUMBERS).join(", "))
		data["numbers_display"] = SCALE_NUMBERS.find(shown)
	if req.has("font") and _dget(req, "font", null) != null:
		var font = _dget(req, "font", null)
		var fonts = []
		if has_node(PANELS_PATH + "/" + SCALE_FONTS_PATH):
			var options = get_node(PANELS_PATH + "/" + SCALE_FONTS_PATH)
			for i in range(options.get_item_count()):
				fonts.append(options.get_item_text(i))
		if typeof(font) != TYPE_STRING or not fonts.has(font):
			return _err("font must be one of: %s" % PoolStringArray(fonts).join(", "))
		data["font"] = font
	for key in ["font_color", "outline_color"]:
		if req.has(key) and _dget(req, key, null) != null:
			var got_color = _hex_color(_dget(req, key, null))
			if not got_color[0]:
				return _err("%s: %s" % [key, got_color[1]])
			data[key] = got_color[1]
	if req.has("colors") and _dget(req, "colors", null) != null:
		var raw = _dget(req, "colors", null)
		if typeof(raw) != TYPE_ARRAY or raw.size() != 3:
			return _err("colors must be three \"#rrggbb\" colours (the bar's alternating segments and outline)")
		var colors = []
		for value in raw:
			var got_color = _hex_color(value)
			if not got_color[0]:
				return _err("colors: " + got_color[1])
			colors.append(got_color[1])
		data["colors"] = colors
	scale.clear()
	scale.load_data(data)
	_sync_scale_panel(data)
	_unrecorded_changes = true
	_mark_modified(g)
	return _ok({"scale_bar": _scale_view(scale.save()), "previous": _scale_view(old)})

const SCALE_PANEL = "Scale_Creator_Scroll/Margin/Scale_Creator_Panel"

func _sync_scale_panel(data):
	if not has_node(PANELS_PATH + "/" + SCALE_PANEL):
		return
	var panel = get_node(PANELS_PATH + "/" + SCALE_PANEL)
	if typeof(data) == TYPE_DICTIONARY:
		var values = {"Segments_Spin_Slider/Slider": data["segments"], "Segments_Spin_Slider/SpinBox": data["segments"],
			"Line_Width_Spin_Slider/Slider": data["line_width"], "Line_Width_Spin_Slider/SpinBox": data["line_width"],
			"Segment_Distance_SpinBox": data["segment_distance"], "Scale_Number_Options": int(data["numbers_display"]),
			"Font_Settings/Font_Size_SpinBox": data["font_size"], "Font_Settings/Font_Color_Picker": data["font_color"],
			"Font_Outline_Settings/Font_Outline_Width_SpinBox": data["outline_width"],
			"Font_Outline_Settings/Font_Outline_Color_Picker": data["outline_color"]}
		if typeof(data["size"]) == TYPE_VECTOR2:
			values["Size_Container/Width_SpinBox"] = data["size"].x
			values["Size_Container/Height_SpinBox"] = data["size"].y
		if typeof(data["colors"]) == TYPE_ARRAY and data["colors"].size() == 3:
			for i in range(3):
				values["Custom_Colors_Container/ColorPickerButton_%d" % (i + 1)] = data["colors"][i]
		if panel.has_node("Font_Options"):
			var index = _option_items(panel.get_node("Font_Options")).find(str(data["font"]))
			if index >= 0:
				values["Font_Options"] = index
		_sync_panel(SCALE_PANEL, values)
	if panel.has_method("update_buttons"):
		panel.update_buttons()

const TRACE_OPTIONS = {"opacity": "Opacity_Spin_Slider/Slider", "scale": "Scale_Spin_Slider/Slider",
	"rotation": "Rotation_Spin_Slider/Slider", "blend": "Blend_OptionButton", "sorting": "Sort_OptionButton"}
const TRACE_BLENDS = {"normal": "Normal", "additive": "Additive"}
const TRACE_SORTS = {"below_land": "Below Landmass", "above_land": "Just Above Landmass", "top": "Above Everything"}

func _cmd_set_trace_image(g, canvas, req):
	var tool_path = OVERLAY_TOOLS_PATH + "/Trace_Tool"
	var panel_path = PANELS_PATH + "/Trace_Panel"
	if not canvas.has_node(tool_path) or not has_node(panel_path):
		return _err("Wonderdraft changed: no Trace_Tool or Trace_Panel")
	var trace = canvas.get_node(tool_path)
	if not trace.has_method("set_file") or not trace.has_method("save"):
		return _err("Wonderdraft changed: the trace tool has no set_file or save")
	var panel = get_node(panel_path)
	var clear = _bool_param(req, "clear", false)
	if not clear[0]:
		return _err(clear[1])
	var path = _dget(req, "path", null)
	if clear[1] and path != null:
		return _err("pass path or clear, not both")
	if path != null:
		if typeof(path) != TYPE_STRING:
			return _err("path must be a local image path")
		path = path.replace("\\", "/")
		var bad = _local_path_error(path, [".png", ".jpg", ".jpeg", ".webp"])
		if bad != "":
			return _err(bad)
		if not File.new().file_exists(path):
			return _err("%s does not exist" % path)
	if clear[1] and not panel.has_node("File_Selector/Button_Container/Clear_Button"):
		return _err("Wonderdraft changed: no Clear button in the Trace panel")

	var centre = null
	if (req.has("x") and _dget(req, "x", null) != null) or (req.has("y") and _dget(req, "y", null) != null):
		var px = _num_param(req, "x", null)
		var py = _num_param(req, "y", null)
		if not px[0] or not py[0]:
			return _err("pass both x and y (the image's centre, map pixels)")
		var mw = float(_oget(g, "map_width"))
		var mh = float(_oget(g, "map_height"))
		if px[1] < -mw or px[1] > 2 * mw or py[1] < -mh or py[1] > 2 * mh:
			return _err("x, y must be within a map's width/height of the map")
		var image_node = _oget(trace, "trace_image")
		if typeof(image_node) != TYPE_OBJECT or image_node == null or not (image_node is Node2D):
			return _err("Wonderdraft changed: the trace tool has no trace_image")
		centre = Vector2(px[1], py[1])
	var options = []
	for key in TRACE_OPTIONS.keys():
		if not req.has(key) or _dget(req, key, null) == null:
			continue
		var value = _dget(req, key, null)
		if key == "blend":
			if typeof(value) != TYPE_STRING or not TRACE_BLENDS.has(value):
				return _err("blend must be normal or additive")
			value = TRACE_BLENDS[value]
		elif key == "sorting":
			if typeof(value) != TYPE_STRING or not TRACE_SORTS.has(value):
				return _err("sorting must be one of: %s" % PoolStringArray(TRACE_SORTS.keys()).join(", "))
			value = TRACE_SORTS[value]
		if not panel.has_node(TRACE_OPTIONS[key]):
			return _err("Wonderdraft changed: no %s in the Trace panel" % TRACE_OPTIONS[key])

		var control = panel.get_node(TRACE_OPTIONS[key])
		if control is Range:
			if (typeof(value) != TYPE_INT and typeof(value) != TYPE_REAL) or float(value) < control.min_value or float(value) > control.max_value:
				return _err("%s must be a number from %s to %s" % [key, control.min_value, control.max_value])
		options.append([TRACE_OPTIONS[key], value])
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var pressed = _press_tool(canvas, "trace")
	if not pressed[0]:
		return _err(pressed[1])
	if clear[1]:
		if panel.has_node("File_Selector/Button_Container/Clear_Button"):
			panel.get_node("File_Selector/Button_Container/Clear_Button").emit_signal("pressed")
	elif path != null:
		trace.set_file(path)

		if panel.has_node("File_Selector/Line_Display"):
			panel.get_node("File_Selector/Line_Display").set("text", path)
	for option in options:
		var problem = _apply_option(panel.get_node(option[0]), option[0], option[1])
		if problem != "":
			_reselect(canvas, pressed[2])
			return _err(problem)
	if centre != null:
		_oget(trace, "trace_image").position = centre
	_reselect(canvas, pressed[2])
	if clear[1] or path != null or options.size() > 0 or centre != null:
		_unrecorded_changes = true
		_mark_modified(g)
	var data = trace.save()
	var out = null
	if typeof(data) == TYPE_DICTIONARY and data.has("image") and data["image"] != null:
		out = {"opacity": _dget(data, "opacity", null), "scale": _dget(data, "scale", null),
			"rotation": rad2deg(float(_dget(data, "rotation", 0)))}
		var at = _dget(data, "position", null)
		if typeof(at) == TYPE_VECTOR2:
			out["x"] = at.x
			out["y"] = at.y
	return _ok({"trace": out})

const EXPORT_DIALOG_PATH = "/root/Editor/Export_Dialog"
const EXPORT_KINDS = ["normal", "upscale", "multiplane", "heightmap"]
const EXPORT_FORMATS = {"png": [0, [".png"]], "jpeg": [1, [".jpg", ".jpeg"]], "webp": [2, [".webp"]]}
const EXPORT_SETTINGS = ["image_type", "image_format", "image_quality", "open_folder", "export_trace"]

func _cmd_export_map(g, req, check_only = false, player = false):
	if not has_node(EXPORT_DIALOG_PATH):
		return _err("Wonderdraft changed: no export dialog at %s" % EXPORT_DIALOG_PATH)
	var dialog = get_node(EXPORT_DIALOG_PATH)
	var missing = _missing(dialog, ["_on_Export_Dialog_file_selected"], EXPORT_SETTINGS)
	if missing != "":
		return _err(missing)
	var has_file_selected = false
	for entry in dialog.get_signal_list():
		if str(entry["name"]) == "file_selected":
			has_file_selected = true
	if not has_file_selected:
		return _err("Wonderdraft changed: the export dialog has no file_selected signal")
	var format = _dget(req, "format", "png")
	if typeof(format) != TYPE_STRING or not EXPORT_FORMATS.has(format.to_lower()):
		return _err("format must be png, jpeg or webp")
	var spec = EXPORT_FORMATS[format.to_lower()]
	var path = str(_dget(req, "path", "")).replace("\\", "/")
	var bad = _local_path_error(path, spec[1])
	if bad != "":
		return _err(bad)
	var overwrite = _bool_param(req, "overwrite", false)
	if not overwrite[0]:
		return _err(overwrite[1])
	if File.new().file_exists(path) and not overwrite[1]:
		return _err("%s already exists; pass overwrite=true to replace it" % path)
	var upscale = _bool_param(req, "upscale", false)
	if not upscale[0]:
		return _err(upscale[1])
	# kind: the export dialog's image types (0 Normal, 1 2x Upscale,
	# 2 Multiplane, 3 Heightmap); upscale=true is the same as "upscale".
	var kind = _dget(req, "kind", "upscale" if upscale[1] else "normal")
	if upscale[1] and kind != "upscale":
		return _err("upscale=true conflicts with kind %s; pass one of them" % str(kind))

	if typeof(kind) == TYPE_STRING and kind == "multiplane":
		return _err("multiplane export is not supported (it killed Wonderdraft in testing); export the layers you need from Wonderdraft itself")
	if typeof(kind) != TYPE_STRING or not EXPORT_KINDS.has(kind):
		return _err("kind must be one of: normal, upscale, heightmap")

	if kind == "heightmap" and spec[0] == 2:
		return _err("a heightmap exports as png or jpeg only (Wonderdraft would write %s.png)" % path)
	var quality = _num_param(req, "quality", 90)
	if not quality[0]:
		return _err(quality[1])
	if quality[1] != floor(quality[1]) or quality[1] < 1 or quality[1] > 100:
		return _err("quality must be a whole number from 1 to 100")
	if check_only:
		return _ok({})
	if not player:
		var held = _hold_player_pending()
		if held != "":
			return _err(held)
	if _export_restore.empty():
		var saved = {}
		for key in EXPORT_SETTINGS:
			saved[key] = _oget(dialog, key)
		_export_restore = {"dialog": dialog.get_instance_id(), "values": saved, "frames": 2}
	dialog.set("image_type", EXPORT_KINDS.find(kind))
	dialog.set("image_format", spec[0])
	dialog.set("image_quality", int(quality[1]))
	dialog.set("open_folder", false)
	dialog.set("export_trace", false)
	# export_switch is what file_selected runs after writing the dialog's
	# folder to the user's Export/last_directory config; call it directly.
	if dialog.has_method("export_switch"):
		dialog.export_switch(path)
	else:
		dialog.emit_signal("file_selected", path)
	return _ok({"path": path, "format": format.to_lower(), "upscale": upscale[1],
		"kind": kind, "exporting": _busy(g) == "exporting"})

const LAND_GRID_DEFAULT = 400
const LAND_GRID_MIN = 16
const LAND_GRID_MAX = 600
const FRESHWATER_LEVEL = 0.5

func _cmd_land_grid(g, canvas, req):
	var landmass = canvas.get_node("Landmass") if canvas.has_node("Landmass") else null
	if landmass == null:
		return _err("Wonderdraft changed: no Landmass beside the canvas")
	var missing = _missing(landmass, [], ["mask", "water_level"])
	if missing != "":
		return _err(missing)
	var mask = _oget(landmass, "mask")
	if typeof(mask) != TYPE_OBJECT or mask == null or not (mask is Image) or mask.is_empty():
		return _err("the land mask is not ready yet")
	var cells = _num_param(req, "cells", LAND_GRID_DEFAULT)
	if not cells[0] or cells[1] != floor(cells[1]) or cells[1] < LAND_GRID_MIN or cells[1] > LAND_GRID_MAX:
		return _err("cells must be a whole number from %d to %d" % [LAND_GRID_MIN, LAND_GRID_MAX])
	var level = float(_oget(landmass, "water_level"))
	var w = mask.get_width()
	var h = mask.get_height()
	var long_side = max(w, h)
	var gw = int(max(1, min(w, round(cells[1] * w / long_side))))
	var gh = int(max(1, min(h, round(cells[1] * h / long_side))))
	var started = OS.get_ticks_msec()
	var rows = []
	var land_count = 0
	var fresh_count = 0
	mask.lock()
	for gy in range(gh):
		var py = int((gy + 0.5) * h / gh)
		var row = ""
		var run_char = ""
		var run = 0
		for gx in range(gw):
			var c = mask.get_pixel(int((gx + 0.5) * w / gw), py)
			var ch = "."
			if c.a > level:
				land_count += 1
				ch = "#"
				if c.r > FRESHWATER_LEVEL:
					fresh_count += 1
					ch = "~"
			if ch == run_char:
				run += 1
			else:
				if run > 0:
					row += str(run) + run_char
				run_char = ch
				run = 1
		row += str(run) + run_char
		rows.append(row)
	mask.unlock()
	return _ok({"map_size": {"w": int(_oget(g, "map_width")), "h": int(_oget(g, "map_height"))},
		"mask_size": {"w": w, "h": h}, "grid": {"w": gw, "h": gh}, "water_level": level,
		"rows": rows, "land": land_count, "freshwater": fresh_count, "ms": OS.get_ticks_msec() - started})

const COAST_SPACING = [2, 200]
const COAST_MAX_POINTS = 20000
var _coast_thread = null
var _coast_result = null
var _coast_started = 0
var _coast_run_id = 0

func _cmd_coast_polygons(g, canvas, req):
	if _dget(req, "fetch", false) == true:
		if _coast_thread != null:
			return _ok({"tracing": true})
		if _coast_result == null:
			return _err("no coast is being traced; call coast_polygons first")
		var done = _coast_result
		_coast_result = null
		if done.has("error"):
			return _err(done["error"])
		return _ok(done)
	var landmass = canvas.get_node("Landmass") if canvas.has_node("Landmass") else null
	if landmass == null:
		return _err("Wonderdraft changed: no Landmass beside the canvas")
	var missing = _missing(landmass, [], ["mask", "water_level"])
	if missing != "":
		return _err(missing)
	var mask = _oget(landmass, "mask")
	if typeof(mask) != TYPE_OBJECT or mask == null or not (mask is Image) or mask.is_empty():
		return _err("the land mask is not ready yet")
	var spacing = _num_param(req, "spacing", 8)
	if not spacing[0] or spacing[1] < COAST_SPACING[0] or spacing[1] > COAST_SPACING[1]:
		return _err("spacing must be from %d to %d pixels" % COAST_SPACING)
	if not mask.has_method("get_water_clip") or not BitMap.new().has_method("opaque_to_polygons"):
		return _err("unavailable: this engine has no Image.get_water_clip or BitMap.opaque_to_polygons (Wonderdraft's own engine has both)")
	if _coast_thread != null:
		return _err("Wonderdraft is tracing the coast; try again when it finishes")
	var level = float(_oget(landmass, "water_level"))
	var clip = mask.get_water_clip(level)
	var size = Vector2(mask.get_width(), mask.get_height())
	var to_map = Vector2(float(_oget(g, "map_width")) / size.x, float(_oget(g, "map_height")) / size.y)
	_coast_result = null
	_coast_thread = Thread.new()
	_coast_run_id += 1
	_coast_started = OS.get_ticks_msec()
	var args = {"clip": clip, "size": size, "to_map": to_map, "spacing": spacing[1], "level": level,
		"started": _coast_started, "run": _coast_run_id}
	if _coast_thread.start(self, "_coast_run", args) != OK:
		_coast_thread = null
		return _err("could not start tracing the coast")
	return _ok({"tracing": true})

# As _generate_run: the work is a separate call, so a script error in it
# still reports back (as an error) and the bridge is not left busy.
func _coast_run(args):
	var result = _coast_work(args)
	if typeof(result) != TYPE_DICTIONARY:
		result = {"error": "tracing the coast failed; see Wonderdraft's log"}
	call_deferred("_coast_done", result, args["run"])

func _coast_work(args):
	var bitmap = BitMap.new()
	bitmap.create_from_image_alpha(args["clip"], 0.5)
	var raw = bitmap.opaque_to_polygons(Rect2(Vector2(0, 0), args["size"]), 4, 1, args["size"])
	var gap = args["spacing"] * args["spacing"]
	var polygons = []
	var total = 0
	var truncated = false
	for polygon in raw:
		if polygon.size() < 3:
			continue
		var kept = []
		var last = null
		for point in polygon:
			var p = point * args["to_map"]
			if last == null or p.distance_squared_to(last) >= gap:
				kept.append([stepify(p.x, 0.1), stepify(p.y, 0.1)])
				last = p
		if kept.size() < 3:
			continue
		if total + kept.size() > COAST_MAX_POINTS:
			truncated = true
			break
		total += kept.size()
		polygons.append(kept)
	return {"polygons": polygons, "points": total, "truncated": truncated,
		"spacing": args["spacing"], "water_level": args["level"], "ms": OS.get_ticks_msec() - args["started"]}

func _coast_done(result, run):
	if _join_abandoned("coast:%d" % run):
		return
	if _coast_thread != null:
		_coast_thread.wait_to_finish()
		_coast_thread = null
	_coast_result = result

const LAYERS_MIN = 8

const LAYERS_MAX = 480
# A cell whose land holds this much freshwater (the mask's red, averaged)
# has a river in it; over LAKE_LEVEL it is mostly lake.
const RIVER_TRACE = 0.03
const LAKE_LEVEL = 0.5

func _cmd_map_layers(g, canvas, req):
	var landmass = canvas.get_node("Landmass") if canvas.has_node("Landmass") else null
	if landmass == null:
		return _err("Wonderdraft changed: no Landmass beside the canvas")
	var missing = _missing(landmass, [], ["mask", "ground", "water_level"])
	if missing != "":
		return _err(missing)
	var mask = _oget(landmass, "mask")
	if typeof(mask) != TYPE_OBJECT or mask == null or not (mask is Image) or mask.is_empty():
		return _err("the land mask is not ready yet")
	var ground = _oget(landmass, "ground")
	if typeof(ground) != TYPE_OBJECT or ground == null or not (ground is Image) or ground.is_empty():
		ground = null
	var tint = null
	if canvas.has_node("Water") and _has_property(canvas.get_node("Water"), "tint"):
		tint = _oget(canvas.get_node("Water"), "tint")
		if typeof(tint) != TYPE_OBJECT or tint == null or not (tint is Image) or tint.is_empty():
			tint = null
	var cells = _num_param(req, "cells", 64)
	if not cells[0] or cells[1] != floor(cells[1]) or cells[1] < LAYERS_MIN or cells[1] > LAYERS_MAX:
		return _err("cells must be a whole number from %d to %d" % [LAYERS_MIN, LAYERS_MAX])
	var level = float(_oget(landmass, "water_level"))
	var w = mask.get_width()
	var h = mask.get_height()
	var long_side = max(w, h)
	var gw = int(max(1, min(w, round(cells[1] * w / long_side))))
	var gh = int(max(1, min(h, round(cells[1] * h / long_side))))
	var started = OS.get_ticks_msec()
	var land_rows = []
	var ground_rows = []
	var tint_rows = []
	for gy in range(gh):
		var mask_cells = _band_means(mask, gy, gh, gw, false)
		var ground_cells = _band_means(ground, gy, gh, gw, true) if ground != null else []
		var tint_cells = _band_means(tint, gy, gh, gw, true) if tint != null else []
		var row = ""
		var run_char = ""
		var run = 0
		for gx in range(gw):
			var c = mask_cells[gx]
			var ch = "."
			if c.a > level:
				ch = "#"
				if c.r > LAKE_LEVEL:
					ch = "o"
				elif c.r > RIVER_TRACE:
					ch = "~"
			if ch == run_char:
				run += 1
			else:
				if run > 0:
					row += str(run) + run_char
				run_char = ch
				run = 1
		row += str(run) + run_char
		land_rows.append(row)
		if ground != null:
			ground_rows.append(_colour_runs(ground_cells))
		if tint != null:
			tint_rows.append(_colour_runs(tint_cells))
	var out = {"map_size": {"w": int(_oget(g, "map_width")), "h": int(_oget(g, "map_height"))},
		"mask_size": {"w": w, "h": h}, "grid": {"w": gw, "h": gh}, "water_level": level,
		"land": land_rows, "ground": ground_rows if ground != null else null,
		"tint": tint_rows if tint != null else null, "ms": 0}

	var paint_sprite = _oget(canvas, "paint_sprite") if _has_property(canvas, "paint_sprite") else null
	if typeof(paint_sprite) == TYPE_OBJECT and paint_sprite != null and _has_property(paint_sprite, "default_sprite_color"):
		var base = _oget(paint_sprite, "default_sprite_color")
		if typeof(base) == TYPE_COLOR:
			out["ground_base"] = "#" + base.to_html(false)
	out["ms"] = OS.get_ticks_msec() - started
	return _ok(out)

# The mean colour of each of `gw` cells across band `gy` of `gh` of an image;
# premultiplied by alpha first for painted colour (so a half-painted cell
# keeps its colour, at half the alpha).
func _band_means(image, gy, gh, gw, premultiply):
	var w = image.get_width()
	var h = image.get_height()
	var y0 = int(gy * h / gh)
	var y1 = int(max(y0 + 1, int((gy + 1) * h / gh)))
	var band = image.get_rect(Rect2(0, y0, w, y1 - y0))
	if band.is_compressed() or band.get_format() != Image.FORMAT_RGBA8:
		band.convert(Image.FORMAT_RGBA8)
	if premultiply:
		band.premultiply_alpha()
	# Halve while a cell still keeps several pixels each way (box average).
	while band.get_height() >= 4 and band.get_width() >= gw * 4:
		band.shrink_x2()
	var bw = band.get_width()
	var bh = band.get_height()
	var out = []
	band.lock()
	for gx in range(gw):
		var x0 = int(gx * bw / gw)
		var x1 = int(max(x0 + 1, int((gx + 1) * bw / gw)))
		var r = 0.0
		var gg = 0.0
		var b = 0.0
		var a = 0.0
		for y in range(bh):
			for x in range(x0, x1):
				var c = band.get_pixel(x, y)
				r += c.r
				gg += c.g
				b += c.b
				a += c.a
		var n = float((x1 - x0) * bh)
		out.append(Color(r / n, gg / n, b / n, a / n))
	band.unlock()
	return out

# Cells as "<count>*<rgba>" runs: the colour (premultiplied means divided by
# the mean alpha), one hex digit each, and the alpha: how much is painted.
func _colour_runs(cells):
	var digits = "0123456789abcdef"
	var parts = []
	var last = ""
	var run = 0
	for c in cells:
		var token = "0000"
		var a = int(round(clamp(c.a, 0, 1) * 15))
		if a > 0:
			token = ""
			for v in [c.r / c.a, c.g / c.a, c.b / c.a]:
				token += digits[int(round(clamp(v, 0, 1) * 15))]
			token += digits[a]
		if token == last:
			run += 1
		else:
			if run > 0:
				parts.append(str(run) + "*" + last)
			last = token
			run = 1
	parts.append(str(run) + "*" + last)
	return PoolStringArray(parts).join(" ")

# A layer image the server wrote for the bridge to read, in the captures
# folder: layer-<32 lowercase hex>.png. "" when the name is wrong.
func _layer_file(name):
	var ok = typeof(name) == TYPE_STRING and name.length() == 42 and name.begins_with("layer-") and name.ends_with(".png")
	if ok:
		for i in range(6, 38):
			if "0123456789abcdef".find(name.substr(i, 1)) < 0:
				ok = false
	if not ok:
		return ""
	return _state_directory() + "/captures/" + name

func _cmd_import_land(g, canvas, req):
	var landmass = canvas.get_node("Landmass") if canvas.has_node("Landmass") else null
	if landmass == null:
		return _err("Wonderdraft changed: no Landmass beside the canvas")
	var missing = _missing(landmass, ["import", "new_mask"], ["mask"])
	if missing != "":
		return _err(missing)
	var path = ""
	if req.has("name") and _dget(req, "name", null) != null:
		path = _layer_file(_dget(req, "name", ""))
		if path == "":
			return _err("invalid name: expected layer-<32 lowercase hex>.png")
	else:
		var raw = _dget(req, "path", null)
		if typeof(raw) != TYPE_STRING:
			return _err("give path, a .png or .jpg image")
		var bad = _local_path_error(raw, [".png", ".jpg", ".jpeg"])
		if bad == "":
			bad = _own_folder_error(raw)
		if bad != "":
			return _err(bad)
		path = raw
	if not File.new().file_exists(path):
		return _err("no such file: %s" % path)
	var check = Image.new()
	if check.load(path) != OK or check.is_empty():
		return _err("Wonderdraft cannot read %s as an image" % path)
	var held = _lasso_held(canvas)
	if held != "":
		return _err(held)
	var history = _oget(canvas, "history")
	var top_before = _top_record(history)

	landmass.new_mask()
	landmass.import(path)
	var top = _top_record(history)
	var recorded = int(_oget(history, "undone_count")) == 0 and top != null and top != top_before
	_mark_modified(g)
	var out = {"image_size": {"w": check.get_width(), "h": check.get_height()},
		"water_level": float(_oget(landmass, "water_level")), "recorded": recorded}
	if not recorded:
		out["reason"] = _no_step_reason(history)
	return _ok(out)

func _cmd_tint_water(g, canvas, req):
	var target = _dget(req, "target", "water")
	if typeof(target) != TYPE_STRING or not ["water", "ground"].has(target):
		return _err("target must be water or ground")
	var brush_path = "Water_Tools/Paint_Water" if target == "water" else "Landmass/Paint_Ground"
	var owner_path = "Water" if target == "water" else "Landmass"
	var image_var = "tint" if target == "water" else "ground"
	if not canvas.has_node(brush_path) or not canvas.has_node(owner_path):
		return _err("Wonderdraft changed: no %s or %s beside the canvas" % [brush_path, owner_path])
	var brush = canvas.get_node(brush_path)
	var missing = _missing(brush, ["paint", "record_history"], ["brush", "brush_rect", "brush_offset", "color", "eraser", "opacity", "velocity", "painting", "pressure", "last_stamp"])
	if missing == "":
		missing = _missing(canvas.get_node(owner_path), [], [image_var])
	if missing == "" and target == "ground":
		missing = _missing(brush, [], ["is_painting_ground", "resampled_sprites"])
	if missing != "":
		return _err(missing)
	var got_color = _hex_color(_dget(req, "color", null))
	if not got_color[0]:
		return _err(got_color[1])
	var path = _layer_file(_dget(req, "name", ""))
	if path == "":
		return _err("invalid name: expected layer-<32 lowercase hex>.png")
	var image = Image.new()
	if not File.new().file_exists(path) or image.load(path) != OK or image.is_empty():
		return _err("cannot read the layer image %s" % path)
	var tint = _oget(canvas.get_node(owner_path), image_var)
	if typeof(tint) != TYPE_OBJECT or tint == null or not (tint is Image) or tint.is_empty():
		return _err("the %s is not ready yet" % ("water tint" if target == "water" else "ground colour"))
	if _oget(canvas, "current_tool") == brush and _has_property(brush, "brush_pressed") and _oget(brush, "brush_pressed") == true:
		return _err("you are painting with that brush in Wonderdraft; let go first")
	# `rect` [x, y, w, h] (map pixels): the layer covers only that box
	# (paint_area); without it, the whole map (shade_shallows). The tint or
	# ground image may differ in size from the map: the box is scaled to it.
	var to_pixel = Vector2(float(tint.get_width()) / max(1.0, float(_oget(g, "map_width"))), float(tint.get_height()) / max(1.0, float(_oget(g, "map_height"))))
	var area = Rect2(Vector2(0, 0), Vector2(tint.get_width(), tint.get_height()))
	if _dget(req, "rect", null) != null:
		var got_rect = _rect_param(req)
		if not got_rect[0]:
			return _err(got_rect[1])
		area = Rect2(got_rect[1].position * to_pixel, got_rect[1].size * to_pixel).clip(area)
		if area.size.x < 1 or area.size.y < 1:
			return _err("rect lies outside the map")
	var history = _oget(canvas, "history")
	var top_before = _top_record(history)
	image.convert(Image.FORMAT_RGBA8)
	image.resize(int(round(area.size.x)), int(round(area.size.y)), Image.INTERPOLATE_BILINEAR)
	var saved = {}
	var keys = ["brush", "brush_rect", "brush_offset", "color", "eraser", "opacity", "velocity", "painting", "pressure", "last_stamp"]
	if target == "ground":
		keys.append("is_painting_ground")
	for key in keys:
		saved[key] = _oget(brush, key)
	# The brush also checks the symbols under the real mouse (by the
	# cursor's layer bits): off while it paints.
	var cursor = _oget(canvas, "cursor") if _has_property(canvas, "cursor") else null
	var cursor_layer = null
	if typeof(cursor) == TYPE_OBJECT and cursor != null and _has_property(cursor, "layer"):
		cursor_layer = _oget(cursor, "layer")
		cursor.set("layer", 0)
	if target == "ground":
		brush.set("is_painting_ground", true)
	brush.set("brush", image)
	brush.set("brush_rect", Rect2(0, 0, image.get_width(), image.get_height()))
	brush.set("brush_offset", Vector2(0, 0))
	brush.set("color", got_color[1])
	brush.set("eraser", false)
	brush.set("opacity", 1.0)
	brush.set("velocity", 1.0)
	brush.set("pressure", 1.0)
	brush.set("painting", false)
	brush.set("last_stamp", 0)
	var to_brush = brush.get_global_transform().affine_inverse() * canvas.get_global_transform()
	brush.paint(to_brush.xform(area.position / to_pixel))
	var resampled = 0
	if target == "ground":
		resampled = _resample_under_layer(g, canvas, brush, image, area, to_pixel)
	brush.record_history()
	for key in saved.keys():
		brush.set(key, saved[key])
	if cursor_layer != null:
		cursor.set("layer", cursor_layer)
	var top = _top_record(history)
	var recorded = int(_oget(history, "undone_count")) == 0 and top != null and top != top_before
	_mark_modified(g)
	var out = {"size": {"w": image.get_width(), "h": image.get_height()}, "color": "#" + got_color[1].to_html(false), "recorded": recorded}
	if target == "ground":
		out["symbols_resampled"] = resampled
	if not recorded:
		out["reason"] = _no_step_reason(history)
	return _ok(out)

# The symbols that take the ground's colour, re-read where a layer image
# (stretched over `area`, in the ground image's pixels) paints at all.
func _resample_under_layer(g, canvas, brush, layer, area, to_pixel):
	var count = 0
	if not canvas.has_node("Sprites"):
		return count
	var resampled = _oget(brush, "resampled_sprites")
	if typeof(resampled) != TYPE_DICTIONARY:
		return count
	layer.lock()
	for sprite in canvas.get_node("Sprites").get_children():
		if not (sprite is Node2D) or not sprite.is_visible_in_tree() or not sprite.has_method("resample"):
			continue
		if not _has_property(sprite, "sample") or not _has_property(sprite, "id"):
			continue
		if _oget(sprite, "sample") == null:
			continue
		if g.has_method("is_object_locked") and g.is_object_locked(sprite):
			continue
		var px = int(sprite.position.x * to_pixel.x - area.position.x)
		var py = int(sprite.position.y * to_pixel.y - area.position.y)
		if px < 0 or py < 0 or px >= layer.get_width() or py >= layer.get_height():
			continue
		if layer.get_pixel(px, py).a <= 0.01:
			continue
		var id = _oget(sprite, "id")
		if not resampled.has(id):
			resampled[id] = [_oget(sprite, "sample"), null]
		resampled[id][1] = sprite.resample()
		count += 1
	layer.unlock()
	return count

func _cmd_resample_symbols(g, canvas, req):
	if not canvas.has_node("Sprites"):
		return _err("Wonderdraft changed: no Sprites layer under the canvas")
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not history.has_method("record_paint_sprites"):
		return _err("Wonderdraft changed: the canvas history has no record_paint_sprites")
	var area = null
	if _dget(req, "rect", null) != null or _dget(req, "polygon", null) != null:
		var got = _area_param(g, req)
		if not got[0]:
			return _err(got[1])
		area = got[1]
	var ids = _dget(req, "ids", null)
	var wanted = {}
	if ids != null:
		if typeof(ids) != TYPE_ARRAY or ids.size() == 0 or ids.size() > MAX_BATCH:
			return _err("ids must be a list of 1 to %d symbol ids from list_symbols" % MAX_BATCH)
		for id in ids:
			if (typeof(id) != TYPE_INT and typeof(id) != TYPE_REAL) or id != floor(id):
				return _err("ids must be whole numbers (symbol ids from list_symbols)")
			wanted[int(id)] = true
	var changes = {}
	var skipped = 0
	var same = 0
	for sprite in canvas.get_node("Sprites").get_children():
		if not (sprite is Node2D) or not sprite.has_method("resample") or not _has_property(sprite, "sample") or not _has_property(sprite, "id"):
			continue
		var sample = _oget(sprite, "sample")
		if sample == null:
			continue
		if area != null and not _area_has(area, sprite.position):
			continue
		if ids != null and not wanted.has(int(_oget(sprite, "id"))):
			continue
		if not _symbol_editable(g, sprite) or (g.has_method("is_object_locked") and g.is_object_locked(sprite)):
			skipped += 1
			continue
		var now = sprite.resample()
		if now == sample:
			same += 1
			continue
		changes[_oget(sprite, "id")] = [sample, now]
	var out = {"resampled": changes.size(), "unchanged": same}
	if skipped > 0:
		out["skipped_hidden_or_locked"] = skipped
	if changes.empty():
		out["recorded"] = false
		return _ok(out)
	var top_before = _top_record(history)
	history.record_paint_sprites(changes)
	var top = _top_record(history)
	out["recorded"] = int(_oget(history, "undone_count")) == 0 and top != null and top != top_before
	if not out["recorded"]:
		out["reason"] = _no_step_reason(history)
	_mark_modified(g)
	return _ok(out)

const MAX_NAMES = 50

func _cmd_generate_names(req):
	var kind = _dget(req, "kind", null)
	if typeof(kind) != TYPE_STRING or not LABEL_NAME_KINDS.has(kind):
		return _err("kind must be water or settlement")
	var count = _num_param(req, "count", 10)
	if not count[0] or count[1] != floor(count[1]) or count[1] < 1 or count[1] > MAX_NAMES:
		return _err("count must be a whole number from 1 to %d" % MAX_NAMES)
	var namer = _label_panel_control(LABEL_NAMER)
	var panel = get_node(PANELS_PATH + "/" + LABEL_PANEL) if has_node(PANELS_PATH + "/" + LABEL_PANEL) else null
	if namer == null or panel == null or not panel.has_method("generate"):
		return _err("Wonderdraft changed: no name generator in the label panel")
	var index = _option_items(namer).find(LABEL_NAME_KINDS[kind])
	if index < 0:
		return _err("Wonderdraft changed: no %s name generator in the label panel" % LABEL_NAME_KINDS[kind])
	var before = namer.selected
	namer.select(index)
	var names = []
	var tries = 0
	while names.size() < int(count[1]) and tries < int(count[1]) * 10:
		tries += 1
		var name = panel.generate()
		if typeof(name) == TYPE_STRING and name != "" and not names.has(name):
			names.append(name)
	namer.select(before)
	return _ok({"kind": kind, "names": names})

const PRESET_KEYS = {"font": "font_name", "size": "font_size", "color": "font_color",
	"outline_width": "font_outline_width", "outline_color": "font_outline_color",
	"glow_width": "font_glow_width", "glow_color": "font_glow_color"}

func _preset_view(preset):
	var out = {}
	for key in PRESET_KEYS.keys():
		var name = PRESET_KEYS[key]
		if not preset.has(name):
			continue
		var value = preset[name]
		out[key] = _color_text(value) if typeof(value) == TYPE_COLOR else value
	return out

func _cmd_label_presets(g, req):
	var panel = get_node(PANELS_PATH + "/" + LABEL_PANEL) if has_node(PANELS_PATH + "/" + LABEL_PANEL) else null
	var list = _label_panel_control(LABEL_PRESET)
	if panel == null or list == null or not _has_property(panel, "presets") or typeof(_oget(panel, "presets")) != TYPE_DICTIONARY:
		return _err("Wonderdraft changed: no label presets in the label panel")
	var presets = _oget(panel, "presets")
	var action = _dget(req, "action", "list")
	if typeof(action) != TYPE_STRING or not ["list", "save", "remove"].has(action):
		return _err("action must be list, save or remove")
	if action == "list":
		var out = {}
		for name in presets.keys():
			out[name] = _preset_view(presets[name])
		return _ok({"presets": out})
	var name = _dget(req, "name", null)
	if typeof(name) != TYPE_STRING or name.strip_edges() == "" or name.length() > 64:
		return _err("name must be a preset name, 1 to 64 characters")
	if action == "remove":
		if not presets.has(name):
			return _err("no preset named %s; the map has: %s" % [name, PoolStringArray(presets.keys()).join(", ")])
		var shown = list.get_item_text(list.selected) if list.selected >= 0 else ""
		presets.erase(name)
		list.clear()
		for key in presets.keys():
			list.add_item(key)
		var keep = _option_items(list).find(shown)
		list.select(keep)
		_unrecorded_changes = true
		_mark_modified(g)
		return _ok({"removed": name, "presets": presets.keys()})
	# save: from the preset of that name, or the first one, then the values given.
	var base = presets[name] if presets.has(name) else (presets[presets.keys()[0]] if presets.size() > 0 else null)
	var preset = {}
	if base != null:
		for key in base.keys():
			preset[key] = base[key]
	for key in PRESET_KEYS.keys():
		if not req.has(key) or _dget(req, key, null) == null:
			continue
		var value = _dget(req, key, null)
		if key == "font":
			if typeof(value) != TYPE_STRING or not _label_fonts().has(value):
				return _err("font must be one of: %s" % PoolStringArray(_label_fonts()).join(", "))
		elif LABEL_COLORS.has(key):
			var got_color = _hex_color(value)
			if not got_color[0]:
				return _err("%s: %s" % [key, got_color[1]])
			value = got_color[1]
		else:
			var spec = LABEL_NUMBERS[key]
			if (typeof(value) != TYPE_INT and typeof(value) != TYPE_REAL) or value != floor(value) or value < spec[1] or value > spec[2]:
				return _err("%s must be a whole number from %d to %d" % [key, spec[1], spec[2]])
			value = int(value)
		preset[PRESET_KEYS[key]] = value
	for key in ["font", "size", "color", "outline_width", "outline_color"]:
		if not preset.has(PRESET_KEYS[key]):
			return _err("the map has no preset to start from: give font, size, color, outline_width and outline_color")
	var added = not presets.has(name)
	presets[name] = preset
	if added:
		var selected = list.selected
		list.add_item(name)
		list.select(selected)
	_unrecorded_changes = true
	_mark_modified(g)
	return _ok({"saved": name, "added": added, "preset": _preset_view(preset)})

const UNDO_LIMIT_DEFAULT_RANGE = [1, 64]

func _undo_limit_range():
	var path = "/root/Editor/Preferences_Dialog"
	if has_node(path):
		var box = get_node(path).find_node("Undo_Limit_SpinBox", true, false)
		if box != null and box is Range:
			return [max(1, int(box.min_value)), int(box.max_value)]
	return UNDO_LIMIT_DEFAULT_RANGE

func _cmd_undo_limit(g, canvas, req):
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not _has_property(history, "max_undos") or not _has_property(history, "records"):
		return _err("Wonderdraft changed: the canvas history has no max_undos or records")
	var before = int(_oget(history, "max_undos"))
	var held = _oget(history, "records").size()
	if not req.has("limit") or _dget(req, "limit", null) == null:
		return _ok({"undo_limit": before, "steps": held, "range": _undo_limit_range()})
	var limits = _undo_limit_range()
	var got = _num_param(req, "limit", before)
	if not got[0] or got[1] != floor(got[1]) or got[1] < limits[0] or got[1] > limits[1]:
		return _err("limit must be a whole number from %d to %d (the Preferences' range)" % limits)
	var drop = held - int(got[1])
	var undone = int(_oget(history, "undone_count")) if _has_property(history, "undone_count") else 0
	if drop > held - undone:
		return _err("the history holds %d steps, %d of them undone (redo's); pass %d or more" % [held, undone, undone])
	var records = _oget(history, "records")
	for i in range(max(0, drop)):
		records.pop_front()
	history.set("max_undos", int(got[1]))
	if drop > 0 and history.has_method("update_buttons"):
		history.update_buttons()
	return _ok({"undo_limit": int(got[1]), "previous": before, "steps": records.size(), "dropped_oldest": max(0, drop)})

func _json_safe(value, depth):
	if depth > 12:
		return null
	var t = typeof(value)
	if t == TYPE_NIL or t == TYPE_BOOL or t == TYPE_INT or t == TYPE_REAL or t == TYPE_STRING:
		return value
	if t == TYPE_COLOR:
		return _color_text(value)
	if t == TYPE_VECTOR2:
		return [value.x, value.y]
	if t == TYPE_RECT2:
		return [value.position.x, value.position.y, value.size.x, value.size.y]
	if t == TYPE_ARRAY or t == TYPE_VECTOR2_ARRAY or t == TYPE_REAL_ARRAY or t == TYPE_INT_ARRAY or t == TYPE_STRING_ARRAY or t == TYPE_COLOR_ARRAY:
		var out = []
		for item in value:
			out.append(_json_safe(item, depth + 1))
		return out
	if t == TYPE_DICTIONARY:
		var out_d = {}
		for key in value.keys():
			out_d[str(key)] = _json_safe(value[key], depth + 1)
		return out_d
	if t == TYPE_OBJECT:
		if value == null:
			return null
		if value is Image:
			return {"image": [value.get_width(), value.get_height()]}
		if value is Texture:
			return {"texture": value.resource_path if value.resource_path != "" else "embedded"}
		if value is Control:
			return {"node": value.get_class(), "rect": [value.rect_position.x, value.rect_position.y, value.rect_size.x, value.rect_size.y]}
		if value is Node2D:
			return {"node": value.get_class(), "position": [value.position.x, value.position.y]}
		return {"object": value.get_class()}
	return str(value)

func _capture_file(name, prefix, extension):
	var ok = typeof(name) == TYPE_STRING and name.begins_with(prefix) and name.ends_with(extension) and name.length() == prefix.length() + 32 + extension.length()
	if ok:
		for i in range(prefix.length(), prefix.length() + 32):
			if "0123456789abcdef".find(name.substr(i, 1)) < 0:
				ok = false
	if not ok:
		return ""
	return _state_directory() + "/captures/" + name

func _cmd_map_json(g, req):
	var path = _capture_file(_dget(req, "name", ""), "map-", ".json")
	if path == "":
		return _err("invalid name: expected map-<32 lowercase hex>.json")

	var save = _oget(g, "Save") if g != null else null
	if typeof(save) != TYPE_OBJECT or save == null or not (save is Script):
		return _err("Wonderdraft changed: no Save script on the global script")
	var started = OS.get_ticks_msec()
	var made = save.call("make_map_data")
	if typeof(made) != TYPE_DICTIONARY:
		return _err("Wonderdraft changed: Save.make_map_data gave no map data")
	var data = _json_safe(made, 0)
	var dir = Directory.new()
	if not dir.dir_exists(_state_directory() + "/captures"):
		dir.make_dir_recursive(_state_directory() + "/captures")
	var file = File.new()
	if file.open(path, File.WRITE) != OK:
		return _err("cannot write %s" % path)
	file.store_string(to_json(data))
	file.close()
	var counts = {}
	for key in ["symbols", "labels", "paths", "windroses"]:
		if typeof(data) == TYPE_DICTIONARY and data.has(key) and typeof(data[key]) == TYPE_ARRAY:
			counts[key] = data[key].size()
	return _ok({"path": path, "counts": counts, "ms": OS.get_ticks_msec() - started})

const MAX_IMAGE_SIDE = 4096

func _cmd_place_image(g, canvas, req):
	if not canvas.has_node("Sprite_Tools/Paint_Sprite") or not has_node(COMMON_PATH):
		return _err("Wonderdraft changed: no symbol brush or common")
	var brush = canvas.get_node("Sprite_Tools/Paint_Sprite")
	var common = get_node(COMMON_PATH)
	var missing = _missing(brush, ["embed_sprite"], [])
	if missing == "":
		missing = _missing(common, ["load_texture", "serialize_sprites"], [])
	if missing != "":
		return _err(missing)
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not history.has_method("record_sprites"):
		return _err("Wonderdraft changed: the canvas history has no record_sprites")
	var path = _dget(req, "path", null)
	if typeof(path) != TYPE_STRING:
		return _err("path must be a .png file of your own")
	var bad = _local_path_error(path, [".png"])
	if bad == "":
		bad = _own_folder_error(path)
	if bad != "":
		return _err(bad)
	if not File.new().file_exists(path):
		return _err("no such file: %s" % path)
	var check = Image.new()
	if check.load(path) != OK or check.is_empty():
		return _err("cannot read %s as a PNG image" % path)
	if check.get_width() > MAX_IMAGE_SIDE or check.get_height() > MAX_IMAGE_SIDE:
		return _err("the image is %dx%d; keep it to %d pixels a side" % [check.get_width(), check.get_height(), MAX_IMAGE_SIDE])
	var x = _num_param(req, "x", null)
	var y = _num_param(req, "y", null)
	if not x[0] or not y[0] or x[1] == null or y[1] == null:
		return _err("x and y must be numbers (map pixels)")
	var width = float(_oget(g, "map_width"))
	var height = float(_oget(g, "map_height"))
	if x[1] < 0 or y[1] < 0 or x[1] > width or y[1] > height:
		return _err("(%s, %s) is outside the map (%s x %s)" % [x[1], y[1], width, height])
	var scale = _num_param(req, "scale", 1.0)
	if not scale[0] or scale[1] < 0.05 or scale[1] > 4:
		return _err("scale must be from 0.05 to 4")
	var turn = _num_param(req, "rotation", 0.0)
	if not turn[0] or abs(turn[1]) > 360:
		return _err("rotation must be degrees from -360 to 360")
	var texture = common.load_texture(path, Texture.FLAG_MIPMAPS | Texture.FLAG_MIRRORED_REPEAT)
	if typeof(texture) != TYPE_OBJECT or texture == null:
		return _err("Wonderdraft could not load %s" % path)
	var node = brush.embed_sprite(texture, Vector2(x[1], y[1]))
	if typeof(node) != TYPE_OBJECT or node == null:
		return _err("Wonderdraft changed: embed_sprite made no symbol")
	node.scale = Vector2(scale[1], scale[1])
	node.rotation = deg2rad(turn[1])
	var serialized = common.serialize_sprites([node])
	var recorded = false
	if typeof(serialized) == TYPE_ARRAY and serialized.size() == 1:
		history.record_sprites(brush, serialized, false)
		recorded = true
	_mark_modified(g)
	var out = {"path": path, "x": x[1], "y": y[1], "scale": scale[1], "rotation": turn[1],
		"image_size": {"w": check.get_width(), "h": check.get_height()}, "layer": node.z_index,
		"id": _oget(node, "id") if _has_property(node, "id") else null, "recorded": recorded}
	if not recorded:
		out["reason"] = "Wonderdraft changed: serialize_sprites failed; the picture was placed without an undo step"
	return _ok(out)

func _cmd_set_sea_level(g, canvas, req):
	if not has_node(WIZARD_PATH) or not get_node(WIZARD_PATH).has_node("Water_Level_Slider/Slider"):
		return _err("Wonderdraft changed: no water-level slider on the Wizard panel")
	var landmass = canvas.get_node("Landmass") if canvas.has_node("Landmass") else null
	if landmass == null:
		return _err("Wonderdraft changed: no Landmass beside the canvas")
	var missing = _missing(landmass, ["on_water_level", "record_water_level"], ["water_level", "old_water_level"])
	if missing != "":
		return _err(missing)
	var slider = get_node(WIZARD_PATH).get_node("Water_Level_Slider/Slider")
	var got = _num_param(req, "level", -1)
	if not got[0]:
		return _err(got[1])
	if got[1] < slider.min_value or got[1] > slider.max_value:
		return _err("level must be from %s to %s" % [slider.min_value, slider.max_value])
	var before = float(_oget(landmass, "water_level"))

	landmass.set("old_water_level", before)
	slider.value = got[1]
	# The slider steps by 0.01; the level is what it settled on.
	if float(_oget(landmass, "water_level")) != slider.value:
		landmass.on_water_level(slider.value)
	var history = _oget(canvas, "history")
	var top_before = _top_record(history)
	if _oget(landmass, "old_water_level") != _oget(landmass, "water_level"):
		landmass.record_water_level()
	var top = _top_record(history)
	var recorded = int(_oget(history, "undone_count")) == 0 and top != null and top != top_before
	_mark_modified(g)
	var out = {"water_level": float(_oget(landmass, "water_level")), "previous": before, "recorded": recorded}
	if not recorded and before != out["water_level"]:
		out["reason"] = _no_step_reason(history)
	return _ok(out)

# Put the user's export settings back once Wonderdraft is no longer exporting
# (waiting a couple of frames first, in case the export starts late).
func _restore_export_settings():
	if _export_restore.empty():
		return
	if _export_restore["frames"] > 0:
		_export_restore["frames"] -= 1
		return
	# A multiplane export renders layer after layer; wait until exporting has
	# stayed off for a second before touching the dialog's settings.
	if has_node(GLOBAL_PATH) and _oget(get_node(GLOBAL_PATH), "is_exporting") == true:
		_export_restore["frames"] = 60
		return
	# By id: a reloaded editor (a new or opened map) has a new dialog.
	var dialog = instance_from_id(_export_restore["dialog"])
	if dialog != null:
		for key in _export_restore["values"].keys():
			dialog.set(key, _export_restore["values"][key])
	_export_restore = {}

func _cmd_capture(canvas, req):
	var name = _dget(req, "name", "")
	var ok = typeof(name) == TYPE_STRING and name.length() == 44 and name.begins_with("capture-") and name.ends_with(".png")
	if ok:
		for i in range(8, 40):
			if "0123456789abcdef".find(name.substr(i, 1)) < 0:
				ok = false
	if not ok:
		return _err("invalid name: expected capture-<32 lowercase hex>.png")
	var folder = _state_directory() + "/captures"
	var dir = Directory.new()
	if not dir.dir_exists(folder) and dir.make_dir_recursive(folder) != OK:
		return _err("cannot create %s" % folder)
	var viewport = canvas.get_viewport()
	# Dev probes only: the whole window, UI included (to check the panel).
	var whole = _dget(req, "window", false)
	if typeof(whole) == TYPE_BOOL and whole:
		if not _dev_probes:
			return _err("a whole-window capture needs the dev probes")
		viewport = get_viewport()
	var image = viewport.get_texture().get_data()
	if image == null:
		return _err("the map view returned no image")
	# Viewport textures read back upside down unless the viewport flips them.
	if not viewport.render_target_v_flip:
		image.flip_y()
	var path = folder + "/" + name
	var err = image.save_png(path)
	if err != OK:
		return _err("save_png failed (error %d): %s" % [err, path])
	return _ok({"path": path, "width": image.get_width(), "height": image.get_height(),
		"blank": _image_blank(image)})

func _image_blank(image):
	var w = image.get_width()
	var h = image.get_height()
	if w == 0 or h == 0:
		return true
	image.lock()
	var blank = true
	for i in range(1, 10):
		for j in range(1, 10):
			var c = image.get_pixel(int(w * i / 10), int(h * j / 10))
			if c.r > 0.02 or c.g > 0.02 or c.b > 0.02:
				blank = false
	image.unlock()
	return blank

func _cmd_view(canvas, req):
	var viewport = canvas.get_viewport()
	if not viewport.has_node("Camera2D"):
		return _err("Wonderdraft changed: no Camera2D beside the canvas")
	var camera = viewport.get_node("Camera2D")
	var size = viewport.size
	if req.has("x") or req.has("y") or req.has("w") or req.has("h"):
		var values = {}
		for key in ["x", "y", "w", "h"]:
			var got = _num_param(req, key, null)
			if not got[0]:
				return _err(got[1])
			values[key] = got[1]
		if values["w"] <= 0 or values["h"] <= 0:
			return _err("w and h must be above 0")
		var g = get_node(GLOBAL_PATH)
		var limit = 10.0 * max(float(_oget(g, "map_width")), float(_oget(g, "map_height")))
		if values["w"] > limit or values["h"] > limit or abs(values["x"]) > limit or abs(values["y"]) > limit:
			return _err("the rect must be at most %s map pixels across and near the map" % limit)
		if size.x <= 0 or size.y <= 0:
			return _err("the map view has no size")

		var zoom = clamp(max(values["w"] / size.x, values["h"] / size.y) * 1.05, MIN_ZOOM, MAX_ZOOM)
		var centre = Vector2(values["x"] + values["w"] / 2.0, values["y"] + values["h"] / 2.0)
		var map_size = Vector2(float(_oget(g, "map_width")), float(_oget(g, "map_height")))
		if _has_property(canvas, "size") and typeof(_oget(canvas, "size")) == TYPE_VECTOR2:
			map_size = _oget(canvas, "size")
		centre.x = clamp(centre.x, 0, map_size.x)
		centre.y = clamp(centre.y, 0, map_size.y)
		camera.position = centre
		camera.zoom = Vector2(zoom, zoom)
	var out = {"x": camera.position.x, "y": camera.position.y, "zoom": camera.zoom.x,
		"viewport": {"w": size.x, "h": size.y}}
	var synced = _sync_zoom_menu(camera.zoom.x)
	if synced[0] != "":
		out["zoom_label"] = synced[0]
	if req.has("x") or req.has("y") or req.has("w") or req.has("h"):
		_sync_container_zoom(viewport.get_parent(), camera.zoom.x, synced[1])
	return _ok(out)

func _sync_container_zoom(container, camera_zoom, index):
	if container == null or camera_zoom <= 0:
		return
	if not _has_property(container, "zoom") or not _has_property(container, "zoom_index"):
		return
	container.set("zoom", 1.0 / camera_zoom)
	container.set("zoom_index", index)

func _sync_zoom_menu(zoom):
	if not has_node(ZOOM_OPTIONS_PATH) or zoom <= 0:
		return ["", -1]
	var options = get_node(ZOOM_OPTIONS_PATH)
	if not (options is OptionButton):
		return ["", -1]
	var percent = 100.0 / zoom
	for i in range(options.get_item_count()):
		var level = float(options.get_item_text(i).replace("%", ""))
		if level > 0 and abs(percent - level) <= level * 0.005:
			options.select(i)
			# select() skips an item already selected, which keeps stale text.
			options.text = options.get_item_text(i)
			return [options.text, i]

	options.select(-1)
	options.text = "%d%%" % int(percent)
	return [options.text, -1]

func _map_path_error(path):
	return _local_path_error(path, [".wonderdraft_map"])

func _local_path_error(path, extensions):
	var ext_ok = false
	for ext in extensions:
		if path.to_lower().ends_with(ext):
			ext_ok = true
	if not ext_ok:
		return "the path must end in %s" % PoolStringArray(extensions).join(" or ")
	var windows = OS.get_name() == "Windows"
	var local = false
	if windows:
		var letter = path.substr(0, 1).to_upper()
		local = path.length() > 3 and letter >= "A" and letter <= "Z" and path.substr(1, 2) == ":/"
	else:
		# From the root, and never //: no network share.
		local = path.length() > 1 and path.substr(0, 1) == "/" and path.substr(1, 1) != "/"

	var bad_char = path.find(":", 2 if windows else 0) >= 0
	for i in range(path.length()):
		var code = path.ord_at(i)
		if code < 32 or "<>\"|?*".find(path.substr(i, 1)) >= 0:
			bad_char = true
	if not local or bad_char or path.find("/../") >= 0 or path.find("//", 2) >= 0:
		if not windows:
			return "the path must be a full local path, like /path/to/maps/name%s (no network or device paths, no ..)" % extensions[0]
		return "the path must be a local file with a drive letter, like D:/maps/name%s (no network or device paths, no ..)" % extensions[0]
	return ""

func _own_folder_error(path):
	var parts = []
	for part in path.replace("\\", "/").to_lower().split("/"):
		if part == ".":
			continue
		if part == "..":
			if parts.size() > 1:
				parts.remove(parts.size() - 1)
			continue
		var tilde = part.find("~")
		if tilde >= 0 and tilde + 1 < part.length() and "0123456789".find(part.substr(tilde + 1, 1)) >= 0:
			return "give the full path, not a short 8.3 name (%s)" % part
		parts.append(part)
	var normal = PoolStringArray(parts).join("/")
	var folders = [OS.get_executable_path().get_base_dir(), OS.get_user_data_dir()]
	# On a Mac the program is in Wonderdraft.app/Contents/MacOS; the whole
	# app is Wonderdraft's own.
	var exe_dir = OS.get_executable_path().get_base_dir().replace("\\", "/")
	if exe_dir.ends_with(".app/Contents/MacOS"):
		folders.append(exe_dir.get_base_dir().get_base_dir())
	for folder in folders:
		var root = str(folder).replace("\\", "/").to_lower()
		while root.ends_with("/"):
			root = root.substr(0, root.length() - 1)
		if root != "" and (normal.begins_with(root + "/") or normal == root):
			return "that file is in Wonderdraft's own folder (%s); use a file of your own from elsewhere" % folder
	return ""

func _native_path(path):
	return path.replace("/", "\\") if OS.get_name() == "Windows" else path

func _same_path(a, b):
	return a != null and b != null and str(a).replace("\\", "/").to_lower() == str(b).replace("\\", "/").to_lower()

func _cmd_open_map(g, req):
	var missing = _missing(g, ["open_map"], ["map_file_path", "is_modified"])
	if missing != "":
		return _err(missing)
	var path = str(_dget(req, "path", "")).replace("\\", "/")
	var bad = _map_path_error(path)
	if bad != "":
		return _err(bad)
	if not File.new().file_exists(path):
		return _err("%s does not exist" % path)
	# Never throw away the user's unsaved work.
	if _map_open() and _oget(g, "is_modified") == true:
		return _err("the open map has unsaved changes; save it (save_map) before opening another")
	var probe = File.new()
	var opened = probe.open_compressed(path, File.READ, File.COMPRESSION_FASTLZ)
	if opened != OK:
		return _err("Wonderdraft can't read %s (error %d: %s); nothing was opened" % [path, opened,
			"locked or missing" if opened == ERR_FILE_CANT_OPEN else ("not a Wonderdraft map, or damaged" if opened == ERR_FILE_UNRECOGNIZED or opened == ERR_FILE_CORRUPT else "see Godot's error codes")])
	probe.close()
	var editor = get_node("/root/Editor")
	var warning = _oget(editor, "warning_dialog") if _has_property(editor, "warning_dialog") else null
	var warned_before = typeof(warning) == TYPE_OBJECT and warning != null and warning.visible
	var old_path = _oget(g, "map_file_path")
	var old_modified = _oget(g, "is_modified")

	if _has_property(g, "owl_mode"):
		g.set("owl_mode", false)
	g.open_map(_native_path(path))
	if not warned_before and typeof(warning) == TYPE_OBJECT and warning != null and warning.visible:
		g.set("map_file_path", old_path)
		g.set("is_modified", old_modified)
		if g.has_method("set_titlebar_name"):
			g.set_titlebar_name(old_path, old_modified == true)
		return _err("Wonderdraft could not open %s (it showed a warning); the open map is unchanged" % path)
	_unrecorded_changes = false
	_made_map = {}
	if not _same_path(_oget(g, "map_file_path"), path):
		return _err("Wonderdraft did not open %s" % path)

	return _ok({"path": path, "loading": not _map_open()})

var _save_watch = {}
var _last_save = {}

func _watch_save():
	if _save_watch.empty():
		return
	if _save_watch["frames"] > 0:
		_save_watch["frames"] -= 1
		return
	var g = get_node(GLOBAL_PATH) if has_node(GLOBAL_PATH) else null
	if g == null:
		_save_watch = {}
		return
	if _oget(g, "is_saving") == true:
		return
	var editor = get_node("/root/Editor") if has_node("/root/Editor") else null
	var indicator = _oget(editor, "save_indicator") if editor != null and _has_property(editor, "save_indicator") else null
	var ok = null
	if typeof(indicator) == TYPE_OBJECT and indicator != null and _has_property(indicator, "is_save_successful"):
		ok = _oget(indicator, "is_save_successful") == true
	_last_save = {"path": _save_watch["path"], "ok": ok}
	var before = _save_watch["before"]
	_save_watch = {}

	if ok == false:
		g.set("map_file_path", before)
		_mark_modified(g)
		var warning = _oget(editor, "warning_dialog") if editor != null and _has_property(editor, "warning_dialog") else null
		if typeof(warning) == TYPE_OBJECT and warning != null and warning is Popup and warning.visible:
			warning.hide()

func _cmd_save_map(g, req):
	var missing = _missing(g, ["save_map"], ["map_file_path", "is_modified"])
	if missing != "":
		return _err(missing)
	var given = str(_dget(req, "path", ""))
	var path = given
	if path == "":
		var current = _oget(g, "map_file_path")
		if current == null or str(current) == "":
			return _err("this map has never been saved; pass an absolute path ending in .wonderdraft_map")
		path = str(current)
	path = path.replace("\\", "/")
	var bad = _map_path_error(path)
	if bad != "":
		return _err(bad)
	var own = _oget(g, "map_file_path")
	var is_own = _same_path(own, path)
	var overwrite = _bool_param(req, "overwrite", false)
	if not overwrite[0]:
		return _err(overwrite[1])
	if not is_own and File.new().file_exists(path) and not overwrite[1]:
		return _err("%s already exists and is not this map's file; pass overwrite=true to replace it" % path)
	if not _save_watch.empty():
		return _err("Wonderdraft is saving; try again when it finishes")
	_last_save = {}
	var before = _oget(g, "map_file_path")
	if given == "":
		g.save_map()
	else:
		g.save_map(_native_path(path))
	var saved_to = str(_oget(g, "map_file_path")).replace("\\", "/")
	if given != "" and not _same_path(saved_to, path):
		return _err("Wonderdraft did not save to %s" % path)
	_save_watch = {"path": saved_to, "frames": 2, "before": before}

	return _ok({"path": saved_to, "modified": _oget(g, "is_modified") == true,
		"saving": true})

const TYPE_NAMES = ["Nil", "bool", "int", "float", "String", "Vector2", "Rect2",
	"Vector3", "Transform2D", "Plane", "Quat", "AABB", "Basis", "Transform", "Color",
	"NodePath", "RID", "Object", "Dictionary", "Array", "PoolByteArray", "PoolIntArray",
	"PoolRealArray", "PoolStringArray", "PoolVector2Array", "PoolVector3Array",
	"PoolColorArray"]
const MAX_TEXT = 500
const MAX_PREVIEW = 10
const MAX_ENCODE_DEPTH = 2

const RESPONSE_BUDGET = 65536
const FOLLOW_HINT = "pass follow=true to step into it (it may crash Wonderdraft if that object was freed; throwaway maps only)"

const OBJECT_HIDDEN = "only nodes, resources and scripted objects can be probed"

func _type_name(t):
	return TYPE_NAMES[t] if t >= 0 and t < TYPE_NAMES.size() else "type %d" % t

func _is_array_type(t):
	return t >= TYPE_ARRAY and t <= TYPE_COLOR_ARRAY

func _clamp_param(req, key, default_value, low, high):
	var value = _dget(req, key, default_value)
	if typeof(value) != TYPE_INT and typeof(value) != TYPE_REAL:
		value = default_value
	return int(clamp(int(value), low, high))

func _oget(obj, name):
	return obj.get(name)  # gd30-ok

func _has_property(obj, name):
	for entry in obj.get_property_list():
		if str(entry["name"]) == name:
			return true
	return false

func _script_path(obj):
	if typeof(obj) != TYPE_OBJECT or obj == null:
		return ""
	if obj is Script:
		return str(obj.resource_path)
	var script = obj.get_script()
	return str(script.resource_path) if script != null else ""

const BRIDGE_HIDDEN = "the bridge itself cannot be probed (it holds the auth token)"

func _is_self(value):
	return typeof(value) == TYPE_OBJECT and value != null and value == self

func _resolve(target, follow):
	if typeof(target) != TYPE_STRING or target == "":
		return [false, "target must be a non-empty string"]
	if target.begins_with("#"):
		var id_text = target.substr(1, target.length() - 1)
		if not id_text.is_valid_integer():
			return [false, "target %s: an id is # followed by digits" % target]
		var found = instance_from_id(int(id_text))
		if found == null:
			return [false, "no live object with id %s" % id_text]
		if _is_self(found):
			return [false, BRIDGE_HIDDEN]
		if not _allowed_object(found):
			return [false, "#%s is a %s: %s" % [id_text, found.get_class(), OBJECT_HIDDEN]]
		return [true, found]
	var parts = target.split(":")
	var root = get_tree().get_root()
	var path = NodePath(parts[0])
	if not root.has_node(path):
		return [false, "no node at %s" % parts[0]]
	var cur = root.get_node(path)
	if _is_self(cur):
		return [false, BRIDGE_HIDDEN]
	for i in range(1, parts.size()):
		var seg = parts[i]
		var t = typeof(cur)
		if t == TYPE_OBJECT:
			if cur == null:
				return [false, "segment %s reached null" % seg]
			if cur is Script:
				return [false, "segment %s: a Script cannot be stepped through" % seg]
			if seg == "script":
				cur = cur.get_script()
				if cur == null:
					return [false, "segment script: the object has no script"]
				continue
			if not _has_property(cur, seg):
				return [false, "%s has no property %s" % [cur.get_class(), seg]]
			var next_value = _oget(cur, seg)
			if typeof(next_value) == TYPE_OBJECT and next_value != null:
				if _is_self(next_value):
					return [false, BRIDGE_HIDDEN]
				if not follow:
					return [false, "segment %s holds an object; %s" % [seg, FOLLOW_HINT]]
				if not _allowed_object(next_value):
					return [false, "segment %s is a %s: %s" % [seg, next_value.get_class(), OBJECT_HIDDEN]]
			cur = next_value
		elif t == TYPE_DICTIONARY:
			if not cur.has(seg):
				return [false, "Dictionary has no key %s" % seg]
			cur = cur[seg]
		elif _is_array_type(t):
			if not seg.is_valid_integer() or int(seg) < 0 or int(seg) >= cur.size():
				return [false, "%s index %s out of range (size %d)" % [_type_name(t), seg, cur.size()]]
			cur = cur[int(seg)]
		else:
			return [false, "segment %s reached a %s, which has no members" % [seg, _type_name(t)]]
		if _is_self(cur):
			return [false, BRIDGE_HIDDEN]
	return [true, cur]

# Pointer comparison and typeof are the only safe operations on an Object
# variant that may be freed. Everything else dereferences it.
func _allowed_object(obj):
	if obj is Node or obj is Resource:
		return true
	return obj.get_script() != null

func _resolve_object(target, follow):
	var r = _resolve(target, follow)
	if not r[0]:
		return r
	var value = r[1]
	if typeof(value) != TYPE_OBJECT or value == null:
		return [false, "%s is a %s, not an object" % [target, _type_name(typeof(value))]]
	return r

func _cap(text):
	if text.length() <= MAX_TEXT:
		return text
	var cut = MAX_TEXT
	var unit = text.ord_at(cut - 1)
	if unit >= 0xD800 and unit <= 0xDBFF:
		cut -= 1
	return text.substr(0, cut) + "..."

func _enc(value, depth, follow):
	var t = typeof(value)
	if t == TYPE_REAL and (is_inf(value) or is_nan(value)):
		# JSON.print writes these as bare inf/nan, which is not JSON.
		var text = "nan"
		if is_inf(value):
			text = "inf" if value > 0 else "-inf"
		return {"$type": "float", "text": text}
	if t == TYPE_NIL or t == TYPE_BOOL or t == TYPE_INT or t == TYPE_REAL:
		return value
	if t == TYPE_STRING:
		return _cap(value)
	if t == TYPE_VECTOR2:
		return {"$type": "Vector2", "x": value.x, "y": value.y}
	if t == TYPE_RECT2:
		return {"$type": "Rect2", "x": value.position.x, "y": value.position.y,
			"w": value.size.x, "h": value.size.y}
	if t == TYPE_COLOR:
		return {"$type": "Color", "r": value.r, "g": value.g, "b": value.b, "a": value.a}
	if t == TYPE_NODE_PATH:
		return {"$type": "NodePath", "path": _cap(str(value))}
	if t == TYPE_OBJECT:
		if value == null:
			return null
		if _is_self(value):
			return {"$type": "Object", "hidden": "bridge"}
		if not follow:
			return {"$type": "Object", "followed": false}
		if value is Script:
			return {"$type": "Script", "path": str(value.resource_path)}
		var out = {"$type": "Object", "class": value.get_class(), "id": value.get_instance_id()}
		if value is Node and value.is_inside_tree():
			out["path"] = str(value.get_path())
		return out
	if depth >= MAX_ENCODE_DEPTH and (t == TYPE_DICTIONARY or _is_array_type(t)):
		return {"$type": _type_name(t), "size": value.size(), "elided": true}
	if _is_array_type(t):
		var preview = []
		for i in range(min(value.size(), MAX_PREVIEW)):
			preview.append(_enc(value[i], depth + 1, follow))
		return {"$type": "Array" if t == TYPE_ARRAY else _type_name(t), "size": value.size(),
			"preview": preview}
	if t == TYPE_DICTIONARY:
		var entries = {}
		var keys = value.keys()
		for i in range(min(keys.size(), MAX_PREVIEW)):
			entries[_cap(str(keys[i]))] = _enc(value[keys[i]], depth + 1, follow)
		return {"$type": "Dictionary", "size": value.size(), "preview": entries}
	return {"$type": _type_name(t), "text": _cap(str(value))}

func _node_entry(node, path):
	return {"path": path, "name": str(node.get_name()), "class": node.get_class(),
		"children": node.get_child_count(), "script": _script_path(node)}

func _follow(req):
	return _dget(req, "follow", false) == true

func _send(c, value):
	c["peer"].put_data((JSON.print(value) + "\n").to_utf8())

# Self-checks for the unauthenticated ping, so a failing hookup can be read
# over the socket when the log file cannot be. Public facts and known test
# vectors only; nothing derived from the token.
func _diagnostics():
	return {
		"engine": str(_dget(Engine.get_version_info(), "string", "?")),
		"os": OS.get_name(),
		"int_is_64_bit": (1 << 40) > 0,
		"sha256_abc_ok": _hex(_sha256("abc".to_utf8())) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
		"hmac_rfc4231_2_ok": _hex(_hmac_sha256("Jefe".to_utf8(), "what do ya want for nothing?".to_utf8())) == "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843",
		"state_dir": _state_directory(),
		"log_open_error": _log_error,
		"token_loaded": _token != "",
	}

# Dictionary.get(key, default) arrived in Godot 3.1; 3.0 needs has().
func _dget(d, key, default_value):
	return d[key] if d.has(key) else default_value

func _ok(result):
	return {"ok": true, "result": result}

func _err(message):
	return {"ok": false, "error": message}

# --- authentication --------------------------------------------------------

func _proof(role, cnonce, snonce):
	var message = "wd-mcp/%d|%s|%s|%s" % [PROTOCOL_VERSION, role, cnonce, snonce]
	return _hex(_hmac_sha256(_token.to_utf8(), message.to_utf8()))

func _message_proof(role, c, payload):
	var message = "wd-mcp/%d|%s|%s|%s|1|%s" % [PROTOCOL_VERSION, role, c["cnonce"], c["snonce"], payload]
	return _hex(_hmac_sha256(_token.to_utf8(), message.to_utf8()))

func _server_nonce():
	_nonce_counter += 1
	var nonce_seed = "wd-mcp/%d|nonce|%d|%d|%d|%d|%d" % [PROTOCOL_VERSION, _nonce_counter,
		OS.get_unix_time(), OS.get_ticks_msec(), randi(), randi()]
	return _hex(_hmac_sha256(_token.to_utf8(), nonce_seed.to_utf8())).substr(0, 32)

func _valid_nonce(nonce):
	return typeof(nonce) == TYPE_STRING and nonce.length() == 32 and _is_lower_hex(nonce)

func _is_lower_hex(text):
	for i in range(text.length()):
		if "0123456789abcdef".find(text.substr(i, 1)) == -1:
			return false
	return true

# Length is public (always 64 hex); compare every character regardless.
func _equal(a, b):
	if a.length() != b.length():
		return false
	var diff = 0
	for i in range(a.length()):
		diff = diff | (a.ord_at(i) ^ b.ord_at(i))
	return diff == 0

func _hex(bytes):
	var digits = "0123456789abcdef"
	var out = ""
	for i in range(bytes.size()):
		out += digits.substr(bytes[i] >> 4, 1) + digits.substr(bytes[i] & 15, 1)
	return out

# RFC 2104.
func _hmac_sha256(key, message):
	var block = key
	if block.size() > HMAC_BLOCK_BYTES:
		block = _sha256(block)
	var inner = PoolByteArray()
	var outer = PoolByteArray()
	for i in range(HMAC_BLOCK_BYTES):
		var b = block[i] if i < block.size() else 0
		inner.append(b ^ 0x36)
		outer.append(b ^ 0x5c)
	inner.append_array(message)
	outer.append_array(_sha256(inner))
	return _sha256(outer)

func _rotr(x, n):
	return ((x >> n) | (x << (32 - n))) & MASK32

var _own_hash = null

func _own_sha256():
	if _own_hash != null:
		return _own_hash
	_own_hash = ""
	var path = get_script().resource_path if get_script() != null else ""
	var f = File.new()
	if path != "" and f.has_method("get_sha256"):
		_own_hash = f.get_sha256(path)
	return _own_hash

func _sha256(data):
	var msg = PoolByteArray()
	msg.append_array(data)
	var bit_length = data.size() * 8
	msg.append(0x80)
	while msg.size() % 64 != 56:
		msg.append(0)
	for i in range(7, -1, -1):
		msg.append((bit_length >> (i * 8)) & 0xFF)
	var h = SHA256_H0.duplicate()
	var w = []
	w.resize(64)
	for offset in range(0, msg.size(), 64):
		for t in range(16):
			var o = offset + t * 4
			w[t] = (msg[o] << 24) | (msg[o + 1] << 16) | (msg[o + 2] << 8) | msg[o + 3]
		for t in range(16, 64):
			var s0 = _rotr(w[t - 15], 7) ^ _rotr(w[t - 15], 18) ^ (w[t - 15] >> 3)
			var s1 = _rotr(w[t - 2], 17) ^ _rotr(w[t - 2], 19) ^ (w[t - 2] >> 10)
			w[t] = (w[t - 16] + s0 + w[t - 7] + s1) & MASK32
		var a = h[0]
		var b = h[1]
		var c = h[2]
		var d = h[3]
		var e = h[4]
		var f = h[5]
		var g = h[6]
		var hh = h[7]
		for t in range(64):
			var S1 = _rotr(e, 6) ^ _rotr(e, 11) ^ _rotr(e, 25)
			var ch = (e & f) ^ ((~e) & MASK32 & g)
			var temp1 = (hh + S1 + ch + SHA256_K[t] + w[t]) & MASK32
			var S0 = _rotr(a, 2) ^ _rotr(a, 13) ^ _rotr(a, 22)
			var maj = (a & b) ^ (a & c) ^ (b & c)
			var temp2 = (S0 + maj) & MASK32
			hh = g
			g = f
			f = e
			e = (d + temp1) & MASK32
			d = c
			c = b
			b = a
			a = (temp1 + temp2) & MASK32
		h[0] = (h[0] + a) & MASK32
		h[1] = (h[1] + b) & MASK32
		h[2] = (h[2] + c) & MASK32
		h[3] = (h[3] + d) & MASK32
		h[4] = (h[4] + e) & MASK32
		h[5] = (h[5] + f) & MASK32
		h[6] = (h[6] + g) & MASK32
		h[7] = (h[7] + hh) & MASK32
	var out = PoolByteArray()
	for word in h:
		out.append((word >> 24) & 0xFF)
		out.append((word >> 16) & 0xFF)
		out.append((word >> 8) & 0xFF)
		out.append(word & 0xFF)
	return out

const CALL_DENIED = ["get_source_code", "set_source_code", "reload", "free", "queue_free",
	"call", "callv", "call_deferred", "propagate_call", "propagate_notification",
	"notification", "set", "set_indexed", "get", "get_indexed", "set_script"]
const DEV_FLAG = "worldmap_mcp/dev_probes"

const FLAG_VARARG = 128

const DEV_FLAG_FILE = "dev_probes"

func _read_dev_flag():
	if ProjectSettings.has_setting(DEV_FLAG) and ProjectSettings.get_setting(DEV_FLAG) == true:
		return true
	return File.new().file_exists(_state_directory() + "/" + DEV_FLAG_FILE)

func _dec(value):
	var t = typeof(value)
	if t == TYPE_ARRAY:
		var out = []
		for item in value:
			out.append(_dec(item))
		return out
	if t != TYPE_DICTIONARY:
		return value
	if value.has("$ref"):
		return instance_from_id(int(value["$ref"]))
	var kind = str(_dget(value, "$type", ""))
	if kind == "Vector2":
		return Vector2(float(value["x"]), float(value["y"]))
	if kind == "Rect2":
		return Rect2(float(value["x"]), float(value["y"]), float(value["w"]), float(value["h"]))
	if kind == "Color":
		return Color(float(value["r"]), float(value["g"]), float(value["b"]), float(_dget(value, "a", 1.0)))
	if kind == "NodePath":
		return NodePath(str(value["path"]))
	if kind == "InputEventMouseButton" or kind == "InputEventMouseMotion":
		return _dec_mouse_event(kind, value)
	var out = {}
	for key in value.keys():
		out[key] = _dec(value[key])
	return out

func _dec_mouse_event(kind, value):
	var event = null
	if kind == "InputEventMouseButton":
		event = InputEventMouseButton.new()
		event.button_index = int(_dget(value, "button_index", BUTTON_LEFT))
		event.pressed = _dget(value, "pressed", true) == true
	else:
		event = InputEventMouseMotion.new()
		event.relative = _dec(_dget(value, "relative", {"$type": "Vector2", "x": 0, "y": 0}))
		event.button_mask = int(_dget(value, "button_mask", 0))
	var position = _dec(_dget(value, "position", {"$type": "Vector2", "x": 0, "y": 0}))
	event.position = position
	event.global_position = _dec(_dget(value, "global_position", position))
	return event

func _has_native_arg_info():
	for entry in get_method_list():
		if str(entry["name"]) == "connect":
			return entry["args"].size() > 0
	return false

# [min, max] argument counts, or null when the method is unknown. max is -1
# for vararg methods. Null for native methods when the build keeps no argument
# lists: the engine then checks the call itself.
func _arity(obj, method):
	if not _native_arg_info and ClassDB.class_has_method(obj.get_class(), method):
		return null
	for entry in obj.get_method_list():
		if str(entry["name"]) == method:
			var total = entry["args"].size()
			var defaults = entry["default_args"].size() if entry.has("default_args") else 0
			if int(entry["flags"]) & FLAG_VARARG:
				return [total - defaults, -1]
			return [total - defaults, total]
	return null

# "" when every {"$ref": id} in the args names an allowed, live object;
# otherwise the reason it is refused.
func _check_refs(value):
	var t = typeof(value)
	if t == TYPE_ARRAY:
		for item in value:
			var inner = _check_refs(item)
			if inner != "":
				return inner
	elif t == TYPE_DICTIONARY:
		if value.has("$ref"):
			var found = instance_from_id(int(value["$ref"]))
			if found == null:
				return "no live object with id %s" % str(value["$ref"])
			if _is_self(found):
				return BRIDGE_HIDDEN
			if found is Script:
				return "a Script cannot be passed"
			if not _allowed_object(found):
				return OBJECT_HIDDEN
		for key in value.keys():
			var inner = _check_refs(value[key])
			if inner != "":
				return inner
	return ""

const MAX_PATH_EDITS = 20
const PATH_OVER_SYMBOLS = 999

# Edit paths inside rect (all their points inside) as one undo step: each
# path reloads its changed save data, then history.record_modify_path_v2
# records old and new data by path.
func _cmd_edit_paths(g, canvas, req):
	if not canvas.has_node("Paths"):
		return _err("Wonderdraft changed: no Paths layer under the canvas")
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not history.has_method("record_modify_path_v2"):
		return _err("Wonderdraft changed: the canvas history has no record_modify_path_v2")
	var rect = _rect_param(req)
	if not rect[0]:
		return _err(rect[1])
	var changes = []
	if req.has("points") and _dget(req, "points", null) != null:
		var got = _outline_param(g, req, 2, MAX_PATH_POINTS)
		if not got[0]:
			return _err(got[1])
		changes.append(["points", got[1]])
	if req.has("color") and _dget(req, "color", null) != null:
		var got_color = _hex_color_alpha(_dget(req, "color", null))
		if not got_color[0]:
			return _err(got_color[1])
		changes.append(["color", got_color[1]])
	if req.has("width") and _dget(req, "width", null) != null:
		var width = _num_param(req, "width", 4)
		if not width[0] or width[1] < MIN_PATH_WIDTH or width[1] > MAX_PATH_WIDTH:
			return _err("width must be from %s to %d" % [MIN_PATH_WIDTH, MAX_PATH_WIDTH])
		changes.append(["width", width[1]])
	if req.has("roughness") and _dget(req, "roughness", null) != null:
		var rough = _num_param(req, "roughness", 0)
		if not rough[0] or rough[1] < 0 or rough[1] > MAX_ROUGHNESS:
			return _err("roughness must be from 0 to %s" % MAX_ROUGHNESS)
		changes.append(["roughness", rough[1]])
	if req.has("style") and _dget(req, "style", null) != null:
		var style = _dget(req, "style", null)
		if typeof(style) != TYPE_STRING:
			return _err("style must be a string; see list_path_styles")
		style = _resolve_style(style, "res://textures/paths/", _path_styles(g))
		if not _path_styles(g).has(style):
			return _err("%s is not a path style; see list_path_styles" % style)
		changes.append(["style", style])
	if req.has("straight") and _dget(req, "straight", null) != null:
		var straight = _bool_param(req, "straight", false)
		if not straight[0]:
			return _err(straight[1])
		changes.append(["straight", straight[1]])
	if req.has("over_symbols") and _dget(req, "over_symbols", null) != null:
		var over = _bool_param(req, "over_symbols", false)
		if not over[0]:
			return _err(over[1])
		changes.append(["z_index", PATH_OVER_SYMBOLS if over[1] else 0])
	var path_layer = _path_layer_param(req)
	if not path_layer[0]:
		return _err(path_layer[1])
	if path_layer[1] != null:
		if req.has("over_symbols") and _dget(req, "over_symbols", null) != null:
			return _err("pass layer or over_symbols, not both")
		changes.append(["z_index", _path_layer_z(path_layer[1])])
	if changes.size() == 0:
		return _err("pass at least one of points, color, width, roughness, style, straight, over_symbols, layer")
	var chosen = []
	for node in canvas.get_node("Paths").get_children():
		if _has_property(node, "points") and _has_property(node, "roughness") and _item_inside("paths", node, rect[1]):
			chosen.append(node)
	var moving = false
	for change in changes:
		if change[0] == "points":
			moving = true
	if moving and chosen.size() > 1:
		return _err("%d paths match; points replaces one path's points, so narrow rect to one path" % chosen.size())
	if chosen.size() > MAX_PATH_EDITS:
		return _err("%d paths match; edit at most %d at a time" % [chosen.size(), MAX_PATH_EDITS])
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	for node in chosen:
		var missing = _missing(node, ["save", "load"], [])
		if missing != "":
			return _err(missing)

	var olds = {}
	var news = {}
	for node in chosen:
		if not node.has_meta("id"):
			return _err("Wonderdraft changed: a path has no id")
	for node in chosen:
		var data = node.save()
		olds[node.get_meta("id")] = node.save()
		for change in changes:
			if change[0] == "points":
				# Map pixels to the path's own (its position stays).
				var at = data["position"] if data.has("position") and typeof(data["position"]) == TYPE_VECTOR2 else Vector2(0, 0)
				var as_array = []
				for point in change[1]:
					as_array.append(point - at)
				data["points"] = var2str(as_array)
			else:
				data[change[0]] = change[1]
		node.load(data)

		if data.has("z_index"):
			node.set_meta("draw_in_front", int(data["z_index"]) == PATH_OVER_SYMBOLS)
		news[node.get_meta("id")] = node.save()
	if chosen.size() > 0:
		history.record_modify_path_v2(olds, news)
	if chosen.size() > 0:
		_mark_modified(g)
	var edited = {"edited": chosen.size()}
	if path_layer[1] != null:
		edited["layer_eyes"] = _layers_refresh()
	return _ok(edited)

const FX_SLIDER_RECORDS = {"coastal_fx_distance": ["landmass", "record_coastal_fx_distance", "old_coastal_fx"],
	"land_outline_blend": ["landmass", "record_outline_blend", "old_outline_blend"],
	"vignette": ["canvas", "record_vignette_strength_history", "old_vignette_strength"]}
const FX_COLOR_PREV = {"coastline_color": "prev_coastline_color", "land_outline_color": "prev_landmass_outline_color",
	"freshwater_color": "prev_freshwater_color", "freshwater_outline_color": "prev_freshwater_outline_color"}
const FX_PANEL = "FX_Scroll"
const FX_TAB = "Panel_Buttons/FX_Button"
const FX_CONTROLS = {
	"water_texture": "Margin/FX_Panel/Water_Texture_Option",
	"ground_texture": "Margin/FX_Panel/Ground_Texture_Option",
	"coastline_style": "Margin/FX_Panel/Coastline_Style_Option",
	"coastline_color": "Margin/FX_Panel/Coastal_Color_Button",
	"land_outline_color": "Margin/FX_Panel/Landmass_Outline_Color_Button",
	"freshwater_color": "Margin/FX_Panel/Freshwater_Color_Button",
	"freshwater_outline_color": "Margin/FX_Panel/Freshwater_Outline_Color_Button",
	"coastal_fx_distance": "Margin/FX_Panel/Coastal_FX_Slider",
	"land_outline_blend": "Margin/FX_Panel/Landmass_Outline_Blend_Slider",
	"vignette": "Margin/FX_Panel/Vignette_Slider",
	"color_filter": "Margin/FX_Panel/ColorFilterStrength_Slider",
}

func _fx_view(panel):
	var out = {}
	for key in FX_CONTROLS.keys():
		if not panel.has_node(FX_CONTROLS[key]):
			continue
		var control = panel.get_node(FX_CONTROLS[key])
		if control is Range:
			out[key] = control.value
		elif control is OptionButton:
			out[key] = control.get_item_text(control.selected) if control.selected >= 0 else null
			out[key + "_options"] = _option_items(control)
		elif control is ColorPickerButton:
			out[key] = _color_text(control.color)
	var fx_panel = panel.get_node("Margin/FX_Panel") if panel.has_node("Margin/FX_Panel") else null
	if fx_panel != null and fx_panel.has_method("get_color_grading"):
		var grading = fx_panel.get_color_grading()
		if typeof(grading) == TYPE_DICTIONARY and grading.has("offsets") and grading.has("colors"):
			var stops = []
			for i in range(min(grading["offsets"].size(), grading["colors"].size())):
				stops.append([stepify(float(grading["offsets"][i]), 0.001), _color_text(grading["colors"][i])])
			out["color_grading"] = stops
	return out

const MAX_GRADING_STOPS = 8

func _grading_param(req):
	var raw = _dget(req, "color_grading", null)
	var usage = "color_grading must be 2 to %d [offset 0-1, \"#rrggbb\"] stops, offsets rising" % MAX_GRADING_STOPS
	if typeof(raw) != TYPE_ARRAY or raw.size() < 2 or raw.size() > MAX_GRADING_STOPS:
		return [false, usage]
	var offsets = []
	var colors = []
	for stop in raw:
		if typeof(stop) != TYPE_ARRAY or stop.size() != 2 or (typeof(stop[0]) != TYPE_INT and typeof(stop[0]) != TYPE_REAL):
			return [false, usage]
		var at = float(stop[0])
		if at < 0 or at > 1 or (offsets.size() > 0 and at < offsets[offsets.size() - 1]):
			return [false, usage]
		var got = _hex_color(stop[1])
		if not got[0]:
			return [false, usage]
		offsets.append(at)
		colors.append(got[1])
	return [true, {"offsets": offsets, "colors": colors}]

func _cmd_set_map_style(g, req):
	var panel_path = PANELS_PATH + "/" + FX_PANEL
	if not has_node(panel_path) or not has_node(PANELS_PATH + "/" + FX_TAB):
		return _err("Wonderdraft changed: no Map Effects panel")
	var panel = get_node(panel_path)
	var wanted = []
	for key in FX_CONTROLS.keys():
		if not req.has(key) or _dget(req, key, null) == null:
			continue
		if not panel.has_node(FX_CONTROLS[key]):
			return _err("Wonderdraft changed: no %s in the Map Effects panel" % FX_CONTROLS[key])
		var control = panel.get_node(FX_CONTROLS[key])
		var value = _dget(req, key, null)
		if control is Range and ((typeof(value) != TYPE_INT and typeof(value) != TYPE_REAL) or float(value) < control.min_value or float(value) > control.max_value):
			return _err("%s must be a number from %s to %s" % [key, control.min_value, control.max_value])
		if control is OptionButton and (typeof(value) != TYPE_STRING or not _option_items(control).has(value)):
			return _err("%s must be one of: %s" % [key, PoolStringArray(_option_items(control)).join(", ")])
		if control is ColorPickerButton and not _hex_color_alpha(value)[0]:
			return _err("%s must be \"#rrggbb\" or \"#rrggbbaa\"" % key)
		wanted.append([key, control, value])

	var sharpen = null
	var labels = get_node(CANVAS_PATH + "/Labels") if has_node(CANVAS_PATH + "/Labels") else null
	if req.has("sharpen_labels") and _dget(req, "sharpen_labels", null) != null:
		var got_sharpen = _bool_param(req, "sharpen_labels", false)
		if not got_sharpen[0]:
			return _err(got_sharpen[1])
		if labels == null or not labels.has_method("set_sharpen") or not _has_property(labels, "sharpen"):
			return _err("Wonderdraft changed: the label tool has no set_sharpen")
		sharpen = got_sharpen[1]
	var grading = null
	var fx_node = panel.get_node("Margin/FX_Panel") if panel.has_node("Margin/FX_Panel") else null
	if req.has("color_grading") and _dget(req, "color_grading", null) != null:
		var got_grading = _grading_param(req)
		if not got_grading[0]:
			return _err(got_grading[1])
		if fx_node == null or not fx_node.has_method("update_color_grading") or not fx_node.has_method("get_color_grading"):
			return _err("Wonderdraft changed: the Map Effects panel has no update_color_grading")
		grading = got_grading[1]
	var before = _fx_view(panel)
	if labels != null and _has_property(labels, "sharpen"):
		before["sharpen_labels"] = _oget(labels, "sharpen") == true
	if wanted.size() == 0 and sharpen == null and grading == null:
		return _ok({"style": before})
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	if sharpen != null:
		if (_oget(labels, "sharpen") == true) != sharpen:
			labels.set_sharpen(sharpen)
			_unrecorded_changes = true
			_mark_modified(g)
		_sync_panel(LABEL_PANEL, {LABEL_SHARPEN: sharpen})
	if grading != null:
		var data = fx_node.get_color_grading()
		data["offsets"] = grading["offsets"]
		data["colors"] = grading["colors"]
		fx_node.update_color_grading(data)
		_unrecorded_changes = true
		_mark_modified(g)
	if wanted.size() == 0:
		var only = _fx_view(panel)
		var was = {}
		if sharpen != null:
			only["sharpen_labels"] = sharpen
			was["sharpen_labels"] = before["sharpen_labels"]
		if grading != null and before.has("color_grading"):
			was["color_grading"] = before["color_grading"]
		return _ok({"style": only, "previous": was})
	var shown = panel.visible
	if not shown:
		_snapshot_panels()
		get_node(PANELS_PATH + "/" + FX_TAB).emit_signal("pressed")
	var unrecorded = false
	var canvas = get_node(CANVAS_PATH)
	var fx_panel = panel.get_node("Margin/FX_Panel") if panel.has_node("Margin/FX_Panel") else null
	for item in wanted:
		var control = item[1]
		if control is Range:
			if control.value == float(item[2]):
				# Unchanged: applied again, nothing to record.
				control.emit_signal("value_changed", float(item[2]))
				continue
			var record = FX_SLIDER_RECORDS[item[0]] if FX_SLIDER_RECORDS.has(item[0]) else null
			var owner_node = null
			if record != null:
				owner_node = canvas if record[0] == "canvas" else (canvas.get_node("Landmass") if canvas.has_node("Landmass") else null)
			var recordable = owner_node != null and owner_node.has_method(record[1]) and _has_property(owner_node, record[2])
			if recordable:
				owner_node.set(record[2], control.value)
			var problem_range = _apply_option(control, FX_CONTROLS[item[0]], item[2])
			if problem_range != "":
				if not shown:
					_back_to_tool_tab()
				return _err(problem_range)
			if recordable:
				owner_node.call(record[1])
			else:
				unrecorded = true
			continue
		var problem = _apply_option(control, FX_CONTROLS[item[0]], item[2])
		if problem != "":
			if not shown:
				_back_to_tool_tab()
			return _err(problem)
		if control is ColorPickerButton and FX_COLOR_PREV.has(item[0]) and fx_panel != null and _has_property(fx_panel, FX_COLOR_PREV[item[0]]):
			fx_panel.set(FX_COLOR_PREV[item[0]], control.color)
	if not shown:
		_back_to_tool_tab()
	if unrecorded:
		_unrecorded_changes = true
	_mark_modified(g)
	var now = _fx_view(panel)
	if labels != null and _has_property(labels, "sharpen"):
		now["sharpen_labels"] = _oget(labels, "sharpen") == true
	var previous = {}
	for key in before.keys():
		if not key.ends_with("_options"):
			previous[key] = before[key]
			now.erase(key + "_options")
	return _ok({"style": now, "previous": previous})

func _back_to_tool_tab():
	var tool_tab = PANELS_PATH + "/Panel_Buttons/Tool_Button"
	if has_node(tool_tab):
		get_node(tool_tab).emit_signal("pressed")
	_restore_panels()

const OWL_PANEL = "Warlock_Panel"
const OWL_OPTIONS = {"coastlines": "Page2/Coastlines_Checkbox", "ground": "Page2/Ground_Checkbox",
	"mountains": "Page2/Mountains_Checkbox", "forests": "Page2/Forests_Checkbox", "settlements": "Page2/Settlements_Checkbox"}
const OWL_AMOUNTS = {"mountain_amount": "Page2/Mountain_Slider/Slider", "tree_amount": "Page2/Tree_Slider/Slider"}

func _cmd_rest_of_the_owl(g, canvas, req):
	var panel_path = PANELS_PATH + "/" + OWL_PANEL
	if not has_node(panel_path):
		return _err("Wonderdraft changed: no Rest of the Owl (Warlock panel)")
	var panel = get_node(panel_path)
	var owl_paths = ["Page1", "Page2", "Page1/Ready_Button", "Page2/Buttons/Run_Button", "Page2/Buttons/Done_Button"]
	for key in OWL_OPTIONS.keys():
		owl_paths.append(OWL_OPTIONS[key])
	for key in OWL_AMOUNTS.keys():
		owl_paths.append(OWL_AMOUNTS[key])
	for path in owl_paths:
		if not panel.has_node(path):
			return _err("Wonderdraft changed: the Warlock panel has no %s" % path)
	var toggles = []
	for key in OWL_OPTIONS.keys():
		if req.has(key) and _dget(req, key, null) != null:
			var got = _bool_param(req, key, true)
			if not got[0]:
				return _err(got[1])
			toggles.append([panel.get_node(OWL_OPTIONS[key]), got[1]])
	var amounts = []
	for key in OWL_AMOUNTS.keys():
		if req.has(key) and _dget(req, key, null) != null:
			var slider = panel.get_node(OWL_AMOUNTS[key])
			var got_amount = _num_param(req, key, 0)
			if not got_amount[0] or got_amount[1] < slider.min_value or got_amount[1] > slider.max_value:
				return _err("%s must be a number from %s to %s" % [key, slider.min_value, slider.max_value])
			amounts.append([slider, got_amount[1]])
	var run = _bool_param(req, "run", true)
	if not run[0]:
		return _err(run[1])
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	if _busy(g) != "":
		return _err("Wonderdraft is busy (%s); try again when it finishes" % _busy(g))
	if not panel.visible:
		return _err("Rest of the Owl is not open; start it with new_map(owl=true), shape the land, then call this")
	var close = _bool_param(req, "close", false)
	if not close[0]:
		return _err(close[1])
	if close[1]:
		if panel.get_node("Page2").visible:
			panel.get_node("Page2/Buttons/Done_Button").emit_signal("pressed")
			return _ok({"stage": "closed"})
		return _err("Rest of the Owl is still on its first page; finish it first")
	if _owl_pending:
		return _err("Rest of the Owl is still working; wait until status is no longer busy")
	if panel.get_node("Page1").visible:
		# Ready works on the sketched land and can take a while: pressed after
		# this reply, and the options page follows (the server waits and
		# calls again).
		_owl_press(panel.get_node("Page1/Ready_Button"))
		return _ok({"stage": "preparing", "busy": "owl"})
	for t in toggles:
		_set_toggle(t[0], t[1])
	for a in amounts:
		a[0].value = a[1]
	var options = {}
	for key in OWL_OPTIONS.keys():
		options[key] = panel.get_node(OWL_OPTIONS[key]).pressed
	for key in OWL_AMOUNTS.keys():
		options[key] = panel.get_node(OWL_AMOUNTS[key]).value
	if not run[1]:
		return _ok({"stage": "options", "ran": false, "options": options})

	for list_name in ["mountain_sprites", "tree_sprites", "hill_sprites", "city_sprites"]:
		var placed = _oget(panel, list_name) if _has_property(panel, list_name) else null
		if typeof(placed) == TYPE_ARRAY and placed.size() > 0:
			return _err("Rest of the Owl has already run on this map; running it again would remove what it placed (and can crash Wonderdraft if any was deleted). Close it (close=true) and edit the map with the other tools")
	var land_read = _oget(panel, "landmass_created") if _has_property(panel, "landmass_created") else false
	if land_read != true and not options["coastlines"]:
		return _err("the first Run needs coastlines on: Rest of the Owl reads the land's shape there, and the other steps need it")
	if options["settlements"] and canvas.has_node("Paths") and canvas.get_node("Paths").get_child_count() > 0:
		return _err("settlements would delete all %d paths on the map first, and that can't be undone; pass settlements=false, or delete the paths (edit_paths) and draw them after" % canvas.get_node("Paths").get_child_count())

	_owl_press(panel.get_node("Page2/Buttons/Run_Button"))
	return _ok({"stage": "running", "ran": true, "options": options, "busy": "owl",
		"undo": "only the roads are undoable; save first to keep a way back"})

var _owl_pending = false
# Frames still to wait after a press before the Owl's work is all in.
var _owl_settle = 0
const OWL_SETTLE_FRAMES = 10

func _owl_press(button):
	_owl_pending = true
	call_deferred("_owl_pressed", button)

func _owl_pressed(button):
	button.emit_signal("pressed")
	_owl_pending = false
	_owl_settle = OWL_SETTLE_FRAMES
	var g = get_node(GLOBAL_PATH) if has_node(GLOBAL_PATH) else null
	if g != null:
		_mark_modified(g)

const MAX_REGION_EDITS = 20

func _cmd_edit_regions(g, canvas, req):
	if not canvas.has_node("Territories"):
		return _err("Wonderdraft changed: no Territories layer under the canvas")
	var layer = canvas.get_node("Territories")
	var missing = _missing(layer, ["save_territory", "record_edit", "set_color", "set_inner_opacity", "set_width", "set_smoothing"], ["selected", "selected_old_data", "width", "smoothing"])
	if missing != "":
		return _err(missing)
	var rect = _rect_param(req)
	if not rect[0]:
		return _err(rect[1])
	var changes = {}
	if req.has("points") and _dget(req, "points", null) != null:
		var got = _outline_param(g, req, 3, MAX_TERRITORY_POINTS)
		if not got[0]:
			return _err(got[1])
		var as_array = []
		for point in got[1]:
			as_array.append(point)
		changes["points"] = var2str(as_array)
	if req.has("color") and _dget(req, "color", null) != null:
		var got_color = _hex_color(_dget(req, "color", null))
		if not got_color[0]:
			return _err(got_color[1])
		changes["color"] = got_color[1]
	for key in ["opacity", "smoothing"]:
		if req.has(key) and _dget(req, key, null) != null:
			var v = _num_param(req, key, 0)
			if not v[0] or v[1] < 0 or v[1] > 1:
				return _err("%s must be from 0 to 1" % key)
			changes[key] = v[1]
	if req.has("width") and _dget(req, "width", null) != null:
		var w = _num_param(req, "width", 10)
		if not w[0] or w[1] < MIN_REGION_WIDTH or w[1] > MAX_REGION_WIDTH:
			return _err("width must be from %d to %d" % [MIN_REGION_WIDTH, MAX_REGION_WIDTH])
		changes["width"] = w[1]
	if req.has("style") and _dget(req, "style", null) != null:
		var style = _dget(req, "style", null)
		if typeof(style) != TYPE_STRING:
			return _err("style must be a string; see list_styles")
		style = _resolve_style(style, BORDER_STYLE_DIR, _texture_names(_oget(g, "border_styles")))
		if not _texture_names(_oget(g, "border_styles")).has(style):
			return _err("%s is not a border style; see list_styles" % style)
		changes["style"] = style
	if changes.empty():
		return _err("pass at least one of points, color, opacity, width, smoothing, style")
	var chosen = []
	for node in layer.get_children():
		if _has_property(node, "_color") and _item_inside("paths", node, rect[1]):
			chosen.append(node)
	if changes.has("points") and chosen.size() > 1:
		return _err("%d regions match; points replaces one region's outline, so narrow rect to one region" % chosen.size())
	if chosen.size() > MAX_REGION_EDITS:
		return _err("%d regions match; edit at most %d at a time (each is an undo step)" % [chosen.size(), MAX_REGION_EDITS])
	if chosen.size() == 0:
		return _ok({"edited": 0})
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	for node in chosen:
		if changes.has("style") and not node.has_method("set_style_by_path"):
			return _err("Wonderdraft changed: a region has no set_style_by_path")
		if changes.has("points") and not node.has_method("set_points"):
			return _err("Wonderdraft changed: a region has no set_points")
	var pressed = _press_tool(canvas, "edit_territory")
	if not pressed[0]:
		return _err(pressed[1])
	# The tool's own defaults (its setters may change them as a user's would).
	var saved = {}
	for key in ["width", "smoothing", "style", "color", "opacity", "inner_opacity"]:
		if _has_property(layer, key):
			saved[key] = _oget(layer, key)
	var done = 0
	for node in chosen:
		var old = layer.save_territory(node)
		if typeof(old) != TYPE_DICTIONARY:
			break
		layer.set("selected", node)
		layer.set("selected_old_data", old)

		if changes.has("points") and node.has_method("set_points"):
			var local = []
			var at = _item_offset(node)
			for point in str2var(changes["points"]):
				local.append(point - at)
			node.set_points(local)
			if node.has_method("update_points"):
				node.update_points(true)
		if changes.has("color"):
			layer.set_color(changes["color"])
		if changes.has("opacity"):
			layer.set_inner_opacity(changes["opacity"])
		if changes.has("width"):
			layer.set_width(changes["width"])
		if changes.has("smoothing"):
			layer.set_smoothing(changes["smoothing"])
		if changes.has("style") and node.has_method("set_style_by_path"):
			node.set_style_by_path(changes["style"])
		if _has_property(layer, "selected_changed"):
			layer.set("selected_changed", true)
		layer.record_edit(node)
		done += 1
	for key in saved.keys():
		layer.set(key, saved[key])
	layer.set("selected", null)
	layer.set("selected_old_data", null)
	_reselect(canvas, pressed[2])
	_mark_modified(g)
	return _ok({"edited": done})

const LASSO_ACTIONS = ["state", "select", "mirror", "lift", "copy", "cut", "paste", "move", "scale", "rotate", "confirm", "cancel", "done"]
# The tool before the lasso was selected (done puts it back).
var _lasso_previous = null
# [Wonderdraft's land clipboard] before a bridge copy or cut, put back at done.
var _lasso_clipboard = []
# Until when (msec) a turned piece's confirm may still be rendering.
var _lasso_confirming = null
const LASSO_CONFIRM_MS = 3000

func _lasso_state(lasso):
	var out = {}
	for key in ["active", "closed", "is_pasted", "is_capturing", "awaiting_change", "offset", "rect", "pre_drag_rotation"]:
		if _has_property(lasso, key):
			out[key] = _enc(_oget(lasso, key), 1, false)
	out["points"] = _oget(lasso, "points").size() if _has_property(lasso, "points") else 0
	out["holding"] = _has_property(lasso, "clipping") and _oget(lasso, "clipping") != null
	if _has_property(lasso, "rotation"):
		out["rotation"] = lasso.rotation
	# The piece's turn and size, from its corner handles: anchors are
	# [top-left, bottom-right, top-right, bottom-left] before the offset.
	var anchors = _oget(lasso, "anchors") if _has_property(lasso, "anchors") else null
	var rect = _oget(lasso, "rect") if _has_property(lasso, "rect") else null
	if out["holding"] and typeof(anchors) == TYPE_ARRAY and anchors.size() == 4 and typeof(anchors[0]) == TYPE_VECTOR2 and typeof(anchors[2]) == TYPE_VECTOR2 and typeof(rect) == TYPE_RECT2:
		var angle = rad2deg((anchors[2] - anchors[0]).angle())
		out["angle"] = stepify(angle, 0.01)
		out["size"] = [stepify(rect.size.x, 0.01), stepify(rect.size.y, 0.01)]
	return out

# The floating piece's sprite, where the lasso's update() puts it each frame:
# set at once so a confirm in the same frame renders it in place.
func _lasso_place_preview(lasso):
	var preview = _oget(lasso, "preview")
	if typeof(preview) != TYPE_OBJECT or preview == null or not (preview is Node2D):
		return
	preview.position = _oget(lasso, "rect").position + _oget(lasso, "preview_offset") * preview.scale + _oget(lasso, "offset")

func _cmd_lasso_land(g, canvas, req):
	if not canvas.has_node("Landmass/Landmass_Lasso"):
		return _err("Wonderdraft changed: no Landmass/Landmass_Lasso under the canvas")
	var lasso = canvas.get_node("Landmass/Landmass_Lasso")
	var action = _dget(req, "action", "state")
	if typeof(action) != TYPE_STRING or not LASSO_ACTIONS.has(action):
		return _err("action must be one of: %s" % PoolStringArray(LASSO_ACTIONS).join(", "))
	if action == "state":
		return _ok({"lasso": _lasso_state(lasso), "tool_is_lasso": _oget(canvas, "current_tool") == lasso})
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var holding = _has_property(lasso, "clipping") and _oget(lasso, "clipping") != null
	if action == "select":
		var got = _outline_param(g, req, 3, MAX_OUTLINE_POINTS)
		if not got[0]:
			return _err(got[1])
		var points = PoolVector2Array()
		for point in got[1]:
			points.append(point)
		if Geometry.triangulate_polygon(points).size() == 0:
			return _err("the outline could not be triangulated: its edges must not cross")

		if _oget(lasso, "is_pasted") == true or holding:
			return _err("a piece of land is lifted or pasted; confirm or cancel it first")
		if _oget(canvas, "current_tool") != lasso:
			var pressed = _press_tool(canvas, "lasso")
			if not pressed[0]:
				return _err(pressed[1])
			_lasso_previous = pressed[2]
		elif _lasso_previous == null:
			# The user's own tool is the lasso: done leaves it selected.
			_lasso_previous = lasso
		lasso.set("points", points)
		lasso.finish()
		return _ok({"lasso": _lasso_state(lasso)})
	if action == "done":
		if holding and lasso.has_method("cancel_move"):
			lasso.cancel_move()
		if _oget(canvas, "current_tool") == lasso and _lasso_previous != lasso:
			_reselect(canvas, _lasso_previous)
		_lasso_previous = null
		_lasso_restore_clipboard(g)
		return _ok({"lasso": _lasso_state(lasso)})
	if _oget(canvas, "current_tool") != lasso:
		return _err("select an outline first (action select)")
	if action == "move" or action == "scale" or action == "rotate":
		if not holding:
			return _err("%s works on a lifted or pasted piece; lift or paste first" % action)
		var missing = _missing(lasso, ["update_anchors", "update_points"], ["rect", "offset", "preview", "preview_offset"])
		if missing != "":
			return _err(missing)
		var preview = _oget(lasso, "preview")
		if typeof(preview) != TYPE_OBJECT or preview == null or not (preview is Node2D):
			return _err("Wonderdraft changed: the lasso's piece has no preview sprite")
		if action == "move":
			var m = _dget(req, "offset", null)
			if typeof(m) != TYPE_ARRAY or m.size() != 2 or (typeof(m[0]) != TYPE_INT and typeof(m[0]) != TYPE_REAL) or (typeof(m[1]) != TYPE_INT and typeof(m[1]) != TYPE_REAL):
				return _err("offset must be [dx, dy] in map pixels")
			lasso.set("offset", _oget(lasso, "offset") + Vector2(float(m[0]), float(m[1])))
			lasso.update_points()
		elif action == "scale":
			var size = _dget(req, "size", null)
			if typeof(size) != TYPE_ARRAY or size.size() != 2 or (typeof(size[0]) != TYPE_INT and typeof(size[0]) != TYPE_REAL) or (typeof(size[1]) != TYPE_INT and typeof(size[1]) != TYPE_REAL):
				return _err("size must be [width, height] in map pixels")
			if size[0] < 8 or size[1] < 8 or size[0] > 16384 or size[1] > 16384:
				return _err("size must be from 8 to 16384 pixels each way")
			if abs(preview.rotation) > 0.0001:
				return _err("scale before rotating: the piece is turned")

			var base = _oget(lasso, "preview_offset") * 2.0
			if base.x <= 0 or base.y <= 0:
				return _err("Wonderdraft changed: the piece has no size")
			var rect = _oget(lasso, "rect")
			var wanted = Vector2(float(size[0]), float(size[1]))
			lasso.set("rect", Rect2(rect.position, wanted))
			preview.scale = wanted / base
			lasso.update_points()
			lasso.update_anchors()
		else:
			var turn = _num_param(req, "degrees", null)
			if not turn[0] or turn[1] == null or abs(turn[1]) > 360 or turn[1] == 0:
				return _err("degrees must be a number from -360 to 360, not 0 (clockwise positive)")
			# What dragging outside a corner sets: the sprite's rotation,
			# about the piece's centre (clockwise positive on the map).
			preview.rotation += deg2rad(turn[1])
			lasso.update_anchors()
		_lasso_place_preview(lasso)
		lasso.update()
		return _ok({"lasso": _lasso_state(lasso)})
	var method = {"mirror": "mirror", "lift": "prepare_move", "copy": "copy", "cut": "cut", "paste": "paste", "confirm": "confirm_move", "cancel": "cancel_move"}[action]
	if not lasso.has_method(method):
		return _err("Wonderdraft changed: the lasso has no %s" % method)
	if (action == "confirm" or action == "cancel") and not holding:
		return _err("nothing is lifted or pasted to %s" % action)
	if (action == "lift" or action == "mirror") and holding:
		return _err("a piece is already lifted or pasted; confirm or cancel it first")
	if (action == "lift" or action == "mirror" or action == "copy" or action == "cut") and _oget(lasso, "closed") != true:
		return _err("select an outline first (action select)")
	if action == "paste" and holding:
		# Wonderdraft would ask in a dialog whether to put the held piece down.
		return _err("a piece is already lifted or pasted; confirm or cancel it first")
	if (action == "copy" or action == "cut") and _lasso_clipboard.empty() and _has_property(g, "landmass_clipping"):
		_lasso_clipboard = [_oget(g, "landmass_clipping")]
	if action == "confirm":
		var preview_node = _oget(lasso, "preview") if _has_property(lasso, "preview") else null
		if typeof(preview_node) == TYPE_OBJECT and preview_node != null and preview_node is Node2D:
			_lasso_place_preview(lasso)
			if preview_node.rotation != 0:
				_lasso_confirming = OS.get_ticks_msec() + LASSO_CONFIRM_MS
	lasso.call(method)
	if ["mirror", "lift", "cut", "confirm", "cancel"].has(action):
		_mark_modified(g)
	return _ok({"lasso": _lasso_state(lasso)})

# Wonderdraft's land clipboard as it was before the bridge's copy or cut
# (global.landmass_clipping), and the panel's Paste button with it.
func _lasso_restore_clipboard(g):
	if _lasso_clipboard.empty():
		return
	g.set("landmass_clipping", _lasso_clipboard[0])
	_lasso_clipboard = []
	var panel = PANELS_PATH + "/Landmass_Lasso_Panel"
	if has_node(panel) and get_node(panel).has_method("update_paste_button"):
		get_node(panel).update_paste_button()

const SYMBOL_LAYERS_GRID = "Layers_Panel/Layers_Container/Layers_Scroll/GridContainer"

func _symbol_layer_rows():
	var rows = {}
	var path = PANELS_PATH + "/" + SYMBOL_LAYERS_GRID
	if not has_node(path):
		return rows
	var kids = get_node(path).get_children()
	for i in range(kids.size()):
		var node = kids[i]
		if not str(node.name).begins_with("Layer_Offset") and not str(node.name).begins_with("@Layer_Offset"):
			continue
		if i < 3 or not (node is Label) or not node.text.is_valid_integer():
			continue
		var vis = kids[i - 3]
		var lock = kids[i - 2]
		var name = kids[i - 1]
		if not (vis is BaseButton) or not (lock is BaseButton) or not (name is LineEdit):
			continue

		if not node.visible or not vis.visible:
			continue
		rows[int(node.text)] = [vis, lock, name]
	return rows

func _cmd_symbol_layers(g, req):
	var panel_path = PANELS_PATH + "/Layers_Panel"
	if not has_node(panel_path):
		return _err("Wonderdraft changed: no Symbol Layers panel")
	var rows = _symbol_layer_rows()
	if rows.empty():
		return _err("Wonderdraft changed: no symbol layer rows in the Symbol Layers panel")
	var enable_path = panel_path + "/Enable_CheckButton"
	var changes = _dget(req, "layers", [])
	if typeof(changes) != TYPE_ARRAY or changes.size() > 11:
		return _err("layers must be a list of up to 11 {layer, visible, locked, name}")
	var plan = []
	for item in changes:
		if typeof(item) != TYPE_DICTIONARY:
			return _err("each layer change must be an object with layer and visible, locked or name")
		var number = _dget(item, "layer", null)
		if (typeof(number) != TYPE_INT and typeof(number) != TYPE_REAL) or not rows.has(int(number)) or float(number) != floor(float(number)):
			return _err("layer must be a whole number from -5 to 5")
		var row = rows[int(number)]
		for key in ["visible", "locked"]:
			if item.has(key) and typeof(_dget(item, key, null)) != TYPE_BOOL and _dget(item, key, null) != null:
				return _err("%s must be true or false" % key)
		if item.has("name") and _dget(item, "name", null) != null:
			var text = _dget(item, "name", null)
			if typeof(text) != TYPE_STRING or text.length() > 40:
				return _err("name must be text up to 40 characters")
		plan.append([row, item])
	var enabled = _dget(req, "enabled", null)
	if enabled != null and typeof(enabled) != TYPE_BOOL:
		return _err("enabled must be true or false")
	if enabled != null and not has_node(enable_path):
		return _err("Wonderdraft changed: no Layer Management switch")
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	for step in plan:
		var row = step[0]
		var item = step[1]
		if item.has("visible") and _dget(item, "visible", null) != null:
			_set_toggle(row[0], _dget(item, "visible", true))
		if item.has("locked") and _dget(item, "locked", null) != null:
			_set_toggle(row[1], _dget(item, "locked", false))
		if item.has("name") and _dget(item, "name", null) != null:
			_apply_option(row[2], "name", _dget(item, "name", ""))
	# Last: switching Layer Management may rebuild the rows.
	if enabled != null:
		_set_toggle(get_node(enable_path), enabled)
	if plan.size() > 0 or enabled != null:
		_unrecorded_changes = true
		_mark_modified(g)
	var out = []
	var numbers = rows.keys()
	numbers.sort()
	numbers.invert()
	rows = _symbol_layer_rows()
	for number in numbers:
		if not rows.has(number):
			continue
		var row = rows[number]
		out.append({"layer": number, "visible": row[0].pressed, "locked": row[1].pressed, "name": row[2].text})
	return _ok({"enabled": get_node(enable_path).pressed if has_node(enable_path) else null, "layers": out})

# Menu > Create Detail Map: a new map made from an area of this one, zoomed
# (Area_Creator_Dialog: X/Y/W/H, Zoom 1-10, what to include, Create). Like a
# new map it replaces the open one, so it is refused with unsaved work.
const DETAIL_BOX = "/root/Editor/Area_Creator_Dialog/MarginContainer/Main_Container"
const DETAIL_INCLUDE = {"symbols": "Symbols_CheckBox", "trees": "Trees_CheckBox", "mountains": "Mountains_CheckBox",
	"paths": "Paths_CheckBox", "labels": "Labels_CheckBox"}

func _cmd_detail_map(g, canvas, req):
	if not has_node(DETAIL_BOX + "/Buttons/Create_Button"):
		return _err("Wonderdraft changed: no Create Detail Map dialog")
	var box = get_node(DETAIL_BOX)
	var rect = _rect_param(req)
	if not rect[0]:
		return _err(rect[1])
	var area = Rect2(round(rect[1].position.x), round(rect[1].position.y), round(rect[1].size.x), round(rect[1].size.y))
	var mw = float(_oget(g, "map_width"))
	var mh = float(_oget(g, "map_height"))
	if area.position.x < 0 or area.position.y < 0 or area.end.x > mw or area.end.y > mh or area.size.x < 1 or area.size.y < 1:
		return _err("rect must lie inside the map (%s x %s)" % [mw, mh])
	var zoom = _num_param(req, "zoom", 4)
	if not zoom[0] or zoom[1] < 1 or zoom[1] > 10:
		return _err("zoom must be from 1 to 10")
	if area.size.x * zoom[1] > 8192 or area.size.y * zoom[1] > 8192:
		return _err("the detail map would be %d x %d; at most 8192 each way (shrink rect or zoom)" % [area.size.x * zoom[1], area.size.y * zoom[1]])
	var include = {}
	for key in DETAIL_INCLUDE.keys():
		var got = _bool_param(req, key, true)
		if not got[0]:
			return _err(got[1])
		include[key] = got[1]
	if _unsaved_work(g, canvas):
		return _err("the open map has unsaved changes; save it first (a detail map replaces it)")
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var dialog = get_node("/root/Editor/Area_Creator_Dialog")
	if not canvas.has_node("Last/Selected_Area") or not _has_property(dialog, "selected_area"):
		return _err("Wonderdraft changed: no area selection for Create Detail Map")
	var picker = canvas.get_node("Last/Selected_Area")
	var missing = _missing(picker, ["on_select_area", "stop"], ["drag_start_position", "drag_end_position", "dragbox", "selected"])
	if missing != "":
		return _err(missing)
	for path in ["Buttons/Select_Area_Button", "Zoom/Zoom_SpinBox"]:
		if not box.has_node(path):
			return _err("Wonderdraft changed: no %s in the detail map dialog" % path)
	var old_history = _oget(canvas, "history")
	dialog.popup_centered()

	box.get_node("Buttons/Select_Area_Button").emit_signal("pressed")
	picker.set("drag_start_position", area.position)
	picker.set("drag_end_position", area.end)
	picker.set("dragbox", area)
	picker.set("selected", true)
	picker.on_select_area()
	if typeof(_oget(dialog, "selected_area")) != TYPE_RECT2:
		picker.stop()
		dialog.hide()
		return _err("Wonderdraft did not take the area (nothing was created)")
	if not dialog.visible:
		dialog.popup_centered()
	var values = {"Zoom/Zoom_SpinBox": zoom[1]}
	for path in values.keys():
		var spin = box.get_node(path)
		if spin.value == values[path]:
			spin.emit_signal("value_changed", values[path])
		else:
			spin.value = values[path]
	for key in include.keys():
		var path = "Include_Checklist/" + DETAIL_INCLUDE[key]
		if box.has_node(path):
			_set_toggle(box.get_node(path), include[key])
	var resolution = box.get_node("Resolution").text if box.has_node("Resolution") else ""
	var used_zoom = box.get_node("Zoom/Zoom_SpinBox").value
	box.get_node("Buttons/Create_Button").emit_signal("pressed")
	_unrecorded_changes = false
	_made_map = {}
	return _ok({"rect": [area.position.x, area.position.y, area.size.x, area.size.y], "zoom": used_zoom,
		"include": include, "resolution": resolution, "creating": true,
		"old_history": old_history.get_instance_id() if typeof(old_history) == TYPE_OBJECT and old_history != null else 0})

# Changes when a step is recorded, even with the history full (its undo limit):
# the step count and the newest live record.
func _history_steps(canvas):
	var history = _oget(canvas, "history")
	if typeof(history) != TYPE_OBJECT or history == null or not _has_property(history, "records"):
		return ""
	var live = history.records.size() - int(_oget(history, "undone_count"))
	var top = 0
	if live > 0:
		var record = history.records[live - 1]
		top = hash(record) if typeof(record) == TYPE_DICTIONARY else (record.get_instance_id() if typeof(record) == TYPE_OBJECT and record != null else 0)
	return "%d:%d" % [live, top]

# The Wizard panel's Invert (land becomes water and water land).
func _cmd_invert_land(g, canvas):
	if not has_node(WIZARD_PATH + "/Invert_Button"):
		return _err("Wonderdraft changed: no Invert button in the Wizard panel")
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	if _busy(g) != "":
		return _err("Wonderdraft is busy (%s); try again when it finishes" % _busy(g))
	var before = _history_steps(canvas)
	# The Wizard button selects no tool (it only shows its panel), so the
	# panel's Invert is pressed as is.
	get_node(WIZARD_PATH + "/Invert_Button").emit_signal("pressed")
	_mark_modified(g)
	return _ok({"inverted": true, "recorded": _history_steps(canvas) != before})

func _cmd_randomize_water(g, req):
	var panel = PANELS_PATH + "/Water_Panel"
	for part in ["Random_Mirroring_CheckButton", "Random_Offset_CheckButton"]:
		if not has_node(panel + "/" + part):
			return _err("Wonderdraft changed: no %s in the Water panel" % part)
	var panel_node = get_node(panel)
	var missing = _missing(panel_node, ["randomize_water", "set_stain"], [])
	var canvas = get_node(CANVAS_PATH)
	if missing == "" and not canvas.has_node("Water"):
		missing = "Wonderdraft changed: no Water layer"
	var water = canvas.get_node("Water") if missing == "" else null
	if missing == "":
		missing = _missing(water, [], ["flip_h", "flip_v", "texture_offset", "stain"])
	var history = _oget(canvas, "history")
	if missing == "" and (typeof(history) != TYPE_OBJECT or history == null or not history.has_method("record_randomize_water")):
		missing = "Wonderdraft changed: the history has no record_randomize_water"
	if missing != "":
		return _err(missing)
	var mirrors = _bool_param(req, "mirrors", get_node(panel + "/Random_Mirroring_CheckButton").pressed)
	var offsets = _bool_param(req, "offsets", get_node(panel + "/Random_Offset_CheckButton").pressed)
	var keep = _bool_param(req, "keep_stain", true)
	for got in [mirrors, offsets, keep]:
		if not got[0]:
			return _err(got[1])
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	_set_toggle(get_node(panel + "/Random_Mirroring_CheckButton"), mirrors[1])
	_set_toggle(get_node(panel + "/Random_Offset_CheckButton"), offsets[1])
	var old = {"flip_h": water.flip_h, "flip_v": water.flip_v, "offset": water.texture_offset, "stain": water.stain}
	panel_node.randomize_water()
	if keep[1]:
		panel_node.set_stain(old["stain"])
	var new = {"flip_h": water.flip_h, "flip_v": water.flip_v, "offset": water.texture_offset, "stain": water.stain}
	history.record_randomize_water(old, new)
	# The panel's own stain undo starts from here (it doesn't follow a
	# randomized stain by itself).
	if _has_property(panel_node, "prev_stain"):
		panel_node.set("prev_stain", water.stain)
	_mark_modified(g)
	return _ok({"mirrors": mirrors[1], "offsets": offsets[1], "keep_stain": keep[1], "stain": water.stain})

const FILL_PANELS = {"ground": "Ground_Color_Panel", "water": "Water_Color_Panel"}

func _cmd_fill_color(g, canvas, req):
	var which = _dget(req, "tool", "ground")
	if typeof(which) != TYPE_STRING or not FILL_PANELS.has(which):
		return _err("tool must be ground or water")
	var got_color = _hex_color(_dget(req, "color", null))
	if not got_color[0]:
		return _err(got_color[1])
	if not canvas.has_node(BRUSHES[which][1]):
		return _err("Wonderdraft changed: no %s brush" % which)
	var brush = canvas.get_node(BRUSHES[which][1])
	var missing = _missing(brush, ["fill"], ["opacity"])
	if missing == "" and which == "ground":
		missing = _missing(brush, [], ["is_painting_ground", "resampled_sprites"])
	if missing != "":
		return _err(missing)
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var before = _history_steps(canvas)
	var saved = {"opacity": _oget(brush, "opacity")}
	brush.set("opacity", 1.0)
	var cursor = _oget(canvas, "cursor") if _has_property(canvas, "cursor") else null
	var cursor_layer = null
	if which == "ground":
		saved["is_painting_ground"] = _oget(brush, "is_painting_ground")
		brush.set("is_painting_ground", true)
		if typeof(cursor) == TYPE_OBJECT and cursor != null and _has_property(cursor, "layer"):
			cursor_layer = [_oget(cursor, "layer")]
			cursor.set("layer", LAND_SPRITE_LAYERS)
	brush.fill(got_color[1])
	if which == "ground":
		# Its record keeps this dictionary; a later stroke must not add to it
		# (fill leaves it in place).
		brush.set("resampled_sprites", {})
	for key in saved.keys():
		brush.set(key, saved[key])
	if cursor_layer != null:
		cursor.set("layer", cursor_layer[0])
	_mark_modified(g)
	return _ok({"tool": which, "color": _color_text(got_color[1]), "recorded": _history_steps(canvas) != before})

const PRODUCT_NAME = "worldmap-mcp"
const PANEL_ID = "bridge"
const PANEL_TITLE = "Worldmap MCP"
const SETTINGS_FILE = "bridge_settings.cfg"
const KEEP_MIN = 5
const KEEP_MAX = 200
# A step that appears while a bridge command runs, or this long after one,
# counts as the assistant's (lasso and merge steps land a few frames later).
const AI_STEP_WINDOW_MS = 3000
const MAX_AI_STEPS = 64
# Commands that only look; everything else is an edit, refused while paused.
const LOOK_ONLY_CMDS = ["set_verbose", "status", "list_symbol_assets", "list_symbols", "capture", "view",
	"list_labels", "history", "list_paths", "list_path_styles", "input_status", "export_map",
	"list_styles", "list_territories", "get_overlays", "list_panels", "tool_options", "app_lists",
	"land_grid", "map_layers", "coast_polygons", "generate_names", "map_json", "export_uvtt", "layer_presets", "symbol_rules", "hex_crawl", "export_player_map", "palettes", "load_errors", "autoloads", "tree", "describe", "methods", "signals", "scripts"]

var _paused = false
var _keep_captures = 20
var _panel_tick = 0
var _last_request = {}
var _listen_port = -1
# Verbose log: each request's name, outcome and time (no content) to the
# bridge log, for bug reports. This session only; the panel's switch or the
# set_verbose command turns it on.
var _verbose = false
var _ai_until = 0
var _ai_tops = []
var _seen_top = null
# The loader (from _cartouche_init's info, else /root/Cartouche) and the
# panel's controls; null without a panel.
var _cartouche = null
var _panel = null
var _panel_state = null
var _panel_status = null
var _panel_history = null
var _panel_listen = null
var _panel_pause = null
var _panel_message = null
var _panel_keep = null
var _panel_keep_label = null
var _panel_verbose = null
var _panel_files = null
var _panel_update = null
var _panel_update_help = null
# The version the last request's sender gave; "" when it gave none, as 0.5.0
# and older do.
var _client_version = ""
const UPDATE_HELP_URL = "https://github.com/thekannen/worldmap-mcp#updating"

func _settings_path():
	return _state_directory() + "/" + SETTINGS_FILE

func _load_settings():
	var cfg = ConfigFile.new()
	if cfg.load(_settings_path()) != OK:
		return
	var keep = cfg.get_value("panel", "keep_captures", 20)
	if typeof(keep) == TYPE_INT or typeof(keep) == TYPE_REAL:
		_keep_captures = int(clamp(keep, KEEP_MIN, KEEP_MAX))

func _save_settings():
	var cfg = ConfigFile.new()
	cfg.load(_settings_path())
	cfg.set_value("panel", "keep_captures", _keep_captures)
	if cfg.save(_settings_path()) != OK:
		_log("could not save the panel settings")

func _settings_view():
	return {"paused": _paused, "keep_captures": _keep_captures, "verbose": _verbose}

# Whether a request edits (refused while paused). The lasso, symbol group and
# Owl have look-only actions too.
func _is_edit(cmd, req):
	if LOOK_ONLY_CMDS.has(cmd):
		return false
	var action = _dget(req, "action", "")
	if cmd == "lasso_land" and ["state", "done", "cancel"].has(action):
		return false
	if cmd == "symbol_group" and ["state", "done"].has(action):
		return false
	if cmd == "label_presets" and action == "list":
		return false
	if cmd == "undo_limit" and _dget(req, "limit", null) == null:
		return false
	if cmd == "call" or cmd == "ping":
		return cmd == "call"
	return true

# Called for every authenticated request, before it runs: the panel's status
# line, the assistant's-step window, and the pause. "" lets it run.
func _note_request(cmd, req):
	var edit = _is_edit(cmd, req)
	_last_request = {"cmd": cmd, "ms": OS.get_ticks_msec(), "edit": edit}
	_client_version = _dget(req, "client_version", "")
	if not edit:
		return ""
	if _paused:
		return "paused by the user: in Wonderdraft, the Worldmap MCP panel (Mods menu) has Pause AI edits on. Ask them to turn it off; looking (list_*, screenshot, export) still works"
	_ai_until = OS.get_ticks_msec() + AI_STEP_WINDOW_MS
	return ""

# Every frame: note undo steps that appear while the assistant is working.
func _track_ai_steps():
	if not has_node(CANVAS_PATH):
		return
	var history = _oget(get_node(CANVAS_PATH), "history")
	if typeof(history) != TYPE_OBJECT or history == null or not _has_property(history, "records"):
		return
	var top = _top_record(history)
	if typeof(top) == typeof(_seen_top) and top == _seen_top:
		return
	var working = OS.get_ticks_msec() < _ai_until or _input_queue.size() > 0 or _owl_pending or _merge_pending
	if working and top != null and not _ai_tops.has(top):
		_ai_tops.append(top)
		if _ai_tops.size() > MAX_AI_STEPS:
			_ai_tops.pop_front()
	_seen_top = top

# The loader, if Cartouche started us and offers panels.
func _find_cartouche():
	var loader = _cartouche
	if loader == null and has_node("/root/Cartouche"):
		loader = get_node("/root/Cartouche")
	if loader == null or typeof(loader) != TYPE_OBJECT or not loader.has_method("CreateModTool"):
		return null
	return loader

# Made once, from _ready (CreateModTool takes a running mod's node). Every
# control comes from Cartouche's helpers.
func _build_panel():
	var loader = _find_cartouche()
	if loader == null:
		_log("no Cartouche panel (no loader with CreateModTool); the bridge works without it")
		return
	var panel = loader.CreateModTool(self, PANEL_ID, PANEL_TITLE, null)
	if panel == null:
		_log("Cartouche refused the panel (see its loader.log); the bridge works without it")
		return
	_panel = panel
	_panel_state = panel.CreateLabel("Waiting for an assistant")
	_panel_status = panel.CreateNote("")
	_panel_history = panel.CreateNote("")
	_panel_listen = panel.CreateNote("")
	# Shown only while the AI app's side and this mod are different versions.
	_panel_update = panel.CreateNote("")
	_panel_update.visible = false
	_panel_update_help = panel.CreateButton("How to update", null)
	_panel_update_help.connect("pressed", self, "_on_update_help")
	_panel_update_help.visible = false
	panel.CreateSeparator()

	# AI edits: pause (this session only) and undo.
	_panel_pause = panel.CreateCheckButton("Pause AI edits (this session)", "pause", false)
	_panel_pause.pressed = _paused
	_panel_pause.connect("toggled", self, "_on_pause_toggled")
	var undo = panel.CreateButton("Undo the assistant's last step", null)
	undo.connect("pressed", self, "_on_undo_ai_step")
	_panel_message = panel.CreateNote("")
	_panel_message.visible = false
	panel.CreateSeparator()

	# Screenshots kept, from our settings file (the server reads it too).
	_panel_keep_label = panel.CreateLabel("")
	_panel_keep = panel.CreateSlider("keep_captures", _keep_captures, KEEP_MIN, KEEP_MAX, 1, false)
	_panel_keep.value = _keep_captures
	_panel_keep.connect("value_changed", self, "_on_keep_changed")
	_show_keep()

	# The log and the files.
	_panel_verbose = panel.CreateCheckButton("Verbose log (this session)", "verbose", false)
	_panel_verbose.pressed = _verbose
	_panel_verbose.connect("toggled", self, "_on_verbose_toggled")
	var open = panel.CreateButton("Open the captures folder", null)
	open.connect("pressed", self, "_on_open_captures")
	_panel_files = panel.CreateNote("")
	_panel_files.visible = false
	panel.CreateNote("These settings are yours: the assistant can read them, and can only switch the verbose log on for this session.")
	panel.CreateSeparator()

	# Facts and the notice.
	var sha = _own_sha256()
	panel.CreateNote("%s %s, dev probes %s, %s" % [PRODUCT_NAME, BRIDGE_VERSION,
		"on" if _dev_probes else "off", sha.substr(0, 8) if sha != "" else "no hash"])
	panel.CreateLabel("Made by thekannen")
	panel.CreateNote("Unofficial. Not made or endorsed by Megasploot or Tailwind Games.")
	_refresh_panel()

func _refresh_panel():
	if _panel == null or not _panel_state.is_visible_in_tree():
		return
	var state = "Waiting for an assistant"
	var detail = "No assistant has sent a command since Wonderdraft started."
	if not _last_request.empty():
		var seconds = (OS.get_ticks_msec() - int(_last_request["ms"])) / 1000
		state = "Assistant connected" if seconds < 300 else "Assistant idle"
		detail = "Last request %s ago: %s" % [_ago(seconds), _last_request["cmd"]]
	if _input_queue.size() > 0:
		state = "Assistant working"
	if _paused:
		state = "AI edits paused"
	_panel_state.text = state
	_panel_status.text = detail
	_panel_listen.text = ("Listening on %s:%d" % [HOST, _listen_port]) if _listen_port >= 0 else "Not listening: see the bridge log"
	_panel_history.text = _ai_history_text()
	var update = "" if _last_request.empty() else _version_note(_client_version)
	_panel_update.text = update
	_panel_update.visible = update != ""
	_panel_update_help.visible = update != ""
	# The switches show the real state, however it was set.
	if _panel_verbose.pressed != _verbose:
		_panel_verbose.set_block_signals(true)
		_panel_verbose.pressed = _verbose
		_panel_verbose.set_block_signals(false)
	if _panel_pause.pressed != _paused:
		_panel_pause.set_block_signals(true)
		_panel_pause.pressed = _paused
		_panel_pause.set_block_signals(false)

# [major, minor, patch], or null for anything else.
func _version_numbers(text):
	if typeof(text) != TYPE_STRING or text.length() > 32:
		return null
	var parts = text.split(".")
	if parts.size() != 3:
		return null
	var numbers = []
	for part in parts:
		if not part.is_valid_integer() or int(part) < 0:
			return null
		numbers.append(int(part))
	return numbers

# What the panel says when the AI app's side is another version than this mod,
# or "". A sender that gives no version is from before they were sent.
func _version_note(client):
	var older = "Your AI app uses an older Worldmap MCP%s than this mod (" + BRIDGE_VERSION + "). Update it there too, then restart the app."
	if typeof(client) == TYPE_STRING and client == "":
		return older % ""
	var theirs = _version_numbers(client)
	var ours = _version_numbers(BRIDGE_VERSION)
	if theirs == null or ours == null:
		return ""
	for i in range(3):
		if theirs[i] < ours[i]:
			return older % (" (" + client + ")")
		if theirs[i] > ours[i]:
			return "This mod (%s) is older than the Worldmap MCP your AI app uses (%s). Update the mod in Cartouche, then restart Wonderdraft." % [BRIDGE_VERSION, client]
	return ""

func _on_update_help():
	if OS.shell_open(UPDATE_HELP_URL) != OK:
		_panel_say("Couldn't open a browser. See " + UPDATE_HELP_URL)

func _ago(seconds):
	if seconds < 60:
		return "%d s" % seconds
	if seconds < 3600:
		return "%d min" % (seconds / 60)
	return "%d h" % (seconds / 3600)

func _panel_say(text):
	if _panel_message != null:
		_panel_message.text = text
		_panel_message.visible = true

func _on_pause_toggled(on):
	if on == _paused:
		return
	_paused = on
	_log("AI edits %s from the panel" % ("paused" if on else "resumed"))
	if on and _input_queue.size() > 0 and not _input_after.empty():
		_input_abort("paused by the user")
	_panel_say("AI edits paused." if on else "AI edits resumed.")
	_refresh_panel()

func _set_verbose(on, who):
	if on == _verbose:
		return
	_verbose = on
	_log("verbose log %s by %s" % ["on" if on else "off", who])
	_refresh_panel()

func _on_verbose_toggled(on):
	_set_verbose(on, "the user")

# How many of the undo steps Wonderdraft keeps are the assistant's.
func _ai_history_text():
	if not has_node(CANVAS_PATH):
		return ""
	var history = _oget(get_node(CANVAS_PATH), "history")
	if typeof(history) != TYPE_OBJECT or history == null or not _has_property(history, "records"):
		return ""
	var live = history.records.size() - int(_oget(history, "undone_count"))
	var mine = 0
	for i in range(max(live, 0)):
		if _ai_tops.has(history.records[i]):
			mine += 1
	var cap = _oget(history, "max_undos") if _has_property(history, "max_undos") else 20
	return "Assistant's undo steps: %d of %d" % [mine, int(cap)]

func _on_open_captures():
	var folder = _state_directory() + "/captures"
	var dir = Directory.new()
	if not dir.dir_exists(folder):
		dir.make_dir_recursive(folder)
	var err = OS.shell_open(folder)
	if _panel_files != null:
		_panel_files.text = ("Opened " + folder) if err == OK else ("Couldn't open a file manager. Captures are in: " + folder)
		_panel_files.visible = true

func _show_keep():
	if _panel_keep_label != null:
		_panel_keep_label.text = "Screenshots to keep: %d" % _keep_captures

func _on_keep_changed(value):
	var keep = int(clamp(value, KEEP_MIN, KEEP_MAX))
	if keep == _keep_captures:
		return
	_keep_captures = keep
	_save_settings()
	_show_keep()

func _on_undo_ai_step():
	if _input_queue.size() > 0 or _owl_pending or _merge_pending:
		_panel_say("The assistant is working; pause AI edits first.")
		return
	if not has_node(CANVAS_PATH):
		_panel_say("No map is open.")
		return
	var canvas = get_node(CANVAS_PATH)
	var history = _oget(canvas, "history")
	var top = _top_record(history) if typeof(history) == TYPE_OBJECT and history != null else null
	if top == null or not _ai_tops.has(top):
		_panel_say("The newest step isn't the assistant's (or there is nothing to undo); nothing undone.")
		return
	if not canvas.has_method("on_undo"):
		_panel_say("Wonderdraft changed: the canvas has no on_undo.")
		return
	canvas.on_undo()
	_panel_say("Undid the assistant's last step.")

const CARTOUCHE_ROOT = "/root/Cartouche"
const UVTT_MOD = "uvtt-export"
const LAYERS_MOD = "advanced-layers"
# Thin Rivers needs no calls: it lowers the river tool's smallest width, which
# carve_river and status read live. Listed so status shows whether it is on.
const SYMBOLS_MOD = "symbols"
const HEX_MOD = "hex-crawl"
const OTHER_MODS = ["uvtt-export", "advanced-layers", "thin-rivers", "symbols", "hex-crawl"]
# A path on symbol layer n (-5 to 5) draws at depth 500 + n, the depth
# Advanced Layers gives it: above lower layers' symbols, under its own and
# higher ones. 0 and 999 stay Wonderdraft's own "under" and "over symbols".
const PATH_LAYER_BASE = 500
const UVTT_PPI_MIN = 50
const UVTT_PPI_MAX = 400
const UVTT_CELL_MIN = 16
const UVTT_CELL_MAX = 512
const UVTT_GRID_TOOL = "Overlay_Tools/Grid_Tool"
const MAX_PRESET_NAME = 40

func _mod_node(id):
	var path = CARTOUCHE_ROOT + "/" + id
	if not has_node(path):
		return null
	return get_node(path)

func _mod_version(node):
	var info = _oget(node, "_info")
	if typeof(info) == TYPE_DICTIONARY and info.has("version"):
		return str(info["version"])
	# A mod that keeps no version: from the mod.json beside its script.
	var script = node.get_script()
	var path = str(script.resource_path) if script != null else ""
	if path == "":
		return null
	if not _manifest_versions.has(path):
		_manifest_versions[path] = null
		var file = File.new()
		if file.open(path.get_base_dir().plus_file("mod.json"), File.READ) == OK:
			var data = parse_json(file.get_as_text())
			file.close()
			if typeof(data) == TYPE_DICTIONARY and data.has("version"):
				_manifest_versions[path] = str(data["version"])
	return _manifest_versions[path]

# Script path -> version, read once (status is polled).
var _manifest_versions = {}

func _mods_view():
	var out = {}
	for id in OTHER_MODS:
		var node = _mod_node(id)
		out[id] = null if node == null else {"version": _mod_version(node)}
	return out

func _path_layer_param(req):
	if not req.has("layer") or _dget(req, "layer", null) == null:
		return [true, null]
	var raw = _dget(req, "layer", null)
	if (typeof(raw) != TYPE_INT and typeof(raw) != TYPE_REAL) or float(raw) != floor(float(raw)) or abs(float(raw)) > MAX_LAYER:
		return [false, "layer must be a whole number from -5 to 5"]
	return [true, int(raw)]

func _path_layer_z(layer):
	return PATH_LAYER_BASE + int(layer)

func _path_z_layer(z):
	if z >= PATH_LAYER_BASE - MAX_LAYER and z <= PATH_LAYER_BASE + MAX_LAYER:
		return z - PATH_LAYER_BASE
	return null

# After paths change layer: Advanced Layers shows or hides them by their
# layer's eye. "advanced-layers" when it did, "none" when the mod isn't on
# (the layer still sets the draw order).
func _layers_refresh():
	var mod = _mod_node(LAYERS_MOD)
	if mod == null or not mod.has_method("_apply_all"):
		return "none"
	mod._apply_all()
	return "advanced-layers"

func _uvtt_runner():
	var mod = _mod_node(UVTT_MOD)
	if mod == null:
		return null
	var runner = _oget(mod, "_runner")
	if typeof(runner) != TYPE_OBJECT or runner == null or not runner.has_method("run"):
		return null
	return runner

func _uvtt_busy():
	var runner = _uvtt_runner()
	return runner != null and _oget(runner, "busy") == true

func _cmd_export_uvtt(g, canvas, req, check_only = false, player = false):
	var mod = _mod_node(UVTT_MOD)
	if mod == null:
		return _err("the UVTT Export mod is not loaded: install it in Cartouche (Browse, UVTT Export), turn it on and restart Wonderdraft")
	var runner = _uvtt_runner()
	if runner == null:
		return _err("the UVTT Export mod is not ready yet (it waits for Wonderdraft's export window); try again in a few seconds")
	var busy = _busy(g)
	if busy != "" or _uvtt_busy():
		return _err("Wonderdraft is busy (%s); try again when it has finished" % (busy if busy != "" else "exporting"))
	var info = _oget(mod, "_info")
	var mod_dir = str(info["mod_dir"]) if typeof(info) == TYPE_DICTIONARY and info.has("mod_dir") else ""
	var core_path = mod_dir.plus_file("uvtt_core.gd")
	if mod_dir == "" or not File.new().file_exists(core_path):
		return _err("the UVTT Export mod changed: its planner (uvtt_core.gd) is not in its folder")
	# The mod's own planner (a Reference of static functions): the same size
	# limits and grid fit its Export window checks, without its warning popup.
	var script = load(core_path)
	var core = script.new() if script != null and script.can_instance() else null
	if core == null or not core.has_method("plan_export"):
		return _err("the UVTT Export mod changed: its planner has no plan_export")
	var path = str(_dget(req, "path", "")).replace("\\", "/")
	var bad = _local_path_error(path, [".dd2vtt"])
	if bad == "":
		bad = _own_folder_error(path)
	if bad != "":
		return _err(bad)
	var overwrite = _bool_param(req, "overwrite", false)
	if not overwrite[0]:
		return _err(overwrite[1])
	if File.new().file_exists(path) and not overwrite[1]:
		return _err("%s already exists; pass overwrite=true to replace it" % path)
	var ppi = _num_param(req, "ppi", 100)
	if not ppi[0]:
		return _err(ppi[1])
	if ppi[1] != floor(ppi[1]) or ppi[1] < UVTT_PPI_MIN or ppi[1] > UVTT_PPI_MAX:
		return _err("ppi must be a whole number from %d to %d" % [UVTT_PPI_MIN, UVTT_PPI_MAX])
	var cell = _num_param(req, "cell", 100)
	if not cell[0]:
		return _err(cell[1])
	if cell[1] != floor(cell[1]) or cell[1] < UVTT_CELL_MIN or cell[1] > UVTT_CELL_MAX:
		return _err("cell must be a whole number from %d to %d" % [UVTT_CELL_MIN, UVTT_CELL_MAX])
	var grid_lines = _bool_param(req, "grid_lines", false)
	if not grid_lines[0]:
		return _err(grid_lines[1])
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var grid = null
	if canvas.has_node(UVTT_GRID_TOOL) and canvas.get_node(UVTT_GRID_TOOL).has_method("save"):
		grid = canvas.get_node(UVTT_GRID_TOOL).save()
	var plan = core.plan_export(_oget(g, "map_width"), _oget(g, "map_height"), grid, int(ppi[1]), int(cell[1]))
	if typeof(plan) != TYPE_DICTIONARY or not plan.has("ok"):
		return _err("the UVTT Export mod changed: its planner returned no plan")
	if not plan["ok"]:
		return _err(str(plan["error"]))
	if check_only:
		return _ok({"size": [plan["out_w"], plan["out_h"]]})
	if not player:
		var held = _hold_player_pending()
		if held != "":
			return _err(held)
	runner.run({"grid": grid_lines[1], "ppi": int(ppi[1]), "cell": int(cell[1]), "trace": false,
		"open_folder": false, "grid_settings": grid, "path": path})
	var squares = typeof(grid) == TYPE_DICTIONARY and grid.has("pattern") and int(grid["pattern"]) != 0
	return _ok({"path": path, "ppi": int(ppi[1]), "grid_lines": grid_lines[1],
		"cell": plan["cell"], "cell_from": "the map's grid" if squares else "cell",
		"size": [plan["out_w"], plan["out_h"]],
		"grid_cells": [stepify(plan["map_size"].x, 0.01), stepify(plan["map_size"].y, 0.01)],
		"exporting": _uvtt_busy(), "mod_version": _mod_version(mod)})

# [mod, ""] or [null, why].
func _layers_mod():
	var mod = _mod_node(LAYERS_MOD)
	if mod == null:
		return [null, "the Advanced Layers mod is not loaded: install it in Cartouche, turn it on and restart Wonderdraft"]
	for method in ["is_attached", "apply_preset", "save_current_as_preset", "rename_preset", "delete_preset"]:
		if not mod.has_method(method):
			return [null, "the Advanced Layers mod changed: it has no %s" % method]
	if not mod.is_attached():
		return [null, "Advanced Layers has not caught up with this map yet; try again in a moment"]
	return [mod, ""]

# Each preset: its name and the symbol layers it shows (5 down to -5).
func _presets_view(mod):
	var presets = _oget(mod, "presets")
	var out = []
	if typeof(presets) != TYPE_OBJECT or presets == null or not presets.has_method("names") or not presets.has_method("find"):
		return out
	for name in presets.names():
		var flags = _preset_flags(presets.find(name))
		var shown = []
		if typeof(flags) == TYPE_ARRAY:
			for i in range(flags.size()):
				if flags[i] == true:
					shown.append(MAX_LAYER - i)
		out.append({"name": str(name), "visible_layers": shown})
	return out

# A preset's 11 visibility flags (index 0 is layer 5), or null. The mod keeps
# each preset as {name, visibility}.
func _preset_flags(preset):
	var flags = null
	if typeof(preset) == TYPE_DICTIONARY and preset.has("visibility"):
		flags = preset["visibility"]
	elif typeof(preset) == TYPE_OBJECT and preset != null:
		flags = _oget(preset, "visibility")
	if typeof(flags) != TYPE_ARRAY or flags.size() != MAX_LAYER * 2 + 1:
		return null
	return flags

func _cmd_layer_presets():
	var got = _layers_mod()
	if got[0] == null:
		return _err(got[1])
	var warning = _oget(got[0], "sidecar_warning")
	return _ok({"presets": _presets_view(got[0]), "mod_version": _mod_version(got[0]),
		"warning": warning if typeof(warning) == TYPE_STRING and warning != "" else null})

func _cmd_edit_layer_presets(g, req):
	var got = _layers_mod()
	if got[0] == null:
		return _err(got[1])
	var mod = got[0]
	var action = _dget(req, "action", "")
	if typeof(action) != TYPE_STRING or not ["apply", "save", "rename", "delete"].has(action):
		return _err("action must be apply, save, rename or delete")
	var name = _dget(req, "name", "")
	if typeof(name) != TYPE_STRING or name.strip_edges() == "" or name.length() > MAX_PRESET_NAME:
		return _err("name must be text, 1 to %d characters" % MAX_PRESET_NAME)
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var names = []
	for item in _presets_view(mod):
		names.append(item["name"])
	var ok = false
	if action == "apply":
		if not names.has(name):
			return _err("there is no preset named %s; see layer_presets" % name)

		var flags = _preset_flags(_oget(mod, "presets").find(name))
		var rows = _symbol_layer_rows()
		if flags == null or rows.empty():
			return _err("Wonderdraft changed: no symbol layer rows in the Symbol Layers panel to apply the preset with")
		for i in range(flags.size()):
			var number = MAX_LAYER - i
			if rows.has(number):
				_set_toggle(rows[number][0], flags[i] == true)
		_layers_refresh()
		ok = true
		if ok:
			# Through the Layers panel's own eyes, which Wonderdraft doesn't
			# record either; the visibility is saved with the map.
			_unrecorded_changes = true
			_mark_modified(g)
	elif action == "save":
		var overwrite = _bool_param(req, "overwrite", false)
		if not overwrite[0]:
			return _err(overwrite[1])
		if names.has(name) and not overwrite[1]:
			return _err("a preset named %s exists; pass overwrite=true to replace it" % name)
		ok = mod.save_current_as_preset(name, overwrite[1])
	elif action == "rename":
		var new_name = _dget(req, "new_name", "")
		if typeof(new_name) != TYPE_STRING or new_name.strip_edges() == "" or new_name.length() > MAX_PRESET_NAME:
			return _err("new_name must be text, 1 to %d characters" % MAX_PRESET_NAME)
		if not names.has(name):
			return _err("there is no preset named %s; see layer_presets" % name)
		if names.has(new_name):
			return _err("a preset named %s exists already" % new_name)
		ok = mod.rename_preset(name, new_name)
	else:
		if not names.has(name):
			return _err("there is no preset named %s; see layer_presets" % name)
		ok = mod.delete_preset(name)
	if not ok:
		return _err("Advanced Layers refused to %s the preset %s" % [action, name])
	return _ok({"action": action, "presets": _presets_view(mod)})

const SYMBOL_SWITCHES = {"land_trees": "_trees", "land_symbols": "_symbols", "land_inland": "_inland",
	"path_trees": "_path_trees", "path_symbols": "_path_symbols", "grid_snap": "_snap",
	"grid_preview": "_preview", "sea_color": "_sea", "invert_list": "_invert"}
const PATH_MARGIN_MAX = 200

# The mod's picture of the water when we asked for a new one.
var _sea_before = null

# [mod, ""], [null, ""] when it is off, or [null, why] when it changed.
func _symbols_mod():
	var mod = _mod_node(SYMBOLS_MOD)
	if mod == null:
		return [null, ""]
	var bad = "the Symbols mod changed: it has no %s; update Worldmap MCP"
	if not mod.has_method("_check"):
		return [null, bad % "_check"]
	var lock = _oget(mod, "_lock")
	if typeof(lock) != TYPE_OBJECT or lock == null or not lock.has_method("_filter"):
		return [null, bad % "check of new symbols"]
	for name in ["types", "path_types", "snap", "sea_color", "_next_id", "_cells", "_off_paths"]:
		if not _has_property(lock, name):
			return [null, bad % name]
	for name in SYMBOL_SWITCHES.values() + ["_margin"]:
		if typeof(_oget(mod, name)) != TYPE_OBJECT or _oget(mod, name) == null:
			return [null, bad % ("setting " + name)]
	return [mod, ""]

func _symbol_rules_view(mod):
	var out = {}
	for key in SYMBOL_SWITCHES.keys():
		out[key] = _oget(mod, SYMBOL_SWITCHES[key]).pressed
	out["path_margin"] = int(_oget(mod, "_margin").value)
	return out

func _cmd_symbol_rules():
	var got = _symbols_mod()
	if got[0] == null:
		return _err(got[1] if got[1] != "" else "the Symbols mod is not loaded: install it in Cartouche (Browse, Symbols), turn it on and restart Wonderdraft")
	return _ok({"rules": _symbol_rules_view(got[0]), "mod_version": _mod_version(got[0])})

# Through the panel's own controls, as clicks: Cartouche remembers them.
func _cmd_set_symbol_rules(req):
	var got = _symbols_mod()
	if got[0] == null:
		return _cmd_symbol_rules()
	var mod = got[0]
	var wanted = {}
	for key in SYMBOL_SWITCHES.keys():
		if _dget(req, key, null) != null:
			var value = _bool_param(req, key, false)
			if not value[0]:
				return _err(value[1])
			wanted[key] = value[1]
	var margin = null
	if _dget(req, "path_margin", null) != null:
		var number = _num_param(req, "path_margin", 0)
		if not number[0]:
			return _err(number[1])
		margin = number[1]
		if margin < 0 or margin > PATH_MARGIN_MAX or margin != floor(margin) or int(margin) % 5 != 0:
			return _err("path_margin must be from 0 to %d, in steps of 5" % PATH_MARGIN_MAX)
	var previous = _symbol_rules_view(mod)
	for key in wanted.keys():
		_set_toggle(_oget(mod, SYMBOL_SWITCHES[key]), wanted[key])
	if margin != null:
		_oget(mod, "_margin").value = margin
	mod._check()
	return _ok({"rules": _symbol_rules_view(mod), "previous": previous})

# Before symbols are placed: {error, wait, lock, mod, water}. `lock` is null
# when the mod is off, not asked for, or has nothing to do.
func _symbols_ready(canvas, brush, records, req):
	var out = {"error": "", "wait": false, "lock": null, "mod": null, "sea_tint": null}
	if _dget(req, "mod_rules", false) != true:
		return out
	var got = _symbols_mod()
	if got[0] == null:
		if got[1] != "":
			out["error"] = got[1] + ", or pass mod_rules=false"
		return out
	# Reads the switches, and judges what the user has just painted: that
	# must not be mistaken for ours.
	got[0]._check()
	var lock = _oget(got[0], "_lock")
	if lock.types + lock.path_types == 0 and not lock.snap and lock.sea_color == null:
		return out
	if lock.sea_color != null:
		var tinted = false
		for built in records:
			if built[3] == "sample_color":
				tinted = true
		var water = lock.sea_color
		if tinted and _oget(canvas, "current_tool") != brush:
			# The mod draws its picture of the water only while a symbol
			# brush is in use. Ask for one; it is there a few frames later.
			if _dget(req, "water_ready", false) != true:
				_sea_before = _oget(water, "_image")
				water.look(canvas)
				out["wait"] = true
				return out
			water.look(canvas)
			var image = _oget(water, "_image")
			out["sea_tint"] = image != null and image != _sea_before
			_sea_before = null
			if not out["sea_tint"]:
				lock.sea_color = null
	out["lock"] = lock
	out["mod"] = got[0]
	return out

# The mod's check of new symbols, on the ones just loaded: it moves them, tints
# them and takes them back in the editor, and here each entry is a stand-in for
# the snapshot its own brush keeps. {kept: [nodes], taken_back, moved, rules}.
func _judge_symbols(canvas, brush, nodes, ready):
	var lock = ready["lock"]
	var entries = []
	var by_id = {}
	var from = {}
	for node in nodes:
		entries.append({"id": node.id, "position": node.position, "sample": node.sample, "grid_buckets": null})
		by_id[node.id] = node
		from[node.id] = node.position
	var cells = lock._cells
	lock._cells = {}
	lock._next_id = nodes[0].id
	if lock.path_types != 0:
		lock._off_paths.refresh(_oget(canvas, "paths"))
	lock._filter(entries, brush, _oget(canvas, "landmass"), _oget(canvas, "grid_tool"))
	lock._next_id = brush.sprite_id
	lock._cells = cells
	# Those taken back are freed already: only the ids left are looked at.
	var kept = []
	var moved = 0
	for entry in entries:
		var node = by_id[entry["id"]]
		kept.append(node)
		if node.position.distance_to(from[entry["id"]]) > 0.01:
			moved += 1
	return {"kept": kept, "taken_back": nodes.size() - kept.size(), "moved": moved,
		"rules": _symbol_rules_view(ready["mod"]), "sea_tint": ready["sea_tint"]}

const HEX_CHOICES = {"style": ["0101", "01.01", "A1", "1, 2, 3"],
	"corner": ["top left", "top right", "bottom left", "bottom right"],
	"place": ["top", "middle", "bottom"]}
const HEX_NUMBERS = {"first_column": [0, 9999], "first_row": [0, 9999], "size": [10, 40]}
const HEX_SHAPES = {1: "square", 2: "flat hex", 3: "pointed hex"}
const MAX_MARKS = 2000
const MAX_CELLS_LISTED = 1000
# The mod's stages of a player export.
const PLAYER_IDLE = 0
const PLAYER_PENDING = 1
const PLAYER_COVERING = 2
const PLAYER_CHOOSING = 3
const PLAYER_EXPORTING = 4
const PLAYER_COVER_MS = 20000

# [mod, player, ""] or [null, null, why]. Caught up with this map and its grid.
func _hex_mod(g, canvas):
	var mod = _mod_node(HEX_MOD)
	if mod == null:
		return [null, null, "the Hex Crawl mod is not loaded: install it in Cartouche (Browse, Hex Crawl), turn it on and restart Wonderdraft"]
	var player = _oget(mod, "_player")
	var bad = "the Hex Crawl mod changed: it has no %s; update Worldmap MCP"
	for method in ["_look", "_fill", "_on_changed"]:
		if not mod.has_method(method):
			return [null, null, bad % method]
	if typeof(player) != TYPE_OBJECT or player == null:
		return [null, null, bad % "player map"]
	for method in ["_on_switch", "_on_color", "_on_all", "_mark", "_on_export", "_enter", "_need_lines", "_count", "_usable", "_fits", "_state", "_show_state"]:
		if not player.has_method(method):
			return [null, null, bad % method]
	for name in ["_stage", "_hand", "_lines", "_cells", "_sig", "_shade", "_unseen", "_dialog"]:
		if not _has_property(player, name):
			return [null, null, bad % name]
	if typeof(_oget(mod, "_controls")) != TYPE_DICTIONARY or _oget(mod, "_controls").empty():
		return [null, null, "Hex Crawl has no panel in this Cartouche; update Cartouche"]
	# What it does every frame: a map opened or a grid set since then counts.
	mod._look(g)
	if _oget(mod, "_canvas_id") != canvas.get_instance_id():
		return [null, null, "Hex Crawl has not caught up with this map yet; try again in a moment"]
	return [mod, player, ""]

# Every numbered cell: {number: [cell, middle]}, numbered as the map is.
func _hex_labels(mod, player):
	var out = {}
	var set = mod.settings
	var found = mod.Cells.find(player._sig)
	for item in mod.Numbering.texts(found, set.style, set.corner, set.first_column, set.first_row):
		out[item[1]] = [mod.Cells.cell_at(player._sig, item[0]), item[0]]
	return out

func _hex_view(mod, player):
	var set = mod.settings
	var numbers = {"show": set.show, "outline": set.outline, "size": set.size,
		"first_column": set.first_column, "first_row": set.first_row,
		"color": "#" + str(set.color).substr(2, 6)}
	for key in HEX_CHOICES.keys():
		numbers[key] = HEX_CHOICES[key][set[key]]
	var sig = player._sig
	var usable = player._usable()
	var explored = null
	var total = null
	if usable:
		player._need_lines()
		player._count()
		explored = player._known
		total = player._all
	return {"numbers": numbers, "note": str(_oget(mod, "_told")),
		"grid": null if sig == null else {"shape": HEX_SHAPES[int(sig[0])], "size": sig[1]},
		"player_map": {"tracking": player._on, "fog_color": "#" + player._color.to_html(false),
			"explored": explored, "cells": total, "usable": usable, "note": player._state()},
		"mod_version": _mod_version(mod)}

func _cmd_hex_crawl(g, canvas, req):
	var got = _hex_mod(g, canvas)
	if got[0] == null:
		return _err(got[2])
	var out = _hex_view(got[0], got[1])
	var listed = _dget(req, "list", null)
	if listed != null:
		if typeof(listed) != TYPE_STRING or not ["explored", "hidden"].has(listed):
			return _err("list must be explored or hidden")
		if not got[1]._usable():
			return _err(_hex_unusable(got[1]))
		var fits = got[1]._fits()
		var labels = _hex_labels(got[0], got[1])
		var found = []
		for number in labels.keys():
			if (fits and got[1]._cells.has(labels[number][0])) == (listed == "explored"):
				found.append(number)
		found.sort()
		out["listed"] = found.size()
		if found.size() > MAX_CELLS_LISTED:
			found.resize(MAX_CELLS_LISTED)
		out["list"] = found
	return _ok(out)

func _hex_unusable(player):
	if not player._on:
		return "explored cells aren't tracked on this map: turn it on with hex_crawl(track=true)"
	return str(player._state())

func _cmd_set_hex_crawl(g, canvas, req):
	var got = _hex_mod(g, canvas)
	if got[0] == null:
		return _err(got[2])
	var mod = got[0]
	var player = got[1]
	if player._stage >= PLAYER_COVERING:
		return _err("Hex Crawl is exporting a player map; finish or cancel it in Wonderdraft first")
	var wanted = {}
	for key in ["show", "outline", "track"]:
		if _dget(req, key, null) != null:
			var value = _bool_param(req, key, false)
			if not value[0]:
				return _err(value[1])
			wanted[key] = value[1]
	for key in HEX_CHOICES.keys():
		var choice = _dget(req, key, null)
		if choice != null:
			var index = HEX_CHOICES[key].find(choice.to_lower() if key != "style" else choice) if typeof(choice) == TYPE_STRING else -1
			if index < 0:
				return _err("%s must be one of: %s" % [key, PoolStringArray(HEX_CHOICES[key]).join(" | ")])
			wanted[key] = index
	for key in HEX_NUMBERS.keys():
		if _dget(req, key, null) != null:
			var number = _num_param(req, key, 0)
			var span = HEX_NUMBERS[key]
			if not number[0]:
				return _err(number[1])
			if number[1] != floor(number[1]) or number[1] < span[0] or number[1] > span[1]:
				return _err("%s must be a whole number from %d to %d" % [key, span[0], span[1]])
			wanted[key] = int(number[1])
	for key in ["color", "fog_color"]:
		if _dget(req, key, null) != null:
			var color = _hex_color(_dget(req, key, null))
			if not color[0]:
				return _err("%s: %s" % [key, color[1]])
			wanted[key] = color[1]
	var numbers = false
	for key in wanted.keys():
		if key == "track" or key == "fog_color":
			continue
		mod.settings[key] = wanted[key].to_html() if key == "color" else wanted[key]
		numbers = true
	if numbers:
		# The panel shows them, then takes them over as after a click.
		mod._fill()
		mod._on_changed(null)
	if wanted.has("track") and wanted["track"] != player._on:
		player._on_switch(wanted["track"])
	if wanted.has("fog_color"):
		player._on_color(wanted["fog_color"])
	if not wanted.empty():
		_unrecorded_changes = true
		mod._look(g)
	return _ok(_hex_view(mod, player))

# Reveal or hide cells, as a drag with the panel's Reveal and Hide does: by
# number, by a point in them, by an area (cells whose middle is in it) or all.
func _cmd_mark_cells(g, canvas, req):
	var got = _hex_mod(g, canvas)
	if got[0] == null:
		return _err(got[2])
	var mod = got[0]
	var player = got[1]
	if player._stage >= PLAYER_COVERING:
		return _err("Hex Crawl is exporting a player map; finish or cancel it in Wonderdraft first")
	if not player._usable():
		return _err(_hex_unusable(player))
	var reveal = _bool_param(req, "reveal", true)
	if not reveal[0]:
		return _err(reveal[1])
	var every = _bool_param(req, "all", false)
	if not every[0]:
		return _err(every[1])
	var ways = 1 if every[1] else 0
	for key in ["numbers", "points", "rect", "polygon"]:
		if _dget(req, key, null) != null:
			ways += 1
	if ways != 1:
		return _err("say which cells in one way: numbers, points, rect, polygon or all")
	player._need_lines()
	player._count()
	var before = player._known
	var at = []
	if every[1]:
		player._on_all(reveal[1])
	else:
		var spots = _hex_spots(g, mod, player, req)
		if not spots[0]:
			return _err(spots[1])
		at = spots[1]
		var hand = player._hand
		player._hand = player.REVEAL if reveal[1] else player.HIDE
		for point in at:
			player._mark(point, point)
		player._hand = hand
		if hand == player.NOTHING:
			player._shade.clear()
		player._show_state()
	_unrecorded_changes = true
	player._count()
	return _ok({"explored": player._known, "cells": player._all, "changed": int(abs(player._known - before)),
		"matched": player._all if every[1] else at.size()})

# [true, [a point in each cell]] or [false, why].
func _hex_spots(g, mod, player, req):
	var out = []
	var size = Vector2(float(_oget(g, "map_width")), float(_oget(g, "map_height")))
	var numbers = _dget(req, "numbers", null)
	var points = _dget(req, "points", null)
	if numbers != null:
		if typeof(numbers) != TYPE_ARRAY or numbers.empty() or numbers.size() > MAX_MARKS:
			return [false, "numbers must be a list of 1 to %d cell numbers" % MAX_MARKS]
		var labels = _hex_labels(mod, player)
		var unknown = []
		for number in numbers:
			if typeof(number) == TYPE_STRING and labels.has(number):
				var at = labels[number][1]
				out.append(Vector2(clamp(at.x, 0, size.x), clamp(at.y, 0, size.y)))
			elif unknown.size() < 10:
				unknown.append(str(number))
		if not unknown.empty():
			return [false, "no cell is numbered %s; numbers are written as on the map, such as %s" % [PoolStringArray(unknown).join(", "), str(labels.keys()[0]) if not labels.empty() else "none"]]
		return [true, out]
	if points != null:
		if typeof(points) != TYPE_ARRAY or points.empty() or points.size() > MAX_MARKS:
			return [false, "points must be a list of 1 to %d [x, y]" % MAX_MARKS]
		for point in points:
			if typeof(point) != TYPE_ARRAY or point.size() != 2 or typeof(point[0]) != TYPE_REAL or typeof(point[1]) != TYPE_REAL:
				return [false, "points must be [x, y] pairs in map pixels"]
			if point[0] < 0 or point[1] < 0 or point[0] > size.x or point[1] > size.y:
				return [false, "(%s, %s) is outside the map" % [point[0], point[1]]]
			out.append(Vector2(point[0], point[1]))
		return [true, out]
	var area = _area_param(g, req)
	if not area[0]:
		return area
	for line in player._lines.keys():
		for along in player._lines[line]:
			var middle = mod.Cells.middle(player._sig, line, along)
			# A cell cut off by the edge may have its middle off the map: the
			# nearest point on the map stands for it, if that is in the cell.
			# Just inside: a rect's far edges don't count as in it.
			var spot = Vector2(clamp(middle.x, 0, size.x - 0.1), clamp(middle.y, 0, size.y - 0.1))
			if mod.Cells.cell_at(player._sig, spot) == Vector2(line, along) and _area_has(area[1], spot):
				out.append(spot)
	if out.empty():
		return [false, "no cell has its middle in that area"]
	if out.size() > MAX_MARKS:
		return [false, "that area holds %d cells, more than %d in one call; use smaller areas, or all" % [out.size(), MAX_MARKS]]
	return [true, out]

# A player map: the mod covers what isn't explored, waits until that is on the
# screen and opens Wonderdraft's export window. We close that window and start
# the export ourselves, with the path given; the cover stays until it is over.
var _player_export = {}
var _player_result = null

func _cmd_export_player_map(g, canvas, req):
	var got = _hex_mod(g, canvas)
	if got[0] == null:
		return _err(got[2])
	var player = got[1]
	if not player._usable():
		return _err(_hex_unusable(player))
	if player._stage >= PLAYER_COVERING:
		return _err("Hex Crawl is exporting a player map already; finish or cancel it in Wonderdraft first")
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	var kind = _dget(req, "kind", "normal")
	if typeof(kind) != TYPE_STRING or not ["normal", "upscale", "uvtt"].has(kind):
		return _err("kind must be normal, upscale or uvtt (a heightmap can't be covered)")
	var checked = _run_player_export(g, canvas, req, kind, true)
	if not checked["ok"]:
		return checked
	player._count()
	player._on_export()
	if player._stage != PLAYER_COVERING:
		return _err("Hex Crawl did not start a player map; try again in a moment")
	_player_result = {"state": "running"}
	_player_export = {"player": player.get_instance_id(), "canvas": canvas.get_instance_id(), "req": req, "kind": kind,
		"step": "cover", "until": OS.get_ticks_msec() + PLAYER_COVER_MS}
	return _ok({"path": str(_dget(req, "path", "")).replace("\\", "/"), "kind": kind, "exporting": true,
		"explored": player._known, "cells": player._all})

func _run_player_export(g, canvas, req, kind, check_only):
	if kind == "uvtt":
		return _cmd_export_uvtt(g, canvas, req, check_only, true)
	return _cmd_export_map(g, req, check_only, true)

func _end_player_export(player, error):
	if player != null and player._stage >= PLAYER_COVERING:
		if player._dialog != null and player._dialog.visible:
			player._dialog.hide()
		player._enter(PLAYER_IDLE)
		player._show_state()
	_player_export = {}
	_player_result = {"state": "done" if error == "" else "failed", "error": error if error != "" else null,
		"window_hidden": player != null and player._unseen == true}

# Once a frame, one step at a time.
func _step_player_export():
	if _player_export.empty():
		return
	var job = _player_export
	var player = instance_from_id(job["player"])
	var g = get_node(GLOBAL_PATH) if has_node(GLOBAL_PATH) else null
	var canvas = get_node(CANVAS_PATH) if has_node(CANVAS_PATH) else null
	if player == null or g == null or canvas == null or canvas.get_instance_id() != job["canvas"]:
		# Not the mod's player either: its cover and window went with the map,
		# and it starts afresh with the next one.
		_end_player_export(null, "the map was closed during the export")
		return
	if job["step"] == "cover":
		if player._stage == PLAYER_CHOOSING:
			player._dialog.hide()
			job["step"] = "export"
		elif player._stage < PLAYER_COVERING or OS.get_ticks_msec() > job["until"]:
			_end_player_export(player, "the cover never came on the screen; keep Wonderdraft's window in view and try again")
		return
	if job["step"] == "export":
		# A frame after the window closed. No full map if the cover is gone.
		if player._stage != PLAYER_CHOOSING or not player._fog.visible:
			_end_player_export(player, "the cover was taken away before the export began; try again")
			return
		_player_export = {}
		var started = _run_player_export(g, canvas, job["req"], job["kind"], false)
		_player_export = job
		if not started["ok"]:
			_end_player_export(player, str(started["error"]))
			return
		job["step"] = "wait"
		return
	if not _export_restore.empty() or _uvtt_busy() or _oget(g, "is_exporting") == true:
		job["quiet"] = 0
		return
	# A few frames, so the mod has seen the end too and lifted the cover itself.
	job["quiet"] = _dget(job, "quiet", 0) + 1
	if job["quiet"] > 5:
		_end_player_export(player, "")

var _pending_player = null

func _hold_player_pending():
	var mod = _mod_node(HEX_MOD)
	var player = _oget(mod, "_player") if mod != null else null
	if typeof(player) != TYPE_OBJECT or player == null or typeof(_oget(player, "_stage")) != TYPE_INT:
		return ""
	if player._stage >= PLAYER_COVERING:
		return "Hex Crawl is exporting a player map, so this would come out covered; finish or cancel it in Wonderdraft first"
	if player._stage == PLAYER_PENDING:
		player._stage = PLAYER_IDLE
		_pending_player = [player.get_instance_id(), get_node(CANVAS_PATH).get_instance_id()]
	return ""

func _restore_player_pending():
	if _pending_player == null or not _export_restore.empty() or _uvtt_busy():
		return
	if has_node(GLOBAL_PATH) and _oget(get_node(GLOBAL_PATH), "is_exporting") == true:
		return
	var player = instance_from_id(_pending_player[0])
	var map = _pending_player[1]
	_pending_player = null
	# On another map, what the mod points at is gone.
	if not has_node(CANVAS_PATH) or get_node(CANVAS_PATH).get_instance_id() != map:
		return
	# Not when the export window was opened meanwhile: that begins afresh.
	if player != null and player._stage == PLAYER_IDLE and (player._dialog == null or not player._dialog.visible):
		player._stage = PLAYER_PENDING

const PALETTE_PANELS = {"ground": ["Ground_Color_Panel", "set_ground_colors"], "water": ["Water_Color_Panel", "set_colors"]}
const MAX_PALETTE = 40
const MAX_SWATCH_NAME = 40

func _palette_panel(which):
	var path = PANELS_PATH + "/" + PALETTE_PANELS[which][0]
	if not has_node(path):
		return null
	var panel = get_node(path)
	for method in ["get_colors", "get_color_names", PALETTE_PANELS[which][1]]:
		if not panel.has_method(method):
			return null
	return panel

func _palette_view(panel):
	var colors = panel.get_colors()
	var names = panel.get_color_names()
	var out = []
	if typeof(colors) != TYPE_ARRAY:
		return out
	for i in range(colors.size()):
		if typeof(colors[i]) != TYPE_COLOR:
			continue
		var name = names[i] if typeof(names) == TYPE_ARRAY and i < names.size() else null
		out.append({"color": "#" + colors[i].to_html(false), "name": str(name) if typeof(name) == TYPE_STRING and name != "" else null})
	return out

func _palettes_view():
	var out = {}
	for which in PALETTE_PANELS.keys():
		var panel = _palette_panel(which)
		out[which] = _palette_view(panel) if panel != null else null
	return out

func _cmd_palettes():
	for which in PALETTE_PANELS.keys():
		if _palette_panel(which) == null:
			return _err("Wonderdraft changed: no %s colour swatches in its panel" % which)
	return _ok(_palettes_view())

# [true, [colors, names]] or [false, why]: swatches as "#rrggbb" or
# {"color": "#rrggbb", "name": text}.
func _swatches_param(which, raw):
	var usage = "%s must be 1 to %d swatches, each \"#rrggbb\" or {\"color\": \"#rrggbb\", \"name\": text}" % [which, MAX_PALETTE]
	if typeof(raw) != TYPE_ARRAY or raw.size() < 1 or raw.size() > MAX_PALETTE:
		return [false, usage]
	var colors = []
	var names = []
	for item in raw:
		var color = item
		var name = ""
		if typeof(item) == TYPE_DICTIONARY:
			color = _dget(item, "color", null)
			name = _dget(item, "name", "")
			if name == null:
				name = ""
			if typeof(name) != TYPE_STRING or name.length() > MAX_SWATCH_NAME:
				return [false, "a swatch's name must be text up to %d characters" % MAX_SWATCH_NAME]
		var got = _hex_color(color)
		if not got[0]:
			return [false, usage]
		colors.append(got[1])
		names.append(name)
	return [true, [colors, names]]

func _cmd_set_palettes(g, req):
	var plan = []
	for which in PALETTE_PANELS.keys():
		if not req.has(which) or _dget(req, which, null) == null:
			continue
		var panel = _palette_panel(which)
		if panel == null:
			return _err("Wonderdraft changed: no %s colour swatches in its panel" % which)
		var got = _swatches_param(which, _dget(req, which, null))
		if not got[0]:
			return _err(got[1])
		plan.append([panel, PALETTE_PANELS[which][1], got[1]])
	if plan.empty():
		return _err("pass ground, water or both")
	if get_viewport().gui_has_modal_stack() or _dialog_open():
		return _err("a dialog or menu is open in Wonderdraft; close it first")
	for step in plan:
		step[0].call(step[1], step[2][0], step[2][1])
	_unrecorded_changes = true
	_mark_modified(g)
	return _ok(_palettes_view())
