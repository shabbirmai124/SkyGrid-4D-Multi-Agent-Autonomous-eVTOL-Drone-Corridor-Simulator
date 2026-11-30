class_name CityGenerator
extends Node3D

const GRID_X: int = 40
const GRID_Y: int = 8
const GRID_Z: int = 40
const CELL_SIZE: float = 10.0

const VERTIPORT_PADS: Array[Vector3i] = [
	Vector3i(2, 1, 2),
	Vector3i(37, 1, 2),
	Vector3i(2, 1, 37),
	Vector3i(37, 1, 37),
]

var obstacle_voxels: Array = []
var blocked_columns: Dictionary = {}
var blocked_xz_max_y: Dictionary = {}
var vertiports: Array = [
	{"id": "VP-NW", "name": "Northwest Hub", "pos": [2, 1, 2]},
	{"id": "VP-NE", "name": "Northeast Hub", "pos": [37, 1, 2]},
	{"id": "VP-SW", "name": "Southwest Hub", "pos": [2, 1, 37]},
	{"id": "VP-SE", "name": "Southeast Hub", "pos": [37, 1, 37]},
]

var camera: Camera3D
var _cam_yaw: float = -0.78
var _cam_pitch: float = -0.52
var _looking: bool = false
var _fly_speed: float = 110.0

var _buildings_multimesh: MultiMeshInstance3D
var _roads_multimesh: MultiMeshInstance3D
var _heatmap_multimesh: MultiMeshInstance3D
var _heatmap_visible: bool = true


func _ready() -> void:
	_build_lighting_and_environment()
	_build_ground_and_roads()
	_build_city_multimesh()
	_build_vertiports()
	_build_heatmap_multimesh()
	_build_camera()


func get_obstacle_voxels() -> Array:
	return obstacle_voxels.duplicate(true)


func get_blocked_columns() -> Dictionary:
	return blocked_columns.duplicate()


func get_random_free_goal() -> Vector3i:
	for _attempt: int in range(120):
		var gx: int = randi_range(1, GRID_X - 2)
		var gz: int = randi_range(1, GRID_Z - 2)
		var gy: int = randi_range(2, 6)
		var key: Vector2i = Vector2i(gx, gz)
		var max_blocked_var: Variant = blocked_xz_max_y.get(key, -1)
		var max_blocked_y: int = int(max_blocked_var)
		if gy > max_blocked_y + 1:
			return Vector3i(gx, gy, gz)
	return Vector3i(20, 6, 20)


func _is_near_vertiport(gx: int, gz: int) -> bool:
	for pad: Vector3i in VERTIPORT_PADS:
		if absi(gx - pad.x) <= 2 and absi(gz - pad.z) <= 2:
			return true
	return false


func _build_lighting_and_environment() -> void:
	var env: Environment = Environment.new()
	env.background_mode = Environment.BG_SKY
	var sky: Sky = Sky.new()
	var sky_mat: ProceduralSkyMaterial = ProceduralSkyMaterial.new()
	sky_mat.sky_top_color = Color(0.03, 0.05, 0.10)
	sky_mat.sky_horizon_color = Color(0.07, 0.11, 0.20)
	sky_mat.ground_bottom_color = Color(0.02, 0.03, 0.06)
	sky.sky_material = sky_mat
	env.sky = sky
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.45, 0.56, 0.76)
	env.ambient_light_energy = 0.75

	var world_env: WorldEnvironment = WorldEnvironment.new()
	world_env.name = "WorldEnvironment"
	world_env.environment = env
	add_child(world_env)

	var sun: DirectionalLight3D = DirectionalLight3D.new()
	sun.name = "SunLight"
	sun.light_color = Color(0.95, 0.96, 1.0)
	sun.light_energy = 1.35
	sun.rotation = Vector3(deg_to_rad(-50.0), deg_to_rad(-35.0), 0.0)
	sun.position = Vector3(0.0, 180.0, 0.0)
	sun.shadow_enabled = false
	add_child(sun)


func _build_ground_and_roads() -> void:
	var ground: MeshInstance3D = MeshInstance3D.new()
	ground.name = "CityGround"
	var plane: BoxMesh = BoxMesh.new()
	plane.size = Vector3(float(GRID_X) * CELL_SIZE + 40.0, 1.0, float(GRID_Z) * CELL_SIZE + 40.0)
	var mat: StandardMaterial3D = StandardMaterial3D.new()
	mat.albedo_color = Color(0.05, 0.07, 0.12)
	mat.roughness = 0.92
	plane.material = mat
	ground.mesh = plane
	ground.position = Vector3(float(GRID_X - 1) * CELL_SIZE * 0.5, -0.5, float(GRID_Z - 1) * CELL_SIZE * 0.5)
	add_child(ground)

	# Render road avenues (x % 5 == 0 and z % 5 == 0) in a single MultiMeshInstance3D draw call
	var road_transforms: Array[Transform3D] = []
	var span_x: float = float(GRID_X) * CELL_SIZE
	var span_z: float = float(GRID_Z) * CELL_SIZE
	var center_x: float = float(GRID_X - 1) * CELL_SIZE * 0.5
	var center_z: float = float(GRID_Z - 1) * CELL_SIZE * 0.5

	for gx: int in range(0, GRID_X, 5):
		var xform_x: Transform3D = Transform3D(
			Basis().scaled(Vector3(CELL_SIZE * 0.85, 0.12, span_z)),
			Vector3(float(gx) * CELL_SIZE, 0.08, center_z)
		)
		road_transforms.append(xform_x)

	for gz: int in range(0, GRID_Z, 5):
		var xform_z: Transform3D = Transform3D(
			Basis().scaled(Vector3(span_x, 0.12, CELL_SIZE * 0.85)),
			Vector3(center_x, 0.09, float(gz) * CELL_SIZE)
		)
		road_transforms.append(xform_z)

	var road_mm: MultiMesh = MultiMesh.new()
	road_mm.transform_format = MultiMesh.TRANSFORM_3D
	var road_box: BoxMesh = BoxMesh.new()
	road_box.size = Vector3(1.0, 1.0, 1.0)
	var road_mat: StandardMaterial3D = StandardMaterial3D.new()
	road_mat.albedo_color = Color(0.11, 0.15, 0.23)
	road_mat.roughness = 0.88
	road_box.material = road_mat
	road_mm.mesh = road_box
	road_mm.instance_count = road_transforms.size()

	for i: int in range(road_transforms.size()):
		road_mm.set_instance_transform(i, road_transforms[i])

	_roads_multimesh = MultiMeshInstance3D.new()
	_roads_multimesh.name = "CityRoadsMultiMesh"
	_roads_multimesh.multimesh = road_mm
	add_child(_roads_multimesh)


func _build_city_multimesh() -> void:
	var rng: RandomNumberGenerator = RandomNumberGenerator.new()
	rng.seed = 42

	var building_transforms: Array[Transform3D] = []
	var building_colors: Array[Color] = []
	obstacle_voxels.clear()
	blocked_columns.clear()
	blocked_xz_max_y.clear()

	for gx: int in range(1, GRID_X - 1):
		if gx % 5 == 0:
			continue
		for gz: int in range(1, GRID_Z - 1):
			if gz % 5 == 0:
				continue
			if _is_near_vertiport(gx, gz):
				continue
			if rng.randf() > 0.56:
				continue

			var center_dist: float = Vector2(float(gx) - 19.5, float(gz) - 19.5).length()
			var height_layers: int = 2
			if center_dist < 10.0:
				height_layers = rng.randi_range(3, 5)
			elif center_dist < 16.0:
				height_layers = rng.randi_range(2, 4)
			else:
				height_layers = rng.randi_range(1, 3)

			var col_key: Vector2i = Vector2i(gx, gz)
			blocked_columns[col_key] = true
			blocked_xz_max_y[col_key] = height_layers
			for cy: int in range(0, height_layers + 1):
				obstacle_voxels.append([int(gx), int(cy), int(gz)])

			var world_h: float = float(height_layers) * CELL_SIZE
			var b_basis: Basis = Basis().scaled(Vector3(CELL_SIZE - 1.4, world_h, CELL_SIZE - 1.4))
			var b_origin: Vector3 = Vector3(float(gx) * CELL_SIZE, world_h * 0.5, float(gz) * CELL_SIZE)
			building_transforms.append(Transform3D(b_basis, b_origin))

			var shade: float = 0.14 + float(height_layers) * 0.042
			building_colors.append(Color(shade * 0.88, shade + 0.03, shade + 0.12))

	var mm: MultiMesh = MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.use_colors = true
	var box: BoxMesh = BoxMesh.new()
	box.size = Vector3(1.0, 1.0, 1.0)
	mm.mesh = box
	mm.instance_count = building_transforms.size()

	for i: int in range(building_transforms.size()):
		mm.set_instance_transform(i, building_transforms[i])
		mm.set_instance_color(i, building_colors[i])

	_buildings_multimesh = MultiMeshInstance3D.new()
	_buildings_multimesh.name = "CityBuildingsMultiMesh"
	_buildings_multimesh.multimesh = mm
	var mat: StandardMaterial3D = StandardMaterial3D.new()
	mat.vertex_color_use_as_albedo = true
	mat.roughness = 0.76
	_buildings_multimesh.material_override = mat
	add_child(_buildings_multimesh)


func _build_vertiports() -> void:
	var pillar_mat: StandardMaterial3D = StandardMaterial3D.new()
	pillar_mat.albedo_color = Color(0.14, 0.20, 0.30)
	pillar_mat.roughness = 0.8

	var pad_mat: StandardMaterial3D = StandardMaterial3D.new()
	pad_mat.albedo_color = Color(0.12, 0.94, 0.56)
	pad_mat.emission_enabled = true
	pad_mat.emission = Color(0.10, 0.82, 0.48)
	pad_mat.emission_energy_multiplier = 1.25

	for vp_var: Variant in vertiports:
		if not (vp_var is Dictionary):
			continue
		var vp: Dictionary = vp_var
		var p_var: Variant = vp.get("pos", [2, 1, 2])
		if not (p_var is Array):
			continue
		var p: Array = p_var
		if p.size() < 3:
			continue
		var px: float = float(int(p[0])) * CELL_SIZE
		var py: float = float(int(p[1])) * CELL_SIZE
		var pz: float = float(int(p[2])) * CELL_SIZE

		var pillar: MeshInstance3D = MeshInstance3D.new()
		var p_cyl: CylinderMesh = CylinderMesh.new()
		p_cyl.top_radius = 10.0
		p_cyl.bottom_radius = 11.5
		p_cyl.height = py
		pillar.mesh = p_cyl
		pillar.position = Vector3(px, py * 0.5, pz)
		pillar.material_override = pillar_mat
		add_child(pillar)

		var pad: MeshInstance3D = MeshInstance3D.new()
		var cyl: CylinderMesh = CylinderMesh.new()
		cyl.top_radius = 9.5
		cyl.bottom_radius = 9.5
		cyl.height = 0.6
		pad.mesh = cyl
		pad.position = Vector3(px, py + 0.15, pz)
		pad.material_override = pad_mat
		add_child(pad)

		var lbl: Label3D = Label3D.new()
		lbl.text = "%s\nCHARGING HUB" % str(vp.get("id", "VP"))
		lbl.position = Vector3(px, py + 6.5, pz)
		lbl.billboard = BaseMaterial3D.BILLBOARD_ENABLED
		lbl.font_size = 44
		lbl.outline_size = 8
		lbl.modulate = Color(0.45, 1.0, 0.78)
		add_child(lbl)


func _build_heatmap_multimesh() -> void:
	var mm: MultiMesh = MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.use_colors = true
	var quad: BoxMesh = BoxMesh.new()
	quad.size = Vector3(CELL_SIZE * 0.88, 0.22, CELL_SIZE * 0.88)
	mm.mesh = quad
	mm.instance_count = 0

	_heatmap_multimesh = MultiMeshInstance3D.new()
	_heatmap_multimesh.name = "CorridorHeatmap"
	_heatmap_multimesh.multimesh = mm
	var mat: StandardMaterial3D = StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.vertex_color_use_as_albedo = true
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	_heatmap_multimesh.material_override = mat
	add_child(_heatmap_multimesh)


func _build_camera() -> void:
	camera = Camera3D.new()
	camera.name = "FreeFlyCamera"
	camera.fov = 60.0
	camera.far = 1800.0
	camera.position = Vector3(360.0, 210.0, 360.0)
	add_child(camera)
	camera.look_at(Vector3(195.0, 20.0, 195.0), Vector3.UP)
	var euler: Vector3 = camera.rotation
	_cam_pitch = euler.x
	_cam_yaw = euler.y
	camera.current = true


func _unhandled_input(event: InputEvent) -> void:
	if camera == null:
		return
	if event is InputEventMouseButton:
		var mb: InputEventMouseButton = event
		if mb.button_index == MOUSE_BUTTON_RIGHT:
			_looking = mb.pressed
		elif mb.button_index == MOUSE_BUTTON_WHEEL_UP and mb.pressed:
			camera.position += -camera.global_transform.basis.z * 18.0
		elif mb.button_index == MOUSE_BUTTON_WHEEL_DOWN and mb.pressed:
			camera.position += camera.global_transform.basis.z * 18.0
	elif event is InputEventMouseMotion and _looking:
		var mm: InputEventMouseMotion = event
		_cam_yaw -= mm.relative.x * 0.004
		_cam_pitch = clampf(_cam_pitch - mm.relative.y * 0.004, -1.45, 1.45)
		camera.rotation = Vector3(_cam_pitch, _cam_yaw, 0.0)


func _process(delta: float) -> void:
	if camera == null:
		return
	var move: Vector3 = Vector3.ZERO
	var basis: Basis = camera.global_transform.basis
	if Input.is_key_pressed(KEY_W) or Input.is_key_pressed(KEY_UP):
		move -= basis.z
	if Input.is_key_pressed(KEY_S) or Input.is_key_pressed(KEY_DOWN):
		move += basis.z
	if Input.is_key_pressed(KEY_A) or Input.is_key_pressed(KEY_LEFT):
		move -= basis.x
	if Input.is_key_pressed(KEY_D) or Input.is_key_pressed(KEY_RIGHT):
		move += basis.x
	if Input.is_key_pressed(KEY_E):
		move += Vector3.UP
	if Input.is_key_pressed(KEY_Q):
		move -= Vector3.UP
	if move.length_squared() > 0.0:
		var boost: float = 2.0 if Input.is_key_pressed(KEY_SHIFT) else 1.0
		camera.position += move.normalized() * _fly_speed * boost * delta
		camera.position.y = clampf(camera.position.y, 12.0, 520.0)


func update_corridor_heatmap(heatmap_entries: Array) -> void:
	if _heatmap_multimesh == null:
		return
	_heatmap_multimesh.visible = _heatmap_visible
	if not _heatmap_visible:
		return
	var mm: MultiMesh = _heatmap_multimesh.multimesh
	mm.instance_count = heatmap_entries.size()
	var max_hits: float = 1.0
	for entry_var: Variant in heatmap_entries:
		if entry_var is Dictionary:
			var entry_dict: Dictionary = entry_var
			max_hits = maxf(max_hits, float(entry_dict.get("hits", 1)))
	for i: int in range(heatmap_entries.size()):
		var entry_var: Variant = heatmap_entries[i]
		if not (entry_var is Dictionary):
			continue
		var entry: Dictionary = entry_var
		var x: float = float(entry.get("x", 0)) * CELL_SIZE
		var z: float = float(entry.get("z", 0)) * CELL_SIZE
		var intensity: float = clampf(float(entry.get("hits", 1)) / max_hits, 0.1, 1.0)
		mm.set_instance_transform(i, Transform3D(Basis(), Vector3(x, 0.3, z)))
		mm.set_instance_color(i, Color(0.22, 0.74, 0.97, 0.18 + intensity * 0.45))


func toggle_heatmap() -> bool:
	_heatmap_visible = not _heatmap_visible
	if _heatmap_multimesh != null:
		_heatmap_multimesh.visible = _heatmap_visible
	return _heatmap_visible
