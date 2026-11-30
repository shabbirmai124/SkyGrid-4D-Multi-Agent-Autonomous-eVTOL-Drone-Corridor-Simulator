from __future__ import annotations
"""Tests for battery physics, urgency bidding, 4D A* reservations, and collision-free simulation."""

import math

from airspace_grid import AirspaceCoordinator
from models import (
    DroneState,
    DroneStatus,
    LOW_SOC_THRESHOLD,
    MISSION_CARGO,
    MISSION_MEDICAL,
)
from physics import (
    compute_delta_soc,
    compute_power_draw_w,
    compute_urgency,
    heuristic_distance,
)
from sim_engine import BuiltinFleetSimulator


def test_battery_power_and_soc_formula() -> None:
    # Hover with 4.0 kg payload: 80 + 120*(15+4) = 2360 W
    hover_w = compute_power_draw_w((0.0, 0.0, 0.0), payload_kg=4.0)
    assert math.isclose(hover_w, 2360.0, rel_tol=1e-6)

    # Climb 2 m/s + cruise 10 m/s: 2360 + 250*2 + 1.8*(10^2) = 3040 W
    climb_w = compute_power_draw_w((10.0, 2.0, 0.0), payload_kg=4.0)
    assert math.isclose(climb_w, 3040.0, rel_tol=1e-6)

    # Descent ignores negative v_y in max(0, v_y)
    descend_w = compute_power_draw_w((0.0, -3.0, 0.0), payload_kg=4.0)
    assert math.isclose(descend_w, 2360.0, rel_tol=1e-6)

    # ΔSoC over 1 second at 1500 Wh
    dsoc = compute_delta_soc(3040.0, dt_sec=1.0, capacity_wh=1500.0)
    expected = -((3040.0 * 1.0) / (3600.0 * 1500.0)) * 100.0
    assert math.isclose(dsoc, expected, rel_tol=1e-6)


def test_urgency_bidding_weights() -> None:
    # Medical full battery: 15*(0)^2 + 10.0 + 0 = 10.0
    u_med = compute_urgency(soc=100.0, mission_priority=MISSION_MEDICAL, delay_sec=0.0)
    assert math.isclose(u_med, 10.0, rel_tol=1e-6)

    # Critically low battery cargo (SoC 10%): 15*(0.9)^2 + 1.0 = 12.15 + 1.0 = 13.15 > Medical 10.0
    u_low_cargo = compute_urgency(soc=10.0, mission_priority=MISSION_CARGO, delay_sec=0.0)
    assert u_low_cargo > u_med
    assert math.isclose(u_low_cargo, 13.15, rel_tol=1e-6)


def test_4d_astar_avoids_obstacles_and_storms() -> None:
    coord = AirspaceCoordinator(seed=42)
    # Verify exact 5x5 clearance zone around all 4 Vertiports at altitudes 0..7
    for vx, _, vz in ((2, 1, 2), (37, 1, 2), (2, 1, 37), (37, 1, 37)):
        for dx in range(-2, 3):
            for dz in range(-2, 3):
                for y in range(0, 8):
                    assert (vx + dx, y, vz + dz) not in coord.static_obstacles

    # Verify road avenues (x % 5 == 0 or z % 5 == 0) remain clear of buildings
    for ox, _, oz in coord.static_obstacles:
        assert ox % 5 != 0 and oz % 5 != 0

    # Place storm blocking central corridor at (20, y, 20)
    coord.set_storm_zone(center_x=20, center_z=20, radius=6.0, active=True)
    assert len(coord.storm_obstacles) == 791  # 113 horizontal cells * 7 altitude layers (1..7)

    path = coord.plan_4d_path("EV-TEST", start=(13, 3, 20), goal=(27, 3, 20), start_t=1, max_path_len=40)
    assert path[0] == (13, 3, 20)
    assert len(path) <= 6
    for pt in path[1:]:
        assert not coord.is_blocked(*pt)
        if pt[1] == 1:
            assert (pt[0], pt[2]) in {(2, 2), (37, 2), (2, 37), (37, 37)} or pt in ((13, 3, 20), (27, 3, 20))


def test_storm_escape_allows_trapped_drone_to_exit() -> None:
    coord = AirspaceCoordinator(seed=42)
    coord.obstacles.clear()
    coord.set_storm_zone(center_x=20, center_z=20, radius=4.0, active=True)

    # Drone trapped inside storm cylinder at (20, 3, 20) aiming for (30, 3, 20)
    path = coord.plan_4d_path("EV-TRAP", start=(20, 3, 20), goal=(30, 3, 20), start_t=1, max_path_len=10)
    assert path[0] == (20, 3, 20)
    assert path[1][0] > 20  # Moves directly outward toward clear air


def test_altitude_penalty_heuristic() -> None:
    # Vertical difference of 2 layers should weigh more than horizontal difference of 2 cells
    h_horiz = heuristic_distance((10, 3, 10), (12, 3, 10))
    h_vert = heuristic_distance((10, 3, 10), (10, 5, 10))
    assert h_vert > h_horiz


def test_max_expansions_cap_and_prune_old_reservations() -> None:
    coord = AirspaceCoordinator(seed=42)
    coord.obstacles.clear()
    # Surrounded unreachable goal triggers MAX_EXPANSIONS cap without hanging and returns best_partial_path
    for x in range(28, 33):
        for y in range(1, 8):
            for z in range(28, 33):
                if (x, y, z) != (30, 3, 30):
                    coord.obstacles.add((x, y, z))

    path = coord.plan_4d_path("EV-CAP", start=(5, 3, 5), goal=(30, 3, 30), start_t=10, max_expansions=120)
    assert path[0] == (5, 3, 5)
    assert 2 <= len(path) <= 6

    # Truly boxed-in agent falls back cleanly to hover [start, start]
    for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
        coord.obstacles.add((10 + dx, 4 + dy, 10 + dz))
    boxed_path = coord.plan_4d_path("EV-BOX", start=(10, 4, 10), goal=(25, 4, 25), start_t=10, max_expansions=50)
    assert 2 <= len(boxed_path) <= 6
    assert all(pt == (10, 4, 10) for pt in boxed_path)

    coord.reservations[(1, 2, 3, 4)] = "OLD-AGENT"
    coord.reservations[(1, 2, 3, 12)] = "NEW-AGENT"
    pruned = coord.prune_old_reservations(current_tick=10)
    assert pruned >= 1
    assert (1, 2, 3, 4) not in coord.reservations
    assert (1, 2, 3, 12) in coord.reservations


def test_head_on_corridor_no_vertex_or_swap_collision() -> None:
    coord = AirspaceCoordinator(seed=42)
    coord.obstacles.clear()
    for x in range(17, 24):
        for y in range(1, 8):
            for z in range(18, 23):
                if not (y == 3 and z == 20) and not (x == 20 and y == 4 and z == 20):
                    coord.obstacles.add((x, y, z))

    d_med = DroneState(
        id="EV-MED",
        pos=(18, 3, 20),
        goal=(22, 3, 20),
        soc=95.0,
        mission_priority=MISSION_MEDICAL,
    )
    d_cargo = DroneState(
        id="EV-CARGO",
        pos=(19, 3, 20),
        goal=(17, 3, 20),
        soc=95.0,
        mission_priority=MISSION_CARGO,
    )

    routes, _, _ = coord.plan_tick([d_med, d_cargo], sim_tick=1)
    next_med = routes["EV-MED"][1]
    next_cargo = routes["EV-CARGO"][1]

    # Hard safety constraints: no same-voxel occupation and no swap
    assert next_med != next_cargo
    assert not (next_med == d_cargo.pos and next_cargo == d_med.pos)


def test_multi_tick_fleet_stress_zero_collisions_and_low_soc_diversion() -> None:
    coord = AirspaceCoordinator(seed=42)
    sim = BuiltinFleetSimulator(coord, seed=7)
    sim.spawn_fleet(18)
    sim.dispatch_medical_emergency()
    sim.spawn_storm(center_x=20, center_z=20, radius_cells=6.0)
    diverted_id = sim.drain_random_drone_battery(target_soc=19.0)
    assert diverted_id is not None
    assert sim.drones[diverted_id].status in (DroneStatus.DIVERTING_CHARGE, DroneStatus.CHARGING)
    assert sim.drones[diverted_id].soc < LOW_SOC_THRESHOLD

    # Run 120 substeps (30 full 4D replan ticks) and assert zero collisions at every step
    for _ in range(120):
        sim.step(0.25)
        positions = [d.pos for d in sim.drones.values()]
        assert len(positions) == len(set(positions)), f"Collision detected in positions: {positions}"
        for d in sim.drones.values():
            if d.status != DroneStatus.CHARGING:
                assert 0 <= d.pos[0] < 40 and 1 <= d.pos[1] < 8 and 0 <= d.pos[2] < 40
