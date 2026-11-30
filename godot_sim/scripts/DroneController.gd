extends Node3D
class_name DroneController

const CELL_SIZE: float = 10.0
const MOVE_SPEED: float = 28.0
const LOW_SOC_THRESHOLD: float = 22.0
const RECHARGE_TARGET_SOC: float = 98.0

const VERTIPORT_COORDS: Array[Vector3i] = [
	Vector3i(2, 1, 2),
	Vector3i(37, 1, 2),
	Vector3i(2, 1, 37),
	Vector3i(37, 1, 37),
]

var drone_id: String = "EV-00"
var grid_pos: Vector3i = Vector3i.ZERO
var goal_pos: Vector3i = Vector3i.ZERO
var target_world_pos: Vector3 = Vector3.ZERO
var soc: float = 95.0
var mission_priority: float = 1.0
var delay_sec: float = 0.0
var payload_kg: float = 4.0
var is_charging_divert: bool = false
var deliveries_completed: int = 0
var blocked_columns: Dictionary = {}

var _body_mesh: MeshInstance3D
var _body_mat: StandardMaterial3D
var _status_label: Label3D


func _ready() -> void:
	_build_visuals()
	target_world_pos = Vector3(grid_pos) * CELL_SIZE
	global_position = target_world_pos
	_refresh_visuals()


func _build_visuals() -> void:
	_body_mat = StandardMaterial3D.new()
	_body_mat.emission_enabled = true

	_body_mesh = MeshInstance3D.new()
	_body_mesh.name = "BodyMesh"
	var fuselage := BoxMesh.new()
	fuselage.size = Vector3(3.6, 1.1, 4.8)
	_body_mesh.mesh = fuselage
	_body_mesh.material_override = _body_mat
	add_child(_body_mesh)

	var arm_mesh := BoxMesh.new()
	arm_mesh.size = Vector3(6.6, 0.35, 0.55)
	var arm_x := MeshInstance3D.new()
	arm_x.mesh = arm_mesh
	arm_x.material_override = _body_mat
	add_child(arm_x)

	var arm_z := MeshInstance3D.new()
	arm_z.mesh = arm_mesh
	arm_z.rotation = Vector3(0.0, PI * 0.5, 0.0)
	arm_z.material_override = _body_mat
	add_child(arm_z)

	_status_label = Label3D.new()
	_status_label.name = "StatusLabel"
	_status_label.position = Vector3(0.0, 3.2, 0.0)
	_status_label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
	_status_label.font_size = 40
	add_child(_status_label)


func set_waypoints(pts: Array) -> void:
	if pts.size() > 1:
		var next_pt: Array = pts[1]
		var next_grid := Vector3i(int(next_pt[0]), int(next_pt[1]), int(next_pt[2]))
		if next_grid == grid_pos and grid_pos != goal_pos:
			delay_sec += 0.25
		grid_pos = next_grid
		target_world_pos = Vector3(grid_pos) * CELL_SIZE


func _physics_process(delta: float) -> void:
	var prev_pos: Vector3 = global_position
	global_position = global_position.move_toward(target_world_pos, MOVE_SPEED * delta)
	var vel: Vector3 = (global_position - prev_pos) / maxf(delta, 0.0001)

	# Realistic eVTOL Power Draw & Battery Discharge Model (Section 4D)
	var horiz_sq: float = Vector2(vel.x, vel.z).length_squared()
	var climb_v: float = maxf(0.0, vel.y)
	var power_w: float = 80.0 + (120.0 * (15.0 + payload_kg)) + (250.0 * climb_v) + (1.8 * horiz_sq)
	soc = maxf(0.0, soc - ((power_w * delta) / (3600.0 * 1500.0)) * 100.0)

	# Autonomous Charging State Machine (Section 4D)
	if soc < LOW_SOC_THRESHOLD and not is_charging_divert:
		is_charging_divert = true
		goal_pos = _nearest_vertiport(grid_pos)

	if grid_pos == goal_pos:
		if is_charging_divert:
			soc = minf(100.0, soc + 35.0 * delta)
			if soc >= RECHARGE_TARGET_SOC:
				is_charging_divert = false
				goal_pos = _pick_random_cruise_goal()
		else:
			deliveries_completed += 1
			delay_sec = 0.0
			goal_pos = _pick_random_cruise_goal()

	_refresh_visuals()


func _nearest_vertiport(from_pos: Vector3i) -> Vector3i:
	var best_vp: Vector3i = VERTIPORT_COORDS[0]
	var best_dist: float = 1e9
	for vp in VERTIPORT_COORDS:
		var dist: float = Vector3(vp - from_pos).length()
		if dist < best_dist:
			best_dist = dist
			best_vp = vp
	return best_vp


func _pick_random_cruise_goal() -> Vector3i:
	for _attempt in range(120):
		var cand := Vector3i(randi_range(0, 39), randi_range(2, 6), randi_range(0, 39))
		if not blocked_columns.has(Vector2i(cand.x, cand.z)):
			return cand
	return VERTIPORT_COORDS[randi() % VERTIPORT_COORDS.size()]


func _refresh_visuals() -> void:
	if _status_label != null:
		var state_tag: String = "CHG" if is_charging_divert else "FLT"
		_status_label.text = "%s | %.0f%% [%s]" % [drone_id, soc, state_tag]

	if _body_mat != null:
		var col := Color(0.2, 0.92, 0.45)  # Standard Cargo (1.0) = Green
		var emission_energy: float = 0.55
		if soc < LOW_SOC_THRESHOLD or is_charging_divert:
			# Blinking Orange for Low Battery (< 22%) / Charging Divert
			col = Color(1.0, 0.55, 0.1)
			var pulse: float = 0.5 + 0.5 * sin(float(Time.get_ticks_msec()) * 0.012)
			emission_energy = 0.35 + pulse * 1.35
		elif mission_priority >= 9.5:
			col = Color(1.0, 0.22, 0.28)  # Medical (10.0) = Red
		elif mission_priority >= 3.5:
			col = Color(0.15, 0.85, 1.0)  # Express (4.0) = Cyan

		_body_mat.albedo_color = col
		_body_mat.emission = col
		_body_mat.emission_energy_multiplier = emission_energy
