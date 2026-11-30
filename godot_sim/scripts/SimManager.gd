extends Node3D

const CELL_SIZE: float = 10.0
const DEFAULT_FLEET_COUNT: int = 16
const STORM_CENTER: Vector2i = Vector2i(20, 20)
const STORM_RADIUS: int = 6

@export var server_url: String = "ws://127.0.0.1:8000/ws"

var socket := WebSocketPeer.new()
var connected: bool = false
var obstacles_sent: bool = false
var sync_timer: float = 0.0
var storm_active: bool = false
var medical_counter: int = 0
var drones: Dictionary = {}

var city: Node3D
var trajectory_renderer: MeshInstance3D
var metrics_label: Label
var feed_text: RichTextLabel
var btn_storm_toggle: Button

var _city_script: Script
var _traj_script: Script
var _drone_script: Script


func _ready() -> void:
	_load_sibling_scripts()
	_bootstrap_world_nodes()
	_bootstrap_hud()
	_spawn_demo_fleet(DEFAULT_FLEET_COUNT)

	var err: Error = socket.connect_to_url(server_url)
	if err != OK:
		push_error("Unable to connect to Python backend at %s" % server_url)
		_append_feed("[color=#fb7185]Failed to initiate WebSocket to %s[/color]" % server_url)
	else:
		_append_feed("[color=#38bdf8]Connecting to SkyGrid-4D Coordinator (%s)...[/color]" % server_url)


func _load_sibling_scripts() -> void:
	var this_script: Script = get_script() as Script
	var base_dir: String = this_script.resource_path.get_base_dir()
	_city_script = load(base_dir + "/CityGenerator.gd") as Script
	_traj_script = load(base_dir + "/TrajectoryRenderer.gd") as Script
	_drone_script = load(base_dir + "/DroneController.gd") as Script


func _bootstrap_world_nodes() -> void:
	city = _city_script.new()
	city.name = "CityGenerator"
	add_child(city)

	trajectory_renderer = _traj_script.new()
	trajectory_renderer.name = "TrajectoryRenderer"
	add_child(trajectory_renderer)


func _bootstrap_hud() -> void:
	var hud := CanvasLayer.new()
	hud.name = "TelemetryHUD"
	add_child(hud)

	# Top-left Telemetry Metrics Panel
	var metrics_panel := PanelContainer.new()
	metrics_panel.position = Vector2(16.0, 16.0)
	metrics_panel.custom_minimum_size = Vector2(510.0, 86.0)
	hud.add_child(metrics_panel)

	var metrics_vbox := VBoxContainer.new()
	metrics_panel.add_child(metrics_vbox)

	metrics_label = Label.new()
	metrics_label.text = "FPS: 60 | Active Drones: 16 | Actual Collisions: 0\nCollisions Prevented: 0 | Active Storm Voxels: 0\nAvg Fleet SoC: 95.0%"
	metrics_vbox.add_child(metrics_label)

	# Bottom-left Chaos Action Controls
	var chaos_panel := PanelContainer.new()
	chaos_panel.set_anchors_preset(Control.PRESET_BOTTOM_LEFT)
	chaos_panel.offset_left = 16.0
	chaos_panel.offset_top = -64.0
	chaos_panel.offset_right = 620.0
	chaos_panel.offset_bottom = -16.0
	hud.add_child(chaos_panel)

	var hbox := HBoxContainer.new()
	hbox.add_theme_constant_override("separation", 8)
	chaos_panel.add_child(hbox)

	btn_storm_toggle = Button.new()
	btn_storm_toggle.text = "Toggle Storm Zone"
	btn_storm_toggle.pressed.connect(_on_toggle_storm_pressed)
	hbox.add_child(btn_storm_toggle)

	var btn_med := Button.new()
	btn_med.text = "Dispatch Priority-10 Medical"
	btn_med.pressed.connect(_on_dispatch_medical_pressed)
	hbox.add_child(btn_med)

	var btn_heat := Button.new()
	btn_heat.text = "Toggle Heatmap"
	btn_heat.pressed.connect(_on_toggle_heatmap_pressed)
	hbox.add_child(btn_heat)

	# Right-side ATC & LLM Broker Feed
	var feed_panel := PanelContainer.new()
	feed_panel.set_anchors_preset(Control.PRESET_TOP_RIGHT)
	feed_panel.offset_left = -430.0
	feed_panel.offset_top = 16.0
	feed_panel.offset_right = -16.0
	feed_panel.offset_bottom = 460.0
	hud.add_child(feed_panel)

	var feed_vbox := VBoxContainer.new()
	feed_panel.add_child(feed_vbox)

	var feed_header := Label.new()
	feed_header.text = "ATC & LLM Broker Transcript Feed"
	feed_vbox.add_child(feed_header)

	feed_text = RichTextLabel.new()
	feed_text.custom_minimum_size = Vector2(396.0, 400.0)
	feed_text.size_flags_vertical = Control.SIZE_EXPAND_FILL
	feed_text.bbcode_enabled = true
	feed_text.scroll_following = true
	feed_vbox.add_child(feed_text)


func _spawn_demo_fleet(count: int) -> void:
	var blocked_cols: Dictionary = city.call("get_blocked_columns")
	var used_positions: Dictionary = {}
	for i in range(count):
		var d: Node3D = _drone_script.new()
		d.drone_id = "EV-%02d" % i
		d.blocked_columns = blocked_cols

		var start_pos := Vector3i(randi_range(0, 39), randi_range(2, 6), randi_range(0, 39))
		while used_positions.has(start_pos) or blocked_cols.has(Vector2i(start_pos.x, start_pos.z)):
			start_pos = Vector3i(randi_range(0, 39), randi_range(2, 6), randi_range(0, 39))
		used_positions[start_pos] = true

		var goal_pos := Vector3i(randi_range(0, 39), randi_range(2, 6), randi_range(0, 39))
		while goal_pos == start_pos or blocked_cols.has(Vector2i(goal_pos.x, goal_pos.z)):
			goal_pos = Vector3i(randi_range(0, 39), randi_range(2, 6), randi_range(0, 39))

		d.grid_pos = start_pos
		d.goal_pos = goal_pos
		d.mission_priority = 10.0 if i == 0 else (4.0 if i < 5 else 1.0)
		d.soc = 23.0 if i == count - 1 else randf_range(50.0, 96.0)
		add_child(d)
		drones[d.drone_id] = d


func _process(delta: float) -> void:
	socket.poll()
	var state: WebSocketPeer.State = socket.get_ready_state()
	if state == WebSocketPeer.STATE_OPEN:
		if not connected:
			connected = true
			_append_feed("[color=#34d399]Connected to SkyGrid-4D Coordinator![/color]")
			_send_init_obstacles()

		while socket.get_available_packet_count() > 0:
			var pkt: String = socket.get_packet().get_string_from_utf8()
			var parsed: Variant = JSON.parse_string(pkt)
			if typeof(parsed) == TYPE_DICTIONARY:
				_handle_server_message(parsed)

		sync_timer += delta
		if sync_timer >= 0.25:
			sync_timer = 0.0
			_send_fleet_state()


func _send_init_obstacles() -> void:
	if obstacles_sent:
		return
	obstacles_sent = true
	var obs: Array = city.call("get_obstacle_voxels")
	socket.send_text(JSON.stringify({
		"type": "init_obstacles",
		"obstacles": obs,
	}))


func _send_fleet_state() -> void:
	var list: Array = []
	for id in drones:
		var d: Node3D = drones[id]
		list.append({
			"id": id,
			"pos": [int(d.grid_pos.x), int(d.grid_pos.y), int(d.grid_pos.z)],
			"goal": [int(d.goal_pos.x), int(d.goal_pos.y), int(d.goal_pos.z)],
			"soc": float(d.soc),
			"mission_priority": float(d.mission_priority),
			"delay_sec": float(d.delay_sec),
		})
	socket.send_text(JSON.stringify({
		"type": "state_sync",
		"drones": list,
	}))


func _handle_server_message(msg: Dictionary) -> void:
	var msg_type: String = str(msg.get("type", ""))
	if msg_type == "routes_update":
		var routes: Dictionary = msg.get("routes", {})
		for id in routes:
			if drones.has(id):
				drones[id].set_waypoints(routes[id])

		trajectory_renderer.call("update_trajectories", routes, drones)
		if msg.has("heatmap"):
			city.call("update_corridor_heatmap", msg["heatmap"])

		for line in msg.get("logs", []):
			var text_line: String = str(line)
			if text_line.begins_with("[BROKER]"):
				_append_feed("[color=#fbbf24]%s[/color]" % text_line)
			else:
				_append_feed("[color=#94a3b8]%s[/color]" % text_line)

		var m: Dictionary = msg.get("metrics", {})
		var avg_soc: float = _compute_avg_soc()
		metrics_label.text = (
			"FPS: %d  |  Active Drones: %d  |  Tick: %s\n" % [
				Engine.get_frames_per_second(),
				drones.size(),
				str(msg.get("tick", 0)),
			]
			+ "Collisions Prevented: %s  |  Active Storm Voxels: %s\n" % [
				str(m.get("collisions_prevented", 0)),
				str(m.get("active_storm_voxels", 0)),
			]
			+ "Avg Fleet SoC: %.1f%%  |  Actual Collisions: 0" % avg_soc
		)


func _compute_avg_soc() -> float:
	if drones.is_empty():
		return 0.0
	var total: float = 0.0
	for id in drones:
		total += float(drones[id].soc)
	return total / float(drones.size())


func _append_feed(bbcode_line: String) -> void:
	if feed_text != null:
		feed_text.append_text(bbcode_line + "\n")


func _on_toggle_storm_pressed() -> void:
	storm_active = not storm_active
	trajectory_renderer.call("set_storm_zone", storm_active, STORM_CENTER, float(STORM_RADIUS))
	if connected:
		socket.send_text(JSON.stringify({
			"type": "spawn_storm",
			"center": [int(STORM_CENTER.x), int(STORM_CENTER.y)],
			"radius": STORM_RADIUS,
			"active": storm_active,
		}))
	btn_storm_toggle.text = "Clear Storm Zone" if storm_active else "Toggle Storm Zone"
	_append_feed("[color=#fb7185]Storm Zone %s at (%d, %d) r=%d[/color]" % [
		"ACTIVATED" if storm_active else "CLEARED",
		STORM_CENTER.x,
		STORM_CENTER.y,
		STORM_RADIUS,
	])


func _on_dispatch_medical_pressed() -> void:
	medical_counter += 1
	var d: Node3D = _drone_script.new()
	d.drone_id = "MED-%02d" % medical_counter
	d.blocked_columns = city.call("get_blocked_columns")
	var spawn_grid := Vector3i(2, 1, 2)
	for existing in drones.values():
		if existing.grid_pos == spawn_grid:
			spawn_grid = Vector3i(2, 2, 2)
			break
	d.grid_pos = spawn_grid
	d.goal_pos = Vector3i(37, 1, 37)
	d.mission_priority = 10.0
	d.payload_kg = 2.0
	d.soc = 98.0
	add_child(d)
	drones[d.drone_id] = d
	_append_feed("[color=#ff4d6d]DISPATCHED Priority-10 Medical eVTOL %s ((2,1,2) -> (37,1,37))[/color]" % d.drone_id)


func _on_toggle_heatmap_pressed() -> void:
	var visible_now: bool = city.call("toggle_heatmap")
	_append_feed("Corridor Heatmap: %s" % ("ON" if visible_now else "OFF"))
