extends MeshInstance3D
class_name TrajectoryRenderer

const CELL_SIZE: float = 10.0
const GRID_Y: int = 8

var _immediate_mesh: ImmediateMesh
var _line_material: StandardMaterial3D
var _storm_mesh_inst: MeshInstance3D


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
	var cyl := CylinderMesh.new()
	cyl.top_radius = 6.0 * CELL_SIZE
	cyl.bottom_radius = 6.0 * CELL_SIZE
	cyl.height = float(GRID_Y - 1) * CELL_SIZE
	_storm_mesh_inst.mesh = cyl

	var storm_mat := StandardMaterial3D.new()
	storm_mat.albedo_color = Color(0.98, 0.22, 0.28, 0.28)
	storm_mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	storm_mat.cull_mode = BaseMaterial3D.CULL_DISABLED
	storm_mat.emission_enabled = true
	storm_mat.emission = Color(0.95, 0.18, 0.25)
	storm_mat.emission_energy_multiplier = 0.75
	_storm_mesh_inst.material_override = storm_mat
	_storm_mesh_inst.visible = false
	add_child(_storm_mesh_inst)


func set_storm_zone(active: bool, center: Vector2i = Vector2i(20, 20), radius_cells: float = 6.0) -> void:
	if _storm_mesh_inst == null:
		return
	_storm_mesh_inst.visible = active
	if active:
		var cyl := _storm_mesh_inst.mesh as CylinderMesh
		if cyl != null:
			cyl.top_radius = radius_cells * CELL_SIZE
			cyl.bottom_radius = radius_cells * CELL_SIZE
		_storm_mesh_inst.position = Vector3(
			float(center.x) * CELL_SIZE,
			(float(GRID_Y - 1) * CELL_SIZE) * 0.5 + CELL_SIZE * 0.5,
			float(center.y) * CELL_SIZE
		)


func update_trajectories(routes: Dictionary, drones: Dictionary) -> void:
	if _immediate_mesh == null:
		return
	_immediate_mesh.clear_surfaces()

	var has_segments: bool = false
	for id in routes:
		var pts: Array = routes[id]
		if pts.size() < 2:
			continue

		if not has_segments:
			_immediate_mesh.surface_begin(Mesh.PRIMITIVE_LINES, _line_material)
			has_segments = true

		var line_color := Color(0.2, 0.92, 0.45)
		if drones.has(id):
			var drone_node: Node3D = drones[id]
			var prio: float = float(drone_node.mission_priority)
			var soc_val: float = float(drone_node.soc)
			if soc_val < 22.0 or bool(drone_node.is_charging_divert):
				line_color = Color(1.0, 0.55, 0.1)
			elif prio >= 9.5:
				line_color = Color(1.0, 0.22, 0.28)
			elif prio >= 3.5:
				line_color = Color(0.15, 0.85, 1.0)

		for i in range(pts.size() - 1):
			var p0: Array = pts[i]
			var p1: Array = pts[i + 1]
			var v0 := Vector3(float(int(p0[0])), float(int(p0[1])), float(int(p0[2]))) * CELL_SIZE
			var v1 := Vector3(float(int(p1[0])), float(int(p1[1])), float(int(p1[2]))) * CELL_SIZE
			_immediate_mesh.surface_set_color(line_color)
			_immediate_mesh.surface_add_vertex(v0)
			_immediate_mesh.surface_set_color(line_color)
			_immediate_mesh.surface_add_vertex(v1)

	if has_segments:
		_immediate_mesh.surface_end()
