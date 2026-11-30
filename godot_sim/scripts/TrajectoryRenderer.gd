class_name TrajectoryRenderer
extends MeshInstance3D

const CELL_SIZE: float = 10.0
const GRID_Y: int = 8

var _immediate_mesh: ImmediateMesh
var _line_material: StandardMaterial3D
var _storm_mesh_inst: MeshInstance3D
var _paths_visible: bool = true


func _ready() -> void:
	name = "TrajectoryRenderer"
	_immediate_mesh = ImmediateMesh.new()
	mesh = _immediate_mesh

	_line_material = StandardMaterial3D.new()
	_line_material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	_line_material.vertex_color_use_as_albedo = true
	material_override = _line_material

	_build_storm_cylinder()


func _build_storm_cylinder() -> void:
	_storm_mesh_inst = MeshInstance3D.new()
	_storm_mesh_inst.name = "StormCylinder"
	var cyl: CylinderMesh = CylinderMesh.new()
	cyl.top_radius = 6.0 * CELL_SIZE
	cyl.bottom_radius = 6.0 * CELL_SIZE
	cyl.height = float(GRID_Y - 1) * CELL_SIZE
	_storm_mesh_inst.mesh = cyl

	var storm_mat: StandardMaterial3D = StandardMaterial3D.new()
	storm_mat.albedo_color = Color(0.98, 0.20, 0.24, 0.26)
	storm_mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	storm_mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	storm_mat.emission_enabled = true
	storm_mat.emission = Color(0.95, 0.16, 0.22)
	storm_mat.emission_energy_multiplier = 0.85
	_storm_mesh_inst.material_override = storm_mat
	_storm_mesh_inst.position = Vector3(200.0, 35.0, 200.0)
	_storm_mesh_inst.visible = false
	add_child(_storm_mesh_inst)


func set_storm_zone(active: bool, center: Vector2i = Vector2i(20, 20), radius_cells: float = 6.0) -> void:
	if _storm_mesh_inst == null:
		return
	_storm_mesh_inst.visible = active
	if active:
		var cyl: CylinderMesh = _storm_mesh_inst.mesh as CylinderMesh
		if cyl != null:
			cyl.top_radius = radius_cells * CELL_SIZE
			cyl.bottom_radius = radius_cells * CELL_SIZE
		_storm_mesh_inst.position = Vector3(
			float(center.x) * CELL_SIZE,
			(float(GRID_Y - 1) * CELL_SIZE) * 0.5 + CELL_SIZE * 0.5,
			float(center.y) * CELL_SIZE
		)


func toggle_paths() -> bool:
	_paths_visible = not _paths_visible
	if not _paths_visible and _immediate_mesh != null:
		_immediate_mesh.clear_surfaces()
	return _paths_visible


func update_trajectories(routes: Dictionary, drones: Dictionary) -> void:
	if _immediate_mesh == null:
		return
	_immediate_mesh.clear_surfaces()
	if not _paths_visible:
		return

	var has_segments: bool = false
	for id_key: Variant in routes.keys():
		var pts_var: Variant = routes[id_key]
		if not (pts_var is Array):
			continue
		var pts: Array = pts_var
		if pts.size() < 2:
			continue

		if not has_segments:
			_immediate_mesh.surface_begin(Mesh.PRIMITIVE_LINES, _line_material)
			has_segments = true

		var line_color: Color = Color(0.22, 0.95, 0.48)
		if drones.has(id_key):
			var drone_var: Variant = drones[id_key]
			if drone_var is DroneController:
				var drone_node: DroneController = drone_var
				line_color = drone_node.get_role_color()

		for i: int in range(pts.size() - 1):
			var p0_var: Variant = pts[i]
			var p1_var: Variant = pts[i + 1]
			if not (p0_var is Array and p1_var is Array):
				continue
			var p0: Array = p0_var
			var p1: Array = p1_var
			if p0.size() < 3 or p1.size() < 3:
				continue
			var v0: Vector3 = Vector3(float(int(p0[0])), float(int(p0[1])), float(int(p0[2]))) * CELL_SIZE
			var v1: Vector3 = Vector3(float(int(p1[0])), float(int(p1[1])), float(int(p1[2]))) * CELL_SIZE
			_immediate_mesh.surface_set_color(line_color)
			_immediate_mesh.surface_add_vertex(v0)
			_immediate_mesh.surface_set_color(line_color)
			_immediate_mesh.surface_add_vertex(v1)

	if has_segments:
		_immediate_mesh.surface_end()
