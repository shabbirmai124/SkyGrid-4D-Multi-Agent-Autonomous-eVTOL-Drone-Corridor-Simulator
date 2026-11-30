extends Node3D
class_name CityGenerator

const GRID_X: int = 40
const GRID_Y: int = 8
const GRID_Z: int = 40
const CELL_SIZE: float = 10.0

const VERTIPORT_COORDS: Array[Vector3i] = [
	Vector3i(2, 1, 2),
	Vector3i(37, 1, 2),
	Vector3i(2, 1, 37),
	Vector3i(37, 1, 37),
]

var obstacle_voxels: Array = []
var blocked_columns: Dictionary = {}
var vertiports: Array = [
	{"id": "VP-NW", "name": "Northwest Hub", "pos": [2, 1, 2]},
	{"id": "VP-NE", "name": "Northeast Hub", "pos": [37, 1, 2]},
	{"id": "VP-SW", "name": "Southwest Hub", "pos": [2, 1, 37]},
	{"id": "VP-SE", "name": "Southeast Hub", "pos": [37, 1, 37]},
]

var camera: Camera3D
var _cam_yaw: float = 0.68
var _cam_pitch: float = -0.58
var _looking: bool = false
var _fly_speed: float = 120.0

var _buildings_multimesh: MultiMeshInstance3D
var _heatmap_multimesh: MultiMeshInstance3D
var _heatmap_visible: bool = true


func _ready() -> void:
	_build_lighting_and_environment()
	_build_ground()
	_build_city_multimesh()
	_build_vertiports()
	_build_heatmap_multimesh()
	_build_camera()


func get_obstacle_voxels() -> Array:
	return obstacle_voxels.duplicate(true)


func get_blocked_columns() -> Dictionary:
	return blocked_columns.duplicate()


func _build_lighting_and_environment() -> void:
	var env := Environment.new()
	env.background_mode = Environment.BG_SKY
	var sky := Sky.new()
	var sky_mat := ProceduralSkyMaterial.new()
	sky_mat.sky_top_color = Color(0.03, 0.05, 0.1)
	sky_mat.sky_horizon_color = Color(0.08, 0.12, 0.22)
	sky_mat.ground_bottom_color = Color(0.02, 0.03, 0.06)
	sky.sky_material = sky_mat
	env.sky = sky
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.55, 0.65, 0.85)
	env.ambient_light_energy = 0.6

	var world_env := WorldEnvironment.new()
	world_env.name = "WorldEnvironment"
	world_env.environment = env
	add_child(world_env)

	var sun := DirectionalLight3D.new()
	sun.name = "SunLight"
	sun.light_energy = 1.25
	sun.rotation = Vector3(deg_to_rad(-45.0), deg_to_rad(35.0), 0.0)
	sun.position = Vector3(0.0, 180.0, 0.0)
	add_child(sun)


func _build_ground() -> void:
	var ground := MeshInstance3D.new()
	ground.name = "CityGround"
	var plane := PlaneMesh.new()
	plane.size = Vector2(float(GRID_X) * CELL_SIZE, float(GRID_Z) * CELL_SIZE)
	ground.mesh = plane
	ground.position = Vector3(float(GRID_X - 1) * CELL_SIZE * 0.5, 0.0, float(GRID_Z - 1) * CELL_SIZE * 0.5)
	var mat := StandardMaterial3D.new()
	mat.albedo_color = Color(0.05, 0.08, 0.14)
	mat.roughness = 0.92
	ground.material_override = mat
	add_child(ground)


func _build_city_multimesh() -> void:
	var rng := RandomNumberGenerator.new()
	rng.seed = 42

	# 3x3 clearance zone around each Vertiport at all altitudes 0..7
	var protected: Dictionary = {}
	for vp in VERTIPORT_COORDS:
		for dx in range(-1, 2):
			for dz in range(-1, 2):
				protected[Vector2i(vp.x + dx, vp.z + dz)] = true

	var building_defs: Array = []
	obstacle_voxels.clear()
	blocked_columns.clear()

	for bx in range(1, GRID_X - 1, 3):
		for bz in range(1, GRID_Z - 1, 3):
			if (bx >= 18 and bx <= 21) or (bz >= 18 and bz <= 21):
				continue
			var w: int = 2 if (bx + 1 < GRID_X - 1 and rng.randf() < 0.45) else 1
			var d: int = 2 if (bz + 1 < GRID_Z - 1 and rng.randf() < 0.45) else 1
			var blocked_footprint: bool = false
			for ox in range(w):
				for oz in range(d):
					if protected.has(Vector2i(bx + ox, bz + oz)):
						blocked_footprint = true
			if blocked_footprint:
				continue

			var dist_center: float = Vector2(float(bx) - 19.5, float(bz) - 19.5).length()
			var h_layers: int = 2
			if dist_center < 10.0:
				h_layers = rng.randi_range(3, 5)
			elif dist_center < 16.0:
				h_layers = rng.randi_range(2, 4)
			else:
				h_layers = rng.randi_range(1, 3)

			building_defs.append({"x": bx, "z": bz, "w": w, "d": d, "h": h_layers})
			for ox in range(w):
				for oz in range(d):
					var col_key := Vector2i(bx + ox, bz + oz)
					blocked_columns[col_key] = true
					for cy in range(0, h_layers + 1):
						obstacle_voxels.append([int(bx + ox), int(cy), int(bz + oz)])

	var mm := MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.use_colors = true
	var box := BoxMesh.new()
	box.size = Vector3(1.0, 1.0, 1.0)
	mm.mesh = box
	mm.instance_count = building_defs.size()

	var idx: int = 0
	for b in building_defs:
		var bw: float = float(b["w"])
		var bd: float = float(b["d"])
		var bh: float = float(b["h"])
		var sx: float = bw * CELL_SIZE - 1.2
		var sz: float = bd * CELL_SIZE - 1.2
		var sy: float = bh * CELL_SIZE
		var cx: float = (float(b["x"]) + bw * 0.5 - 0.5) * CELL_SIZE
		var cz: float = (float(b["z"]) + bd * 0.5 - 0.5) * CELL_SIZE
		var xform := Transform3D(Basis().scaled(Vector3(sx, sy, sz)), Vector3(cx, sy * 0.5, cz))
		mm.set_instance_transform(idx, xform)
		var shade: float = 0.14 + bh * 0.045
		mm.set_instance_color(idx, Color(shade, shade + 0.04, shade + 0.11))
		idx += 1

	_buildings_multimesh = MultiMeshInstance3D.new()
	_buildings_multimesh.name = "CityBuildingsMultiMesh"
	_buildings_multimesh.multimesh = mm
	var mat := StandardMaterial3D.new()
	mat.vertex_color_use_as_albedo = true
	mat.roughness = 0.78
	_buildings_multimesh.material_override = mat
	add_child(_buildings_multimesh)


func _build_vertiports() -> void:
	for vp in vertiports:
		var p: Array = vp["pos"]
		var px: float = float(int(p[0])) * CELL_SIZE
		var py: float = float(int(p[1])) * CELL_SIZE
		var pz: float = float(int(p[2])) * CELL_SIZE

		var pad := MeshInstance3D.new()
		var cyl := CylinderMesh.new()
		cyl.top_radius = 6.5
		cyl.bottom_radius = 7.0
		cyl.height = 0.8
		pad.mesh = cyl
		pad.position = Vector3(px, py - 0.4, pz)
		var mat := StandardMaterial3D.new()
		mat.albedo_color = Color(0.15, 0.9, 0.55)
		mat.emission_enabled = true
		mat.emission = Color(0.12, 0.75, 0.45)
		mat.emission_energy_multiplier = 0.9
		pad.material_override = mat
		add_child(pad)

		var lbl := Label3D.new()
		lbl.text = "%s\nCHARGING HUB" % str(vp["id"])
		lbl.position = Vector3(px, py + 5.5, pz)
		lbl.billboard = BaseMaterial3D.BILLBOARD_ENABLED
		lbl.font_size = 44
		lbl.modulate = Color(0.45, 1.0, 0.78)
		add_child(lbl)


func _build_heatmap_multimesh() -> void:
	var mm := MultiMesh.new()
	mm.transform_format = MultiMesh.TRANSFORM_3D
	mm.use_colors = true
	var quad := BoxMesh.new()
	quad.size = Vector3(CELL_SIZE * 0.9, 0.25, CELL_SIZE * 0.9)
	mm.mesh = quad
	mm.instance_count = 0

	_heatmap_multimesh = MultiMeshInstance3D.new()
	_heatmap_multimesh.name = "CorridorHeatmap"
	_heatmap_multimesh.multimesh = mm
	var mat := StandardMaterial3D.new()
	mat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	mat.vertex_color_use_as_albedo = true
	mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	_heatmap_multimesh.material_override = mat
	add_child(_heatmap_multimesh)


func _build_camera() -> void:
	camera = Camera3D.new()
	camera.name = "FreeFlyCamera"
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
		var mb := event as InputEventMouseButton
		if mb.button_index == MOUSE_BUTTON_RIGHT:
			_looking = mb.pressed
		elif mb.button_index == MOUSE_BUTTON_WHEEL_UP and mb.pressed:
			camera.position += -camera.global_transform.basis.z * 18.0
		elif mb.button_index == MOUSE_BUTTON_WHEEL_DOWN and mb.pressed:
			camera.position -= -camera.global_transform.basis.z * 18.0
	elif event is InputEventMouseMotion and _looking:
		var mm := event as InputEventMouseMotion
		_cam_yaw -= mm.relative.x * 0.004
		_cam_pitch = clampf(_cam_pitch - mm.relative.y * 0.004, -1.45, 1.45)
		camera.rotation = Vector3(_cam_pitch, _cam_yaw, 0.0)


func _process(delta: float) -> void:
	if camera == null:
		return
	var move := Vector3.ZERO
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
		camera.position += move.normalized() * _fly_speed * delta
		camera.position.y = clampf(camera.position.y, 12.0, 520.0)


func update_corridor_heatmap(heatmap_entries: Array) -> void:
	_heatmap_multimesh.visible = _heatmap_visible
	if not _heatmap_visible:
		return
	var mm := _heatmap_multimesh.multimesh
	mm.instance_count = heatmap_entries.size()
	var max_hits: float = 1.0
	for entry in heatmap_entries:
		max_hits = maxf(max_hits, float(entry.get("hits", 1)))
	for i in range(heatmap_entries.size()):
		var entry: Dictionary = heatmap_entries[i]
		var x: float = float(entry["x"]) * CELL_SIZE
		var z: float = float(entry["z"]) * CELL_SIZE
		var intensity: float = clampf(float(entry["hits"]) / max_hits, 0.1, 1.0)
		mm.set_instance_transform(i, Transform3D(Basis(), Vector3(x, 0.3, z)))
		mm.set_instance_color(i, Color(0.22, 0.74, 0.97, 0.18 + intensity * 0.45))


func toggle_heatmap() -> bool:
	_heatmap_visible = not _heatmap_visible
	_heatmap_multimesh.visible = _heatmap_visible
	return _heatmap_visible
