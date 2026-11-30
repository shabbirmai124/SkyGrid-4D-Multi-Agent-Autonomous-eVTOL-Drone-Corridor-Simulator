"""Built-in asynchronous fleet simulator engine for browser preview & headless testing."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from airspace_grid import AirspaceCoordinator
from models import (
    CELL_SIZE_M,
    DroneState,
    DroneStatus,
    GRID_X,
    GRID_Y,
    GRID_Z,
    LOW_SOC_THRESHOLD,
    MISSION_CARGO,
    MISSION_EXPRESS,
    MISSION_MEDICAL,
    MISSION_REPOSITION,
    RECHARGE_RATE_SOC_PER_SEC,
    RECHARGE_TARGET_SOC,
    StormZone,
    Voxel,
)
from physics import (
    compute_urgency,
    find_nearest_vertiport,
    mission_label_for,
    step_drone_battery,
)

CRUISE_SPEED_MPS: float = 10.0  # 1 voxel (10m) per 1.0s step


@dataclass
class SimulatedDrone:
    id: str
    pos: Voxel
    goal: Voxel
    world_pos: Tuple[float, float, float]
    target_voxel: Voxel
    soc: float
    mission_priority: float
    payload_kg: float
    status: DroneStatus = DroneStatus.EN_ROUTE
    delay_sec: float = 0.0
    vel_mps: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    power_w: float = 0.0
    target_vertiport_id: Optional[str] = None
    deliveries_completed: int = 0
    route: List[Voxel] = field(default_factory=list)

    def to_state(self) -> DroneState:
        return DroneState(
            id=self.id,
            pos=self.pos,
            goal=self.goal,
            soc=round(self.soc, 2),
            mission_priority=self.mission_priority,
            delay_sec=round(self.delay_sec, 2),
            payload_kg=self.payload_kg,
            status=self.status,
            vel_mps=tuple(round(v, 2) for v in self.vel_mps),
            power_w=round(self.power_w, 1),
            mission_label=mission_label_for(self.mission_priority),
            target_vertiport_id=self.target_vertiport_id,
            deliveries_completed=self.deliveries_completed,
            urgency=round(compute_urgency(self.soc, self.mission_priority, self.delay_sec), 2),
        )


class BuiltinFleetSimulator:
    """Self-contained 4 Hz fleet physics & mission loop using AirspaceCoordinator."""

    def __init__(self, coordinator: AirspaceCoordinator, seed: int = 101) -> None:
        self.coordinator = coordinator
        self.rng = random.Random(seed)
        self.drones: Dict[str, SimulatedDrone] = {}
        self.sim_tick: int = 0
        self.substep_count: int = 0
        self.total_deliveries: int = 0
        self.total_delay_samples: List[float] = []
        self.recent_logs: List[str] = []
        self.storm_counter: int = 0
        self.medical_counter: int = 0
        self.spawn_fleet(12)

    def _random_free_voxel(
        self,
        occupied: Optional[set[Voxel]] = None,
        min_y: int = 2,
        max_y: int = 5,
    ) -> Voxel:
        occupied = occupied or set()
        for _ in range(500):
            x = self.rng.randint(1, GRID_X - 2)
            y = self.rng.randint(min_y, max_y)
            z = self.rng.randint(1, GRID_Z - 2)
            cand = (x, y, z)
            if cand not in occupied and not self.coordinator.is_blocked(*cand):
                return cand
        # Fallback to an unobstructed high altitude voxel
        for y in range(GRID_Y - 1, 1, -1):
            for x in range(1, GRID_X - 1):
                for z in range(1, GRID_Z - 1):
                    cand = (x, y, z)
                    if cand not in occupied and not self.coordinator.is_blocked(*cand):
                        return cand
        return (20, 6, 20)

    def _pick_delivery_goal(self, current_pos: Voxel) -> Tuple[Voxel, Optional[str]]:
        occupied_goals = {d.goal for d in self.drones.values()} | {d.pos for d in self.drones.values()}
        if self.coordinator.vertiports and self.rng.random() < 0.55:
            free_vps = [
                vp
                for vp in self.coordinator.vertiports
                if vp.pos != current_pos
                and vp.pos not in occupied_goals
                and not self.coordinator.is_blocked(*vp.pos)
            ]
            if free_vps:
                vp = self.rng.choice(free_vps)
                return vp.pos, vp.id
        return self._random_free_voxel(occupied=occupied_goals, min_y=2, max_y=5), None

    def spawn_fleet(self, count: int = 12) -> None:
        """Reset and spawn a mixed-priority eVTOL fleet."""
        count = max(2, min(30, count))
        self.drones.clear()
        self.sim_tick = 0
        self.substep_count = 0
        self.total_deliveries = 0
        self.total_delay_samples.clear()
        self.recent_logs.clear()
        self.coordinator.collisions_prevented = 0
        self.coordinator.total_reroutes = 0
        self.coordinator.corridor_heatmap.clear()
        self.coordinator.estimated_energy_saved_wh = 0.0
        self.coordinator.estimated_energy_used_wh = 0.0
        self.coordinator.broker_directives.clear()

        occupied: set[Voxel] = set()
        for i in range(count):
            pos = self._random_free_voxel(occupied=occupied, min_y=2, max_y=5)
            occupied.add(pos)
            goal, vp_id = self._pick_delivery_goal(pos)
            if i == 0:
                prio, payload, soc = MISSION_MEDICAL, 2.5, 92.0
            elif i < max(2, count // 3):
                prio, payload, soc = MISSION_EXPRESS, 3.5, self.rng.uniform(55.0, 96.0)
            elif i == count - 1:
                # Start one cargo drone near low-SoC threshold to showcase charging diversion
                prio, payload, soc = MISSION_CARGO, 5.0, 22.8
            elif i % 5 == 4:
                prio, payload, soc = MISSION_REPOSITION, 0.0, self.rng.uniform(45.0, 88.0)
            else:
                prio, payload, soc = MISSION_CARGO, 4.5, self.rng.uniform(42.0, 96.0)

            drone_id = f"EV-{i:02d}"
            self.drones[drone_id] = SimulatedDrone(
                id=drone_id,
                pos=pos,
                goal=goal,
                world_pos=(pos[0] * CELL_SIZE_M, pos[1] * CELL_SIZE_M, pos[2] * CELL_SIZE_M),
                target_voxel=pos,
                soc=soc,
                mission_priority=prio,
                payload_kg=payload,
                target_vertiport_id=vp_id,
                route=[pos],
            )
        self._replan_all()

    def dispatch_medical_emergency(
        self,
        start_pos: Optional[Voxel] = None,
        goal_pos: Optional[Voxel] = None,
    ) -> SimulatedDrone:
        """Spawn or dispatch a Priority-10 Medical Organ Transport eVTOL."""
        self.medical_counter += 1
        occupied = {d.pos for d in self.drones.values()}
        if start_pos is None or self.coordinator.is_blocked(*start_pos) or start_pos in occupied:
            if self.coordinator.vertiports:
                vp_start = self.coordinator.vertiports[0]
                start_pos = vp_start.pos if vp_start.pos not in occupied else self._random_free_voxel(occupied)
            else:
                start_pos = self._random_free_voxel(occupied)

        if goal_pos is None or goal_pos == start_pos or self.coordinator.is_blocked(*goal_pos):
            if len(self.coordinator.vertiports) >= 4:
                goal_pos = self.coordinator.vertiports[-1].pos
            else:
                goal_pos = self._random_free_voxel(min_y=3, max_y=5)

        drone_id = f"MED-{self.medical_counter:02d}"
        d = SimulatedDrone(
            id=drone_id,
            pos=start_pos,
            goal=goal_pos,
            world_pos=(
                start_pos[0] * CELL_SIZE_M,
                start_pos[1] * CELL_SIZE_M,
                start_pos[2] * CELL_SIZE_M,
            ),
            target_voxel=start_pos,
            soc=98.0,
            mission_priority=MISSION_MEDICAL,
            payload_kg=2.0,
            target_vertiport_id="VP-SE",
            route=[start_pos],
        )
        self.drones[drone_id] = d
        self._push_log(f"[{drone_id}] DISPATCHED Priority-10 Medical Organ Flight {start_pos} -> {goal_pos}.")
        self._replan_all()
        return d

    def spawn_storm(
        self,
        center_x: Optional[int] = None,
        center_z: Optional[int] = None,
        radius_cells: float = 5.5,
    ) -> StormZone:
        """Spawn a No-Fly Storm Cylinder and immediately replan affected corridors."""
        self.storm_counter += 1
        cx = center_x if center_x is not None else self.rng.randint(12, 28)
        cz = center_z if center_z is not None else self.rng.randint(12, 28)
        cx = max(2, min(GRID_X - 3, cx))
        cz = max(2, min(GRID_Z - 3, cz))
        storm = StormZone(
            id=f"STORM-{self.storm_counter:02d}",
            center_x=cx,
            center_z=cz,
            radius_cells=max(2.0, min(10.0, radius_cells)),
        )
        self.coordinator.add_storm(storm)
        # Relocate goals inside the storm so agents aren't trapped targeting blocked cells
        for d in self.drones.values():
            if self.coordinator.is_blocked(*d.goal):
                d.goal, d.target_vertiport_id = self._pick_delivery_goal(d.pos)
        self._push_log(
            f"[ATC] Severe Storm {storm.id} active at ({cx}, {cz}) radius {storm.radius_cells} cells."
        )
        self._replan_all()
        return storm

    def drain_random_drone_battery(self, target_soc: float = 19.5) -> Optional[str]:
        """Chaos control: trigger low-SoC emergency charging diversion on an active cargo drone."""
        candidates = [
            d
            for d in self.drones.values()
            if d.status in (DroneStatus.EN_ROUTE, DroneStatus.HOLDING) and d.soc > LOW_SOC_THRESHOLD
        ]
        if not candidates:
            return None
        chosen = min(candidates, key=lambda d: d.mission_priority)
        chosen.soc = target_soc
        self._check_low_battery_diversion(chosen)
        self._replan_all()
        return chosen.id

    def _push_log(self, line: str) -> None:
        self.recent_logs.append(line)
        if len(self.recent_logs) > 60:
            self.recent_logs = self.recent_logs[-60:]

    def _check_low_battery_diversion(self, d: SimulatedDrone) -> None:
        if d.soc < LOW_SOC_THRESHOLD and d.status not in (
            DroneStatus.DIVERTING_CHARGE,
            DroneStatus.CHARGING,
        ):
            vp = find_nearest_vertiport(d.pos, self.coordinator.vertiports)
            if vp is not None:
                d.status = DroneStatus.DIVERTING_CHARGE
                d.goal = vp.pos
                d.target_vertiport_id = vp.id
                self._push_log(
                    f"[{d.id}] Low SoC ({d.soc:.1f}% < {LOW_SOC_THRESHOLD}%) -> diverting to {vp.id}."
                )

    def _replan_all(self):
        self.sim_tick += 1
        states = [d.to_state() for d in self.drones.values()]
        routes, logs, contentions = self.coordinator.plan_tick(states, self.sim_tick)
        for d_id, path in routes.items():
            d = self.drones.get(d_id)
            if d is None:
                continue
            d.route = path
            if len(path) > 1:
                d.target_voxel = path[1]
            else:
                d.target_voxel = d.pos
            if d.status not in (DroneStatus.DIVERTING_CHARGE, DroneStatus.CHARGING):
                if d.target_voxel == d.pos and d.pos != d.goal:
                    d.status = DroneStatus.HOLDING
                else:
                    d.status = DroneStatus.EN_ROUTE
        for line in logs:
            self._push_log(line)
        return routes, logs, contentions

    def step(self, dt_sec: float = 0.25):
        """Advance continuous physics by dt_sec; replan every 1.0s (4 substeps at 4 Hz)."""
        self.substep_count += 1
        for d in self.drones.values():
            if d.status == DroneStatus.CHARGING:
                d.vel_mps = (0.0, 0.0, 0.0)
                d.power_w = 0.0
                d.soc = min(100.0, d.soc + RECHARGE_RATE_SOC_PER_SEC * dt_sec)
                if d.soc >= RECHARGE_TARGET_SOC:
                    d.status = DroneStatus.EN_ROUTE
                    d.goal, d.target_vertiport_id = self._pick_delivery_goal(d.pos)
                    self._push_log(
                        f"[{d.id}] Recharged to {d.soc:.1f}% at {d.pos}; resuming mission."
                    )
                continue

            tx = d.target_voxel[0] * CELL_SIZE_M
            ty = d.target_voxel[1] * CELL_SIZE_M
            tz = d.target_voxel[2] * CELL_SIZE_M
            wx, wy, wz = d.world_pos
            dx, dy, dz = tx - wx, ty - wy, tz - wz
            dist = math.sqrt(dx * dx + dy * dy + dz * dz)
            max_move = CRUISE_SPEED_MPS * dt_sec

            if dist <= max_move or dist < 1e-6:
                new_wx, new_wy, new_wz = tx, ty, tz
                d.pos = d.target_voxel
                vel = (dx / max(dt_sec, 1e-4), dy / max(dt_sec, 1e-4), dz / max(dt_sec, 1e-4))
            else:
                scale = max_move / dist
                new_wx = wx + dx * scale
                new_wy = wy + dy * scale
                new_wz = wz + dz * scale
                vel = (dx * scale / dt_sec, dy * scale / dt_sec, dz * scale / dt_sec)

            d.world_pos = (new_wx, new_wy, new_wz)
            d.vel_mps = vel
            d.soc, d.power_w = step_drone_battery(d.soc, vel, dt_sec, d.payload_kg)

            if d.status == DroneStatus.HOLDING:
                d.delay_sec += dt_sec

            self._check_low_battery_diversion(d)

            # Check goal arrival
            if d.pos == d.goal:
                if d.status == DroneStatus.DIVERTING_CHARGE:
                    d.status = DroneStatus.CHARGING
                    d.vel_mps = (0.0, 0.0, 0.0)
                    d.power_w = 0.0
                    self._push_log(f"[{d.id}] Docked at {d.target_vertiport_id or 'Pad'} for recharge.")
                else:
                    d.deliveries_completed += 1
                    self.total_deliveries += 1
                    self.total_delay_samples.append(d.delay_sec)
                    if len(self.total_delay_samples) > 200:
                        self.total_delay_samples = self.total_delay_samples[-200:]
                    d.delay_sec = 0.0
                    if d.id.startswith("MED-"):
                        # Medical emergency completed; reassign as express return or new delivery
                        d.mission_priority = MISSION_EXPRESS
                        self._push_log(f"[{d.id}] Medical payload delivered at {d.pos}!")
                    d.goal, d.target_vertiport_id = self._pick_delivery_goal(d.pos)

        if self.substep_count % 4 == 0:
            return self._replan_all()
        return {}, [], []

    def snapshot_payload(self) -> Dict[str, object]:
        """Build complete telemetry snapshot for WebSocket / REST dashboard clients."""
        drone_states = [d.to_state() for d in self.drones.values()]
        avg_soc = (
            round(sum(d.soc for d in drone_states) / len(drone_states), 1)
            if drone_states
            else 0.0
        )
        avg_delay = (
            round(sum(self.total_delay_samples) / len(self.total_delay_samples), 2)
            if self.total_delay_samples
            else round(
                sum(d.delay_sec for d in drone_states) / max(1, len(drone_states)),
                2,
            )
        )
        denom = max(1e-6, self.coordinator.estimated_energy_used_wh + self.coordinator.estimated_energy_saved_wh)
        energy_saved_pct = round((self.coordinator.estimated_energy_saved_wh / denom) * 100.0, 1)

        return {
            "tick": self.sim_tick,
            "substep": self.substep_count,
            "drones": [
                {
                    **d.model_dump(),
                    "world_pos": [round(v, 2) for v in self.drones[d.id].world_pos],
                    "route": [list(pt) for pt in self.drones[d.id].route],
                }
                for d in drone_states
            ],
            "storms": [s.model_dump() for s in self.coordinator.storms.values()],
            "vertiports": [vp.model_dump() for vp in self.coordinator.vertiports],
            "metrics": {
                "active_drones": len(drone_states),
                "collisions_prevented": self.coordinator.collisions_prevented,
                "actual_collisions": 0,
                "deliveries_completed": self.total_deliveries,
                "avg_delay_sec": avg_delay,
                "avg_soc": avg_soc,
                "energy_saved_pct": energy_saved_pct,
                "total_reroutes": self.coordinator.total_reroutes,
            },
            "heatmap": [
                {"x": k[0], "z": k[1], "hits": v}
                for k, v in sorted(
                    self.coordinator.corridor_heatmap.items(),
                    key=lambda item: item[1],
                    reverse=True,
                )[:240]
            ],
            "logs": list(self.recent_logs[-20:]),
        }
