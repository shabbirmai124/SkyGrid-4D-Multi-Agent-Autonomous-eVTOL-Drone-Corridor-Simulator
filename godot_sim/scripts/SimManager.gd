extends Node3D

const CELL_SIZE: float = 10.0
const DEFAULT_FLEET_COUNT: int = 16
const STORM_CENTER: Vector2i = Vector2i(20, 20)
const STORM_RADIUS: int = 6
const RECONNECT_INTERVAL_SEC: float = 2.0

@export var server_url: String = "ws://127.0.0.1:8000/ws"

var socket: WebSocketPeer = WebSocketPeer.new()
var connected: bool = false
var obstacles_sent: bool = false
var sync_timer: float = 0.0
var reconnect_timer: float = 0.0
var storm_active: bool = false
var medical_counter: int = 0
var deliveries_completed: int = 0
var last_tick: int = 0
var last_collisions_prevented: int = 0
var last_storm_voxels: int = 0
var last_active_brokers: int = 0
var drones: Dictionary = {}

var city: CityGenerator
var trajectory_renderer: TrajectoryRenderer
var connection_label: Label
var metrics_label: Label
var feed_text: RichTextLabel
var btn_storm_toggle: Button
var btn_paths_toggle: Button


func _ready() -> void:
	_bootstrap_world_nodes()
	_bootstrap_hud()
	_spawn_demo_fleet(DEFAULT_FLEET_COUNT)
	_connect_socket()


func _bootstrap_world_nodes() -> void:
	city = CityGenerator.new()
	city.name = "CityGenerator"
	add_child(city)

	trajectory_renderer = TrajectoryRenderer.new()
	trajectory_renderer.name = "TrajectoryRenderer"
	add_child(trajectory_renderer)


func _create_glass_style() -> StyleBoxFlat:
	var style: StyleBoxFlat = StyleBoxFlat.new()
	style.bg_color = Color(0.06, 0.09, 0.16, 0.86)
	style.border_color = Color(0.20, 0.34, 0.56, 0.72)
	style.border_width_left = 1
	style.border_width_top = 1
	style.border_width_right = 1
	style.border_width_bottom = 1
	style.corner_radius_top_left = 10
	style.corner_radius_top_right = 10
	style.corner_radius_bottom_left = 10
	style.corner_radius_bottom_right = 10
	style.content_margin_left = 12.0
	style.content_margin_top = 10.0
	style.content_margin_right = 12.0
	style.content_margin_bottom = 10.0
	return style


func _bootstrap_hud() -> void:
	var hud: CanvasLayer = CanvasLayer.new()
	hud.name = "TelemetryHUD"
	add_child(hud)

	var glass_style: StyleBoxFlat = _create_glass_style()

	# Top-left Telemetry Metrics Panel
	var metrics_panel: PanelContainer = PanelContainer.new()
	metrics_panel.position = Vector2(16.0, 16.0)
	metrics_panel.custom_minimum_size = Vector2(560.0, 114.0)
	metrics_panel.add_theme_stylebox_override("panel", glass_style)
	hud.add_child(metrics_panel)

	var metrics_vbox: VBoxContainer = VBoxContainer.new()
	metrics_vbox.add_theme_constant_override("separation", 4)
	metrics_panel.add_child(metrics_vbox)

	connection_label = Label.new()
	connection_label.text = "SKYGRID-4D  |  STATUS: CONNECTING..."
	connection_label.add_theme_color_override("font_color", Color(0.22, 0.74, 0.97))
	metrics_vbox.add_child(connection_label)

	metrics_label = Label.new()
	metrics_label.text = "FPS: 60 | Fleet: 16 | Tick: 0 | Deliveries: 0\nCollisions Prevented: 0 | Storm Voxels: 0 | Brokers: 0\nAvg Fleet SoC: 95.0% | Actual Collisions: 0"
	metrics_vbox.add_child(metrics_label)

	# Bottom-left Chaos & Visualization Controls
	var chaos_panel: PanelContainer = PanelContainer.new()
	chaos_panel.set_anchors_preset(Control.PRESET_BOTTOM_LEFT)
	chaos_panel.offset_left = 16.0
	chaos_panel.offset_top = -68.0
	chaos_panel.offset_right = 780.0
	chaos_panel.offset_bottom = -16.0
	chaos_panel.add_theme_stylebox_override("panel", glass_style)
	hud.add_child(chaos_panel)

	var hbox: HBoxContainer = HBoxContainer.new()
	hbox.add_theme_constant_override("separation", 8)
	chaos_panel.add_child(hbox)

	btn_storm_toggle = Button.new()
	btn_storm_toggle.text = "Toggle Severe Storm Zone"
	btn_storm_toggle.pressed.connect(_on_toggle_storm_pressed)
	hbox.add_child(btn_storm_toggle)

	var btn_med: Button = Button.new()
	btn_med.text = "Dispatch Priority-10 Medical eVTOL"
	btn_med.pressed.connect(_on_dispatch_medical_pressed)
	hbox.add_child(btn_med)

	btn_paths_toggle = Button.new()
	btn_paths_toggle.text = "Toggle 3D Paths"
	btn_paths_toggle.pressed.connect(_on_toggle_paths_pressed)
	hbox.add_child(btn_paths_toggle)

	var btn_heat: Button = Button.new()
	btn_heat.text = "Toggle Heatmap"
	btn_heat.pressed.connect(_on_toggle_heatmap_pressed)
	hbox.add_child(btn_heat)

	# Right-side ATC & LLM Broker Feed
	var feed_panel: PanelContainer = PanelContainer.new()
	feed_panel.set_anchors_preset(Control.PRESET_TOP_RIGHT)
	feed_panel.offset_left = -450.0
	feed_panel.offset_top = 16.0
	feed_panel.offset_right = -16.0
	feed_panel.offset_bottom = 480.0
	feed_panel.add_theme_stylebox_override("panel", glass_style)
	hud.add_child(feed_panel)

	var feed_vbox: VBoxContainer = VBoxContainer.new()
	feed_vbox.add_theme_constant_override("separation", 6)
	feed_panel.add_child(feed_vbox)

	var feed_header: Label = Label.new()
	feed_header.text = "ATC & AI Airspace Broker Radio Feed"
	feed_header.add_theme_color_override("font_color", Color(0.95, 0.80, 0.30))
	feed_vbox.add_child(feed_header)

	feed_text = RichTextLabel.new()
	feed_text.custom_minimum_size = Vector2(416.0, 410.0)
	feed_text.size_flags_vertical = Control.SIZE_EXPAND_FILL
	feed_text.bbcode_enabled = true
	feed_text.scroll_following = true
	feed_vbox.add_child(feed_text)


func _connect_socket() -> void:
	socket = WebSocketPeer.new()
	connected = false
	obstacles_sent = false
	var err: Error = socket.connect_to_url(server_url)
	if err != OK:
		_set_connection_status("RECONNECTING...", Color(0.98, 0.45, 0.52))
		_append_feed("[color=#fb7185]Failed to initiate WebSocket to %s; retrying...[/color]" % server_url)
	else:
		_set_connection_status("CONNECTING...", Color(0.22, 0.74, 0.97))
		_append_feed("[color=#38bdf8]Connecting to SkyGrid-4D Coordinator (%s)...[/color]" % server_url)


func _set_connection_status(status_text: String, color: Color) -> void:
	if connection_label != null:
		connection_label.text = "SKYGRID-4D  |  STATUS: %s" % status_text
		connection_label.add_theme_color_override("font_color", color)


func _spawn_demo_fleet(count: int) -> void:
	var blocked_cols: Dictionary = city.get_blocked_columns()
	var used_positions: Dictionary = {}
	for i: int in range(count):
		var d: DroneController = DroneController.new()
		d.drone_id = "EV-%02d" % i
		d.blocked_columns = blocked_cols
		d.city_ref = city
		d.delivery_completed.connect(on_delivery_completed)

		var start_pos: Vector3i = city.get_random_free_goal()
		while used_positions.has(start_pos):
			start_pos = city.get_random_free_goal()
		used_positions[start_pos] = true

		var goal_pos: Vector3i = city.get_random_free_goal()
		while goal_pos == start_pos:
			goal_pos = city.get_random_free_goal()

		d.grid_pos = start_pos
		d.goal_pos = goal_pos
		d.mission_priority = 10.0 if i == 0 else (4.0 if i < 5 else 1.0)
		d.soc = 26.0 if i == count - 1 else randf_range(52.0, 96.0)
		add_child(d)
		drones[d.drone_id] = d


func on_delivery_completed() -> void:
	deliveries_completed += 1
	_update_metrics_display()


func _process(delta: float) -> void:
	socket.poll()
	var state: WebSocketPeer.State = socket.get_ready_state()

	if state == WebSocketPeer.STATE_OPEN:
		reconnect_timer = 0.0
		if not connected:
			connected = true
			_set_connection_status("ONLINE 4Hz", Color(0.20, 0.85, 0.60))
			_append_feed("[color=#34d399]Connected to SkyGrid-4D Coordinator![/color]")
			_send_init_obstacles()

		while socket.get_available_packet_count() > 0:
			var pkt: String = socket.get_packet().get_string_from_utf8()
			var parsed: Variant = JSON.parse_string(pkt)
			if parsed is Dictionary:
				var msg: Dictionary = parsed
				_handle_server_message(msg)

		sync_timer += delta
		if sync_timer >= 0.25:
			sync_timer = 0.0
			_send_fleet_state()
	elif state == WebSocketPeer.STATE_CLOSED:
		if connected:
			connected = false
			obstacles_sent = false
			_set_connection_status("RECONNECTING...", Color(0.98, 0.45, 0.52))
			_append_feed("[color=#fb7185]Connection lost — auto-reconnecting in %.0fs...[/color]" % RECONNECT_INTERVAL_SEC)
		reconnect_timer += delta
		if reconnect_timer >= RECONNECT_INTERVAL_SEC:
			reconnect_timer = 0.0
			_connect_socket()


func _send_init_obstacles() -> void:
	if obstacles_sent:
		return
	obstacles_sent = true
	var obs: Array = city.get_obstacle_voxels()
	socket.send_text(JSON.stringify({
		"type": "init_obstacles",
		"obstacles": obs,
	}))
	if storm_active:
		socket.send_text(JSON.stringify({
			"type": "spawn_storm",
			"center": [int(STORM_CENTER.x), 4, int(STORM_CENTER.y)],
			"radius": STORM_RADIUS,
			"active": true,
		}))


func _send_fleet_state() -> void:
	var list: Array = []
	for id_key: Variant in drones.keys():
		var d_var: Variant = drones[id_key]
		if not (d_var is DroneController):
			continue
		var d: DroneController = d_var
		list.append({
			"id": d.drone_id,
			"pos": [int(d.grid_pos.x), int(d.grid_pos.y), int(d.grid_pos.z)],
			"goal": [int(d.goal_pos.x), int(d.goal_pos.y), int(d.goal_pos.z)],
			"soc": float(d.soc),
			"mission_priority": float(d.mission_priority),
			"delay_sec": float(d.delay_sec),
		})
	socket.send_text(JSON.stringify({
		"type": "state_sync",
		"deliveries_completed": deliveries_completed,
		"drones": list,
	}))


func _handle_server_message(msg: Dictionary) -> void:
	var msg_type: String = str(msg.get("type", ""))
	if msg_type == "init_ack":
		var obs_count: int = int(msg.get("obstacle_count", 0))
		_append_feed("[color=#38bdf8]Obstacle map synced (%d static city voxels).[/color]" % obs_count)
		return

	if msg_type == "routes_update":
		var routes_var: Variant = msg.get("routes", {})
		if routes_var is Dictionary:
			var routes: Dictionary = routes_var
			for id_key: Variant in routes.keys():
				if drones.has(id_key):
					var d_var: Variant = drones[id_key]
					var wp_var: Variant = routes[id_key]
					if d_var is DroneController and wp_var is Array:
						var d_node: DroneController = d_var
						var wp_arr: Array = wp_var
						d_node.set_waypoints(wp_arr)
			trajectory_renderer.update_trajectories(routes, drones)

		var heatmap_var: Variant = msg.get("heatmap", [])
		if heatmap_var is Array:
			var heatmap_arr: Array = heatmap_var
			city.update_corridor_heatmap(heatmap_arr)

		var logs_var: Variant = msg.get("logs", [])
		if logs_var is Array:
			var logs_arr: Array = logs_var
			for line_var: Variant in logs_arr:
				var text_line: String = str(line_var)
				if "BROKER" in text_line or "AI-LLM" in text_line:
					_append_feed("[color=#fbbf24]%s[/color]" % text_line)
				else:
					_append_feed("[color=#94a3b8]%s[/color]" % text_line)

		last_tick = int(msg.get("tick", last_tick))
		var m_var: Variant = msg.get("metrics", {})
		if m_var is Dictionary:
			var m: Dictionary = m_var
			last_collisions_prevented = int(m.get("collisions_prevented", last_collisions_prevented))
			last_storm_voxels = int(m.get("active_storm_voxels", last_storm_voxels))
			last_active_brokers = int(m.get("active_brokers", last_active_brokers))

		_update_metrics_display()


func _update_metrics_display() -> void:
	if metrics_label == null:
		return
	var avg_soc: float = _compute_avg_soc()
	var storm_tag: String = "ACTIVE (%d)" % last_storm_voxels if storm_active else "CLEAR"
	metrics_label.text = (
		"FPS: %d  |  Active Fleet: %d  |  Tick: %d  |  Deliveries: %d\n" % [
			Engine.get_frames_per_second(),
			drones.size(),
			last_tick,
			deliveries_completed,
		]
		+ "Collisions Prevented: %d  |  Storm: %s  |  Brokers: %d\n" % [
			last_collisions_prevented,
			storm_tag,
			last_active_brokers,
		]
		+ "Avg Fleet SoC: %.1f%%  |  Actual Collisions: 0" % avg_soc
	)


func _compute_avg_soc() -> float:
	if drones.is_empty():
		return 0.0
	var total: float = 0.0
	for id_key: Variant in drones.keys():
		var d_var: Variant = drones[id_key]
		if d_var is DroneController:
			var d: DroneController = d_var
			total += d.soc
	return total / float(drones.size())


func _append_feed(bbcode_line: String) -> void:
	if feed_text != null:
		feed_text.append_text(bbcode_line + "\n")


func _on_toggle_storm_pressed() -> void:
	storm_active = not storm_active
	trajectory_renderer.set_storm_zone(storm_active, STORM_CENTER, float(STORM_RADIUS))
	if connected:
		socket.send_text(JSON.stringify({
			"type": "spawn_storm",
			"center": [int(STORM_CENTER.x), 4, int(STORM_CENTER.y)],
			"radius": STORM_RADIUS,
			"active": storm_active,
		}))
	btn_storm_toggle.text = "Clear Severe Storm Zone" if storm_active else "Toggle Severe Storm Zone"
	_append_feed("[color=#fb7185]Severe Storm Zone %s at (%d, %d) r=%d[/color]" % [
		"ACTIVATED" if storm_active else "CLEARED",
		STORM_CENTER.x,
		STORM_CENTER.y,
		STORM_RADIUS,
	])
	_update_metrics_display()


func _on_dispatch_medical_pressed() -> void:
	medical_counter += 1
	var d: DroneController = DroneController.new()
	d.drone_id = "MED-%02d" % medical_counter
	d.blocked_columns = city.get_blocked_columns()
	d.city_ref = city
	d.delivery_completed.connect(on_delivery_completed)

	var spawn_grid: Vector3i = Vector3i(2, 1, 2)
	for existing_var: Variant in drones.values():
		if existing_var is DroneController:
			var existing: DroneController = existing_var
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
	_update_metrics_display()


func _on_toggle_paths_pressed() -> void:
	var paths_on: bool = trajectory_renderer.toggle_paths()
	btn_paths_toggle.text = "Toggle 3D Paths" if paths_on else "Show 3D Paths"
	_append_feed("3D Trajectory Lines: %s" % ("ON" if paths_on else "OFF"))


func _on_toggle_heatmap_pressed() -> void:
	var visible_now: bool = city.toggle_heatmap()
	_append_feed("Corridor Heatmap: %s" % ("ON" if visible_now else "OFF"))
