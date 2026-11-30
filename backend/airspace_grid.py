from __future__ import annotations
"""4D Space-Time A* pathfinder, reservation table, and SkyGrid-4D airspace model."""

import heapq
import math
import random
from typing import Dict, List, Optional, Set, Tuple

from models import (
    ALTITUDE_PENALTY_ALPHA,
    CLOSE_TIE_THRESHOLD,
    ContentionCandidate,
    DroneState,
    DroneStatus,
    GRID_X,
    GRID_Y,
    GRID_Z,
    MANHATTAN_CONFLICT_RANGE,
    MAX_EXPANSIONS,
    MISSION_MEDICAL,
    NegotiationDecision,
    StormZone,
    VERTIPORT_PADS,
    VERTIPORT_XZ,
    Vertiport,
    Voxel,
)
from physics import (
    compute_urgency,
    estimate_step_energy_wh,
    heuristic_distance,
)

# Allowed space-time moves (Section 4.2)
MOVES: Tuple[Voxel, ...] = (
    (1, 0, 0),
    (-1, 0, 0),
    (0, 0, 1),
    (0, 0, -1),
    (0, 1, 0),
    (0, -1, 0),
    (0, 0, 0),
)


def generate_default_city_layout(
    seed: int = 42,
) -> Tuple[Set[Voxel], List[Vertiport], List[Dict[str, int]]]:
    """Generate deterministic 40x40 city layout matching CityGenerator.gd.

    Enforces:
    - Exact 5x5 horizontal clearance (abs(x - px) <= 2 and abs(z - pz) <= 2)
      around (2,2), (37,2), (2,37), and (37,37) at all altitudes 0..7.
    - Open road avenues along every x % 5 == 0 and z % 5 == 0.
    """
    rng = random.Random(seed)
    vertiport_specs = [
        ("VP-NW", "Northwest Hub", VERTIPORT_PADS[0]),
        ("VP-NE", "Northeast Hub", VERTIPORT_PADS[1]),
        ("VP-SW", "Southwest Hub", VERTIPORT_PADS[2]),
        ("VP-SE", "Southeast Hub", VERTIPORT_PADS[3]),
    ]
    vertiports = [
        Vertiport(id=vid, name=name, pos=pos, is_charging_hub=True)
        for vid, name, pos in vertiport_specs
    ]

    # Exact 5x5 clearance zone around (2,2), (37,2), (2,37), (37,37)
    protected_xz: Set[Tuple[int, int]] = set()
    for pad in VERTIPORT_PADS:
        px: int = pad[0]
        pz: int = pad[2]
        for dx in range(-2, 3):
            for dz in range(-2, 3):
                protected_xz.add((px + dx, pz + dz))

    static_obstacles: Set[Voxel] = set()
    buildings: List[Dict[str, int]] = []

    for bx in range(1, GRID_X - 1):
        if bx % 5 == 0:
            continue
        for bz in range(1, GRID_Z - 1):
            if bz % 5 == 0:
                continue
            # Place buildings on sub-block corners inside each 4x4 city block between avenues
            if (bx % 5) not in (1, 3) or (bz % 5) not in (1, 3):
                continue

            can_w2: bool = (bx + 1 < GRID_X - 1) and ((bx + 1) % 5 != 0)
            can_d2: bool = (bz + 1 < GRID_Z - 1) and ((bz + 1) % 5 != 0)
            width: int = 2 if (can_w2 and rng.random() < 0.55) else 1
            depth: int = 2 if (can_d2 and rng.random() < 0.55) else 1

            footprint_cells: List[Tuple[int, int]] = [
                (bx + ox, bz + oz)
                for ox in range(width)
                for oz in range(depth)
            ]
            if any(
                (cell in protected_xz) or (cell[0] % 5 == 0) or (cell[1] % 5 == 0)
                for cell in footprint_cells
            ):
                continue

            dist_center: float = math.hypot(float(bx) - 19.5, float(bz) - 19.5)
            if dist_center < 10.0:
                height_layers: int = rng.randint(3, 5)
            elif dist_center < 16.0:
                height_layers = rng.randint(2, 4)
            else:
                height_layers = rng.randint(1, 3)

            buildings.append(
                {
                    "x": bx,
                    "z": bz,
                    "w": width,
                    "d": depth,
                    "h": height_layers,
                }
            )
            for cell in footprint_cells:
                cx: int = cell[0]
                cz: int = cell[1]
                for cy in range(0, height_layers + 1):
                    static_obstacles.add((cx, cy, cz))

    return static_obstacles, vertiports, buildings


class AirspaceCoordinator:
    """Manages 4D space-time reservations, static/storm obstacles, and contention detection."""

    def __init__(self, seed: int = 42) -> None:
        static_obstacles, vertiports, buildings = generate_default_city_layout(seed=seed)
        self.static_obstacles: Set[Voxel] = static_obstacles
        self.storm_obstacles: Set[Voxel] = set()
        self.vertiports: List[Vertiport] = vertiports
        self.buildings: List[Dict[str, int]] = buildings
        self.storms: Dict[str, StormZone] = {}

        # Reservation table: (x, y, z, time_step) -> agent_id
        self.reservations: Dict[Tuple[int, int, int, int], str] = {}

        # Broker directives: yielding_id -> (preferred_direction, winner_id, expiry_tick)
        self.broker_directives: Dict[str, Tuple[str, str, int]] = {}

        # Telemetry metrics
        self.collisions_prevented: int = 0
        self.total_reroutes: int = 0
        self.corridor_heatmap: Dict[Tuple[int, int], int] = {}
        self.estimated_energy_saved_wh: float = 0.0
        self.estimated_energy_used_wh: float = 0.0

    @property
    def obstacles(self) -> Set[Voxel]:
        return self.static_obstacles

    @obstacles.setter
    def obstacles(self, value: Set[Voxel]) -> None:
        self.static_obstacles = value

    def set_obstacles(self, obstacle_voxels: List[List[int]] | Set[Voxel]) -> None:
        """Replace static city obstacle voxels from Godot init_obstacles."""
        self.static_obstacles = {
            (int(v[0]), int(v[1]), int(v[2])) for v in obstacle_voxels
        }

    def set_vertiports(self, vertiports: List[Vertiport]) -> None:
        self.vertiports = vertiports

    def set_storm_zone(
        self,
        center_x: int,
        center_z: int,
        radius: float = 6.0,
        active: bool = True,
        storm_id: str = "STORM-ACTIVE",
    ) -> Optional[StormZone]:
        """Populate or clear cylindrical storm_obstacles across y in range(1, 8)."""
        if not active:
            self.clear_storms()
            return None

        storm = StormZone(
            id=storm_id,
            center_x=int(center_x),
            center_z=int(center_z),
            radius_cells=float(radius),
        )
        self.storms[storm_id] = storm
        r_sq: float = float(radius) * float(radius)
        for x in range(GRID_X):
            dx: float = float(x - center_x)
            dx_sq: float = dx * dx
            if dx_sq > r_sq:
                continue
            for z in range(GRID_Z):
                dz: float = float(z - center_z)
                if (dx_sq + (dz * dz)) <= r_sq:
                    for y in range(1, GRID_Y):
                        self.storm_obstacles.add((x, y, z))
        return storm

    def add_storm(self, storm: StormZone) -> StormZone:
        self.set_storm_zone(
            storm.center_x,
            storm.center_z,
            storm.radius_cells,
            active=True,
            storm_id=storm.id,
        )
        return storm

    def add_storm_voxels(self, voxels: List[List[int]] | Set[Voxel]) -> None:
        for v in voxels:
            self.storm_obstacles.add((int(v[0]), int(v[1]), int(v[2])))

    def clear_storms(self) -> None:
        self.storms.clear()
        self.storm_obstacles.clear()

    def prune_old_reservations(self, current_tick: int) -> int:
        """Delete all reservation keys where time_step < current_tick."""
        before: int = len(self.reservations)
        self.reservations = {
            k: v for k, v in self.reservations.items() if k[3] >= current_tick
        }
        return before - len(self.reservations)

    def clear_agent_future_reservations(self, agent_id: str, min_tick: int) -> None:
        """Delete existing future reservations owned by agent_id at or after min_tick."""
        self.reservations = {
            k: v
            for k, v in self.reservations.items()
            if not (v == agent_id and k[3] >= min_tick)
        }

    def is_in_storm(self, x: int, y: int, z: int) -> bool:
        return (x, y, z) in self.storm_obstacles

    def is_blocked(self, x: int, y: int, z: int) -> bool:
        if not (0 <= x < GRID_X and 1 <= y < GRID_Y and 0 <= z < GRID_Z):
            return True
        if (x, y, z) in self.static_obstacles or (x, y, z) in self.storm_obstacles:
            return True
        return False

    def is_valid_step_target(
        self,
        nx: int,
        ny: int,
        nz: int,
        curr: Voxel,
        start: Voxel,
        goal: Voxel,
    ) -> bool:
        """Enforce bounds, layer-1 protection, static obstacles, and storm escape rule."""
        if not (0 <= nx < GRID_X and 1 <= ny < GRID_Y and 0 <= nz < GRID_Z):
            return False

        if ny == 1:
            near_start: bool = (abs(nx - start[0]) + abs(nz - start[2])) <= 1
            near_goal: bool = (abs(nx - goal[0]) + abs(nz - goal[2])) <= 1
            near_pad: bool = any(
                (abs(nx - pad_xz[0]) + abs(nz - pad_xz[1])) <= 1
                for pad_xz in VERTIPORT_XZ
            )
            if not (near_start or near_goal or near_pad):
                return False

        nxt: Voxel = (nx, ny, nz)
        if nxt in self.static_obstacles:
            return False

        # Obstacle escape rule: block storm_obstacles UNLESS curr is ALREADY inside storm_obstacles
        if nxt in self.storm_obstacles and curr not in self.storm_obstacles:
            return False

        return True

    def apply_negotiation_decision(
        self,
        decision: NegotiationDecision,
        current_tick: int,
        duration_ticks: int = 8,
    ) -> None:
        self.broker_directives[decision.yielding_id] = (
            decision.agreed_action,
            decision.winner_id,
            current_tick + duration_ticks,
        )

    def compute_urgency(self, d: DroneState) -> float:
        clamped_soc: float = max(0.0, min(100.0, float(d.soc)))
        return (
            15.0 * (((100.0 - clamped_soc) / 100.0) ** 2)
            + float(d.mission_priority)
            + 0.5 * (max(0.0, float(d.delay_sec)) / 60.0)
        )

    def _effective_sort_key(self, d: DroneState) -> Tuple[float, str]:
        urg: float = self.compute_urgency(d)
        if d.id in self.broker_directives:
            urg -= 2.0
        return (urg, d.id)

    def _step_cost(
        self,
        agent_id: str,
        curr: Voxel,
        nxt: Voxel,
        goal: Voxel,
    ) -> float:
        mx: int = nxt[0] - curr[0]
        my: int = nxt[1] - curr[1]
        mz: int = nxt[2] - curr[2]
        if mx == 0 and my == 0 and mz == 0:
            base: float = 0.2 if curr == goal else 1.20
        elif my > 0:
            base = 1.45
        elif my < 0:
            base = 1.05
        else:
            base = 1.0

        directive = self.broker_directives.get(agent_id)
        if directive is not None:
            action: str = directive[0]
            if action == "reroute_altitude_up" and my > 0:
                base *= 0.75
            elif action == "reroute_altitude_down" and my < 0:
                base *= 0.75
            elif action == "hold_sector" and mx == 0 and my == 0 and mz == 0:
                base *= 0.5
        return base

    def _check_reservation_conflict(
        self,
        agent_id: str,
        curr: Voxel,
        nxt: Voxel,
        t: int,
    ) -> bool:
        """Verify vertex and head-on edge-swap exclusion; increment collisions_prevented if blocked."""
        nt: int = t + 1
        occ_next = self.reservations.get((nxt[0], nxt[1], nxt[2], nt))
        if occ_next is not None and occ_next != agent_id:
            self.collisions_prevented += 1
            return False

        occ_dest_now = self.reservations.get((nxt[0], nxt[1], nxt[2], t))
        occ_curr_next = self.reservations.get((curr[0], curr[1], curr[2], nt))
        if (
            occ_dest_now is not None
            and occ_dest_now != agent_id
            and occ_dest_now == occ_curr_next
        ):
            self.collisions_prevented += 1
            return False

        return True

    def plan_4d_path(
        self,
        agent_id: str,
        start: Voxel,
        goal: Voxel,
        start_t: int,
        max_path_len: int = 10,
        alpha: float = ALTITUDE_PENALTY_ALPHA,
        clear_existing: bool = True,
        max_expansions: int = MAX_EXPANSIONS,
    ) -> List[Voxel]:
        """Plan collision-free 4D trajectory over (x, y, z, t) capped at MAX_EXPANSIONS."""
        start_v: Voxel = (int(start[0]), int(start[1]), int(start[2]))
        goal_v: Voxel = (int(goal[0]), int(goal[1]), int(goal[2]))

        if clear_existing:
            self.clear_agent_future_reservations(agent_id, start_t)
        else:
            self.clear_agent_future_reservations(agent_id, start_t + 1)

        if start_v == goal_v:
            if self._check_reservation_conflict(agent_id, start_v, start_v, start_t):
                self.reservations[(start_v[0], start_v[1], start_v[2], start_t)] = agent_id
                self.reservations[(start_v[0], start_v[1], start_v[2], start_t + 1)] = agent_id
            return [start_v, start_v]

        tie_id: int = 0
        start_h: float = heuristic_distance(start_v, goal_v, alpha=alpha)
        open_heap: List[Tuple[float, float, int, Voxel, int, List[Voxel]]] = [
            (start_h, 0.0, tie_id, start_v, start_t, [start_v])
        ]
        best_g: Dict[Tuple[Voxel, int], float] = {(start_v, start_t): 0.0}
        expansions: int = 0

        best_partial_h: float = start_h
        best_partial_path: Optional[List[Voxel]] = None

        while open_heap and expansions < max_expansions:
            _, g_score, _, curr_pos, curr_t, path = heapq.heappop(open_heap)
            expansions += 1

            h_curr: float = heuristic_distance(curr_pos, goal_v, alpha=alpha)
            if len(path) > 1 and h_curr < best_partial_h:
                best_partial_h = h_curr
                best_partial_path = path

            if curr_pos == goal_v or len(path) >= max_path_len:
                selected: List[Voxel] = path[:6]
                self._commit_path(agent_id, selected, start_t)
                return selected

            if g_score > best_g.get((curr_pos, curr_t), float("inf")) + 1e-6:
                continue

            nt: int = curr_t + 1
            for move in MOVES:
                nx: int = curr_pos[0] + move[0]
                ny: int = curr_pos[1] + move[1]
                nz: int = curr_pos[2] + move[2]
                nxt: Voxel = (nx, ny, nz)

                if not self.is_valid_step_target(nx, ny, nz, curr_pos, start_v, goal_v):
                    continue

                if not self._check_reservation_conflict(agent_id, curr_pos, nxt, curr_t):
                    continue

                ng: float = g_score + self._step_cost(agent_id, curr_pos, nxt, goal_v)
                state_key: Tuple[Voxel, int] = (nxt, nt)
                if ng < best_g.get(state_key, float("inf")):
                    best_g[state_key] = ng
                    tie_id += 1
                    nf: float = ng + heuristic_distance(nxt, goal_v, alpha=alpha)
                    heapq.heappush(open_heap, (nf, ng, tie_id, nxt, nt, path + [nxt]))

        if best_partial_path is not None:
            selected_partial: List[Voxel] = best_partial_path[:6]
            self._commit_path(agent_id, selected_partial, start_t)
            return selected_partial

        # Safe hover fallback if boxed in or expansions exhausted with no closer voxel
        if self._check_reservation_conflict(agent_id, start_v, start_v, start_t):
            self.reservations[(start_v[0], start_v[1], start_v[2], start_t)] = agent_id
            self.reservations[(start_v[0], start_v[1], start_v[2], start_t + 1)] = agent_id
            return [start_v, start_v]

        for move in ((0, 1, 0), (0, -1, 0), (1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1)):
            nxt = (start_v[0] + move[0], start_v[1] + move[1], start_v[2] + move[2])
            if self.is_valid_step_target(
                nxt[0], nxt[1], nxt[2], start_v, start_v, goal_v
            ) and self._check_reservation_conflict(agent_id, start_v, nxt, start_t):
                fallback: List[Voxel] = [start_v, nxt]
                self._commit_path(agent_id, fallback, start_t)
                return fallback

        return [start_v, start_v]

    def _commit_path(self, agent_id: str, path: List[Voxel], start_t: int) -> None:
        for idx, pt in enumerate(path):
            self.reservations[(int(pt[0]), int(pt[1]), int(pt[2]), start_t + idx)] = agent_id

    def plan_tick(
        self,
        drones: List[DroneState],
        sim_tick: int,
        max_path_len: int = 10,
    ) -> Tuple[Dict[str, List[Voxel]], List[str], List[ContentionCandidate]]:
        """Plan all drones for sim_tick in descending urgency order."""
        self.broker_directives = {
            k: v for k, v in self.broker_directives.items() if v[2] >= sim_tick
        }
        self.prune_old_reservations(sim_tick)

        # Reset active horizon reservations and seed current positions at sim_tick
        self.reservations.clear()
        for d in drones:
            self.reservations[(int(d.pos[0]), int(d.pos[1]), int(d.pos[2]), sim_tick)] = d.id

        sorted_drones: List[DroneState] = sorted(
            drones, key=self._effective_sort_key, reverse=True
        )
        urgencies: Dict[str, float] = {d.id: self.compute_urgency(d) for d in drones}

        routes: Dict[str, List[Voxel]] = {}
        logs: List[str] = []
        contentions: List[ContentionCandidate] = []

        # Broker trigger: 3D Manhattan distance <= 5 and (close tie or medical corridor)
        for i in range(len(sorted_drones)):
            d_a = sorted_drones[i]
            for j in range(i + 1, len(sorted_drones)):
                d_b = sorted_drones[j]
                manhattan: int = (
                    abs(d_a.pos[0] - d_b.pos[0])
                    + abs(d_a.pos[1] - d_b.pos[1])
                    + abs(d_a.pos[2] - d_b.pos[2])
                )
                urg_gap: float = abs(urgencies[d_a.id] - urgencies[d_b.id])
                has_medical: bool = (
                    d_a.mission_priority >= MISSION_MEDICAL
                    or d_b.mission_priority >= MISSION_MEDICAL
                )
                if manhattan <= MANHATTAN_CONFLICT_RANGE and (
                    urg_gap <= CLOSE_TIE_THRESHOLD or has_medical
                ):
                    contentions.append(
                        ContentionCandidate(
                            drone_a_id=d_a.id,
                            drone_b_id=d_b.id,
                            voxel=d_a.pos,
                            urgency_a=round(urgencies[d_a.id], 2),
                            urgency_b=round(urgencies[d_b.id], 2),
                            reason="medical_corridor_priority" if has_medical else "close_urgency_tie",
                            drones_snapshot=[d_a, d_b],
                        )
                    )

        for d in sorted_drones:
            urg: float = round(urgencies[d.id], 2)
            if d.status == DroneStatus.CHARGING:
                for dt in range(1, 10):
                    self.reservations[(int(d.pos[0]), int(d.pos[1]), int(d.pos[2]), sim_tick + dt)] = d.id
                routes[d.id] = [d.pos, d.pos]
                continue

            path: List[Voxel] = self.plan_4d_path(
                d.id,
                d.pos,
                d.goal,
                sim_tick,
                max_path_len=max_path_len,
                clear_existing=False,
                max_expansions=MAX_EXPANSIONS,
            )
            routes[d.id] = path[:6]

            chosen_next: Voxel = path[1] if len(path) > 1 else d.pos
            heat_key: Tuple[int, int] = (chosen_next[0], chosen_next[2])
            self.corridor_heatmap[heat_key] = self.corridor_heatmap.get(heat_key, 0) + 1

            actual_e: float = estimate_step_energy_wh(d.pos, chosen_next, d.payload_kg)
            self.estimated_energy_used_wh += actual_e
            if chosen_next[1] == d.pos[1] and d.pos[1] != d.goal[1]:
                self.estimated_energy_saved_wh += 0.35 * actual_e

            if len(path) > 1 and chosen_next == d.pos and d.pos != d.goal:
                self.total_reroutes += 1
                logs.append(
                    f"[{d.id}] Holding at {d.pos} (Urgency {urg}) - yielding corridor."
                )

        return routes, logs, contentions
