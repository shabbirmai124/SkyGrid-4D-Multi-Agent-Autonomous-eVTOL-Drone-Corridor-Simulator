class_name DroneController
extends Node3D

signal delivery_completed

const CELL_SIZE: float = 10.0
const MOVE_SPEED: float = 32.0
const SIM_ENERGY_SCALE: float = 18.0
const LOW_SOC_THRESHOLD: float = 24.0
const RECHARGE_TARGET_SOC: float = 98.0
const RECHARGE_RATE: float = 30.0

const VERTIPORT_PADS: Array[Vector3i] = [
	Vector3i(2, 1, 2),
	Vector3i(37, 1, 2),
	Vector3i(2, 1, 37),
	Vector3i(37, 1, 37),
]

var drone_id: String = "EV-00"
var grid_pos: Vector3i = Vector3i(2, 2, 2)
var goal_pos: Vector3i = Vector3i(20, 4, 20)
var target_world_pos: Vector3 = Vector3.ZERO
var current_waypoints: Array = []

var soc: float = 95.0
var mission_priority: float = 1.0
var delay_sec: float = 0.0
var payload_kg: float = 4.0
var is_charging_divert: bool = false
var deliveries_completed: int = 0
var blocked_columns: Dictionary = {}
var city_ref: CityGenerator

var _body_mesh: MeshInstance3D
var _body_mat: StandardMaterial3D
var _status_label: Label3D
var _rotors: Array[MeshInstance3D] = []


func _ready() -> void:
	_build_visuals()
	target_world_pos = Vector3(float(grid_pos.x), float(grid_pos.y), float(grid_pos.z)) * CELL_SIZE
	global_position = target_world_pos
	_refresh_visuals()


func _build_visuals() -> void:
	_body_mat = StandardMaterial3D.new()
	_body_mat.emission_enabled = true
	_body_mat.emission_energy_multiplier = 1.1

	_body_mesh = MeshInstance3D.new()
	_body_mesh.name = "BodyMesh"
	var fuselage: BoxMesh = BoxMesh.new()
	fuselage.size = Vector3(3.4, 1.1, 4.2)
	_body_mesh.mesh = fuselage
	_body_mesh.material_override = _body_mat
	add_child(_body_mesh)

	var arm_mesh: BoxMesh = BoxMesh.new()
	arm_mesh.size = Vector3(6.4, 0.32, 0.50)
	var arm_x: MeshInstance3D = MeshInstance3D.new()
	arm_x.mesh = arm_mesh
	arm_x.material_override = _body_mat
	add_child(arm_x)

	var arm_z: MeshInstance3D = MeshInstance3D.new()
	arm_z.mesh = arm_mesh
	arm_z.rotation = Vector3(0.0, PI * 0.5, 0.0)
	arm_z.material_override = _body_mat
	add_child(arm_z)

	var rotor_mat: StandardMaterial3D = StandardMaterial3D.new()
	rotor_mat.albedo_color = Color(0.84, 0.90, 0.98, 0.88)
	rotor_mat.metallic = 0.4
	rotor_mat.roughness = 0.35

	var rotor_offsets: Array[Vector3] = [
		Vector3(-2.1, 0.55, -2.1),
		Vector3(2.1, 0.55, -2.1),
		Vector3(-2.1, 0.55, 2.1),
		Vector3(2.1, 0.55, 2.1),
	]
	for offset: Vector3 in rotor_offsets:
		var rotor_inst: MeshInstance3D = MeshInstance3D.new()
		var rotor_cyl: CylinderMesh = CylinderMesh.new()
		rotor_cyl.top_radius = 1.1
		rotor_cyl.bottom_radius = 1.1
		rotor_cyl.height = 0.22
		rotor_inst.mesh = rotor_cyl
		rotor_inst.material_override = rotor_mat
		rotor_inst.position = offset
		add_child(rotor_inst)
		_rotors.append(rotor_inst)

	_status_label = Label3D.new()
	_status_label.name = "StatusLabel"
	_status_label.position = Vector3(0.0, 3.1, 0.0)
	_status_label.billboard = BaseMaterial3D.BILLBOARD_ENABLED
	_status_label.pixel_size = 0.045
	_status_label.font_size = 36
	_status_label.outline_size = 8
	add_child(_status_label)


func get_role_color() -> Color:
	if soc < LOW_SOC_THRESHOLD or is_charging_divert:
		return Color(1.0, 0.50, 0.05)
	if mission_priority >= 9.5:
		return Color(1.0, 0.16, 0.28)
	if mission_priority >= 3.5:
		return Color(0.05, 0.85, 1.0)
	return Color(0.22, 0.95, 0.48)


func set_waypoints(pts: Array) -> void:
	current_waypoints = pts
	if pts.size() > 1:
		var next_pt_var: Variant = pts[1]
		if next_pt_var is Array:
			var next_pt: Array = next_pt_var
			if next_pt.size() >= 3:
				var next_grid: Vector3i = Vector3i(int(next_pt[0]), int(next_pt[1]), int(next_pt[2]))
				if next_grid == grid_pos and grid_pos != goal_pos:
					delay_sec += 0.25
				grid_pos = next_grid
				target_world_pos = Vector3(float(grid_pos.x), float(grid_pos.y), float(grid_pos.z)) * CELL_SIZE


func _physics_process(delta: float) -> void:
	for rotor: MeshInstance3D in _rotors:
		rotor.rotate_y(18.0 * delta)

	var prev_pos: Vector3 = global_position
	global_position = global_position.move_toward(target_world_pos, MOVE_SPEED * delta)
	var vel: Vector3 = (global_position - prev_pos) / maxf(delta, 0.0001)

	# Realistic eVTOL Power Draw & Battery Discharge Model (Section 4.4)
	if not (is_charging_divert and grid_pos == goal_pos and global_position.distance_to(target_world_pos) < 1.5):
		var horiz_sq: float = Vector2(vel.x, vel.z).length_squared()
		var climb_v: float = maxf(0.0, vel.y)
		var power_w: float = 80.0 + (120.0 * (15.0 + payload_kg)) + (250.0 * climb_v) + (1.8 * horiz_sq)
		soc = maxf(0.0, soc - ((power_w * delta * SIM_ENERGY_SCALE) / (3600.0 * 1500.0)) * 100.0)

	# Autonomous Charging State Machine (< 24.0% SoC -> nearest Vertiport)
	if soc < LOW_SOC_THRESHOLD and not is_charging_divert:
		is_charging_divert = true
		goal_pos = _nearest_vertiport(grid_pos)

	if grid_pos == goal_pos and global_position.distance_to(target_world_pos) < 1.5:
		if is_charging_divert:
			soc = minf(100.0, soc + RECHARGE_RATE * delta)
			if soc >= RECHARGE_TARGET_SOC:
				is_charging_divert = false
				delay_sec = 0.0
				goal_pos = _pick_next_goal()
		else:
			deliveries_completed += 1
			delay_sec = 0.0
			delivery_completed.emit()
			goal_pos = _pick_next_goal()

	_refresh_visuals()


func _nearest_vertiport(from_pos: Vector3i) -> Vector3i:
	var best_vp: Vector3i = VERTIPORT_PADS[0]
	var best_dist: float = 1e9
	for vp: Vector3i in VERTIPORT_PADS:
		var dist: float = Vector3(vp - from_pos).length()
		if dist < best_dist:
			best_dist = dist
			best_vp = vp
	return best_vp


func _pick_next_goal() -> Vector3i:
	if city_ref != null:
		return city_ref.get_random_free_goal()
	for _attempt: int in range(120):
		var cand: Vector3i = Vector3i(randi_range(1, 38), randi_range(2, 6), randi_range(1, 38))
		if not blocked_columns.has(Vector2i(cand.x, cand.z)):
			return cand
	return VERTIPORT_PADS[randi() % VERTIPORT_PADS.size()]


func _refresh_visuals() -> void:
	var role_col: Color = get_role_color()
	if _status_label != null:
		var tag: String = "CARGO"
		if soc < LOW_SOC_THRESHOLD or is_charging_divert:
			tag = "CHG-RTB"
		elif mission_priority >= 9.5:
			tag = "MED-P10"
		elif mission_priority >= 3.5:
			tag = "EXP-P4"
		_status_label.modulate = role_col.lightened(0.25)
		_status_label.text = "%s [%s]\nSoC: %.0f%%" % [drone_id, tag, soc]

	if _body_mat != null:
		var emission_energy: float = 0.75
		if soc < LOW_SOC_THRESHOLD or is_charging_divert:
			var pulse: float = 0.5 + 0.5 * sin(float(Time.get_ticks_msec()) * 0.012)
			emission_energy = 0.40 + pulse * 1.45
		elif mission_priority >= 9.5:
			emission_energy = 1.25

		_body_mat.albedo_color = role_col
		_body_mat.emission = role_col
		_body_mat.emission_energy_multiplier = emission_energy
