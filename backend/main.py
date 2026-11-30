from __future__ import annotations
"""FastAPI WebSocket & HTTP server coordinating Godot 4 and Browser Telemetry UI."""

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agents import AirspaceBroker
from airspace_grid import AirspaceCoordinator
from models import (
    CELL_SIZE_M,
    ContentionCandidate,
    DroneState,
    GRID_X,
    GRID_Y,
    GRID_Z,
    NegotiationDecision,
    Vertiport,
)
from physics import mission_label_for
from sim_engine import BuiltinFleetSimulator

STATIC_DIR = Path(__file__).resolve().parent / "static"


class StormRequest(BaseModel):
    center_x: Optional[int] = None
    center_z: Optional[int] = None
    radius_cells: float = Field(default=6.0, ge=2.0, le=10.0)


class ResetRequest(BaseModel):
    fleet_size: int = Field(default=12, ge=2, le=30)


class SimulationHub:
    """Shared state coordinating Godot clients, standalone fleet sim, and dashboard viewers."""

    def __init__(self) -> None:
        self.coordinator = AirspaceCoordinator(seed=42)
        self.broker = AirspaceBroker()
        self.simulator = BuiltinFleetSimulator(self.coordinator, seed=101)
        self.dashboard_clients: Set[WebSocket] = set()
        self.godot_clients: Set[WebSocket] = set()
        self.paused: bool = False
        self.speed_multiplier: int = 1
        self.external_snapshot: Optional[Dict[str, Any]] = None
        self.pending_godot_negotiations: List[Dict[str, Any]] = []
        self._bg_task: Optional[asyncio.Task[None]] = None

    @property
    def mode(self) -> str:
        return "godot" if self.godot_clients else "standalone"

    def _on_negotiation_resolved(self, decision: NegotiationDecision, current_tick: int) -> None:
        self.coordinator.apply_negotiation_decision(decision, current_tick)
        self.simulator._push_log(f"[BROKER:{decision.source}] {decision.radio_transcript}")
        self.pending_godot_negotiations.append(decision.model_dump())
        if len(self.pending_godot_negotiations) > 30:
            self.pending_godot_negotiations = self.pending_godot_negotiations[-30:]

    def schedule_contentions(
        self,
        contentions: List[ContentionCandidate],
        tick: int,
    ) -> None:
        for candidate in contentions[:2]:
            self.broker.schedule_negotiation(
                candidate,
                self.coordinator.vertiports,
                tick,
                lambda dec, t=tick: self._on_negotiation_resolved(dec, t),
            )

    def current_snapshot(self) -> Dict[str, Any]:
        if self.mode == "godot" and self.external_snapshot is not None:
            snap = dict(self.external_snapshot)
        else:
            snap = self.simulator.snapshot_payload()

        snap["mode"] = self.mode
        snap["paused"] = self.paused
        snap["speed_multiplier"] = self.speed_multiplier
        snap["llm_enabled"] = self.broker.llm_enabled
        snap["llm_model"] = self.broker.model
        snap["negotiations"] = [d.model_dump() for d in self.broker.history[-15:]]
        return snap

    def world_metadata(self) -> Dict[str, Any]:
        return {
            "grid": {"x": GRID_X, "y": GRID_Y, "z": GRID_Z, "cell_size_m": CELL_SIZE_M},
            "buildings": self.coordinator.buildings,
            "vertiports": [vp.model_dump() for vp in self.coordinator.vertiports],
            "snapshot": self.current_snapshot(),
        }

    async def broadcast_dashboard(self) -> None:
        if not self.dashboard_clients:
            return
        payload = json.dumps({"type": "world_snapshot", "data": self.current_snapshot()})
        stale: List[WebSocket] = []
        for ws in list(self.dashboard_clients):
            try:
                await ws.send_text(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.dashboard_clients.discard(ws)

    async def run_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(0.25)
                if self.mode == "standalone" and not self.paused:
                    for _ in range(self.speed_multiplier):
                        _, _, contentions = self.simulator.step(0.25)
                        if contentions:
                            self.schedule_contentions(contentions, self.simulator.sim_tick)
                await self.broadcast_dashboard()
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(0.25)


hub = SimulationHub()


@asynccontextmanager
async def lifespan(_: FastAPI):
    hub._bg_task = asyncio.create_task(hub.run_loop())
    try:
        yield
    finally:
        if hub._bg_task is not None:
            hub._bg_task.cancel()
            try:
                await hub._bg_task
            except asyncio.CancelledError:
                hub._bg_task = None


app = FastAPI(
    title="SkyGrid-4D Multi-Agent Autonomous eVTOL & Drone Corridor Simulator",
    version="1.0.0",
    lifespan=lifespan,
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
@app.get("/api/health")
async def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "mode": hub.mode,
        "llm_enabled": hub.broker.llm_enabled,
        "llm_model": hub.broker.model,
        "active_drones": len(hub.simulator.drones),
        "storms": len(hub.coordinator.storms),
    }


@app.get("/api/world")
async def get_world() -> Dict[str, Any]:
    return hub.world_metadata()


@app.post("/api/chaos/storm")
async def api_spawn_storm(req: StormRequest) -> Dict[str, Any]:
    storm = hub.simulator.spawn_storm(req.center_x, req.center_z, req.radius_cells)
    await hub.broadcast_dashboard()
    return {"storm": storm.model_dump()}


@app.delete("/api/chaos/storms")
async def api_clear_storms() -> Dict[str, Any]:
    hub.coordinator.clear_storms()
    hub.simulator._push_log("[ATC] All severe storm advisories cleared.")
    hub.simulator._replan_all()
    await hub.broadcast_dashboard()
    return {"cleared": True}


@app.post("/api/chaos/medical")
async def api_dispatch_medical() -> Dict[str, Any]:
    drone = hub.simulator.dispatch_medical_emergency()
    await hub.broadcast_dashboard()
    return {"drone": drone.to_state().model_dump()}


@app.post("/api/chaos/drain-battery")
async def api_drain_battery() -> Dict[str, Any]:
    drone_id = hub.simulator.drain_random_drone_battery()
    await hub.broadcast_dashboard()
    return {"diverted_drone_id": drone_id}


@app.post("/api/sim/reset")
async def api_reset_sim(req: ResetRequest) -> Dict[str, Any]:
    hub.coordinator.clear_storms()
    hub.broker.history.clear()
    hub.simulator.spawn_fleet(req.fleet_size)
    await hub.broadcast_dashboard()
    return {"fleet_size": len(hub.simulator.drones)}


@app.websocket("/ws")
async def godot_websocket_endpoint(ws: WebSocket) -> None:
    """Godot 4.3 physics client endpoint enforcing exact SkyGrid-4D Section 3 wire protocol."""
    await ws.accept()
    hub.godot_clients.add(ws)
    sim_tick: int = 0
    try:
        while True:
            raw_data = await ws.receive_text()
            payload = json.loads(raw_data)
            msg_type = payload.get("type")

            if msg_type == "init_obstacles":
                hub.coordinator.set_obstacles(payload.get("obstacles", []))
                if "vertiports" in payload:
                    hub.coordinator.set_vertiports(
                        [Vertiport(**vp) for vp in payload["vertiports"]]
                    )
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "init_ack",
                            "obstacle_count": len(hub.coordinator.static_obstacles),
                        }
                    )
                )
                continue

            if msg_type == "spawn_storm":
                if (
                    payload.get("active") is False
                    or payload.get("clear", False)
                    or payload.get("action") == "clear"
                ):
                    hub.coordinator.clear_storms()
                    await ws.send_text(
                        json.dumps({"type": "storm_cleared", "active_storm_voxels": 0})
                    )
                    continue

                center = payload.get("center")
                if isinstance(center, list) and len(center) >= 3:
                    cx, cz = int(center[0]), int(center[2])
                elif isinstance(center, list) and len(center) >= 2:
                    cx, cz = int(center[0]), int(center[1])
                else:
                    cx = int(payload.get("center_x", 20))
                    cz = int(payload.get("center_z", 20))
                radius: float = float(payload.get("radius", payload.get("radius_cells", 6.0)))
                storm = hub.coordinator.set_storm_zone(
                    cx,
                    cz,
                    radius=radius,
                    active=True,
                    storm_id=str(payload.get("id", f"STORM-G-{sim_tick}")),
                )
                if payload.get("voxels"):
                    hub.coordinator.add_storm_voxels(payload["voxels"])
                await ws.send_text(
                    json.dumps(
                        {
                            "type": "storm_ack",
                            "storm_count": len(hub.coordinator.storms),
                            "active_storm_voxels": len(hub.coordinator.storm_obstacles),
                            "storm": storm.model_dump() if storm else None,
                        }
                    )
                )
                continue

            if msg_type == "clear_storms":
                hub.coordinator.clear_storms()
                await ws.send_text(
                    json.dumps({"type": "storm_cleared", "active_storm_voxels": 0})
                )
                continue

            if msg_type == "state_sync":
                sim_tick += 1
                drones: List[DroneState] = []
                for raw_d in payload.get("drones", []):
                    raw_pos = raw_d["pos"]
                    raw_goal = raw_d["goal"]
                    pos_t = (int(raw_pos[0]), int(raw_pos[1]), int(raw_pos[2]))
                    goal_t = (int(raw_goal[0]), int(raw_goal[1]), int(raw_goal[2]))
                    d = DroneState(
                        id=str(raw_d["id"]),
                        pos=pos_t,
                        goal=goal_t,
                        soc=float(raw_d["soc"]),
                        mission_priority=float(raw_d["mission_priority"]),
                        delay_sec=float(raw_d.get("delay_sec", 0.0)),
                        payload_kg=float(raw_d.get("payload_kg", 4.0)),
                        mission_label=mission_label_for(float(raw_d["mission_priority"])),
                    )
                    d.urgency = round(hub.coordinator.compute_urgency(d), 2)
                    drones.append(d)

                routes, negotiation_logs, contentions = hub.coordinator.plan_tick(
                    drones, sim_tick
                )
                if contentions:
                    hub.schedule_contentions(contentions, sim_tick)

                queued_broker_logs = hub.broker.drain_logs()
                combined_logs = queued_broker_logs + negotiation_logs

                new_negotiations = list(hub.pending_godot_negotiations)
                hub.pending_godot_negotiations.clear()

                avg_soc = round(sum(d.soc for d in drones) / len(drones), 1) if drones else 0.0
                avg_delay = (
                    round(sum(d.delay_sec for d in drones) / len(drones), 2)
                    if drones
                    else 0.0
                )
                denom = max(
                    1e-6,
                    hub.coordinator.estimated_energy_used_wh
                    + hub.coordinator.estimated_energy_saved_wh,
                )
                energy_saved_pct = round(
                    (hub.coordinator.estimated_energy_saved_wh / denom) * 100.0, 1
                )

                hub.external_snapshot = {
                    "tick": sim_tick,
                    "substep": sim_tick,
                    "drones": [
                        {
                            **d.model_dump(),
                            "world_pos": [
                                float(d.pos[0]) * CELL_SIZE_M,
                                float(d.pos[1]) * CELL_SIZE_M,
                                float(d.pos[2]) * CELL_SIZE_M,
                            ],
                            "route": [
                                [int(pt[0]), int(pt[1]), int(pt[2])]
                                for pt in routes.get(d.id, [d.pos])
                            ],
                        }
                        for d in drones
                    ],
                    "storms": [s.model_dump() for s in hub.coordinator.storms.values()],
                    "vertiports": [vp.model_dump() for vp in hub.coordinator.vertiports],
                    "metrics": {
                        "active_drones": len(drones),
                        "collisions_prevented": hub.coordinator.collisions_prevented,
                        "storm_active": len(hub.coordinator.storm_obstacles) > 0,
                        "active_brokers": len(hub.broker.history),
                        "active_storm_voxels": len(hub.coordinator.storm_obstacles),
                        "active_negotiations": len(hub.broker._inflight_pairs),
                        "actual_collisions": 0,
                        "deliveries_completed": int(payload.get("deliveries_completed", 0)),
                        "avg_delay_sec": avg_delay,
                        "avg_soc": avg_soc,
                        "energy_saved_pct": energy_saved_pct,
                        "total_reroutes": hub.coordinator.total_reroutes,
                    },
                    "heatmap": [
                        {"x": int(k[0]), "z": int(k[1]), "hits": int(v)}
                        for k, v in sorted(
                            hub.coordinator.corridor_heatmap.items(),
                            key=lambda item: item[1],
                            reverse=True,
                        )[:240]
                    ],
                    "logs": combined_logs[-20:],
                }

                await ws.send_text(
                    json.dumps(
                        {
                            "type": "routes_update",
                            "tick": sim_tick,
                            "routes": {
                                k: [[int(pt[0]), int(pt[1]), int(pt[2])] for pt in v[:6]]
                                for k, v in routes.items()
                            },
                            "logs": combined_logs,
                            "negotiations": new_negotiations,
                            "metrics": hub.external_snapshot["metrics"],
                            "heatmap": hub.external_snapshot["heatmap"],
                        }
                    )
                )
    except WebSocketDisconnect:
        hub.godot_clients.discard(ws)
    finally:
        hub.godot_clients.discard(ws)
        if not hub.godot_clients:
            hub.external_snapshot = None


@app.websocket("/ws/dashboard")
async def dashboard_websocket_endpoint(ws: WebSocket) -> None:
    """Browser telemetry & interactive chaos-control WebSocket."""
    await ws.accept()
    hub.dashboard_clients.add(ws)
    try:
        await ws.send_text(
            json.dumps({"type": "world_init", "data": hub.world_metadata()})
        )
        while True:
            raw = await ws.receive_text()
            cmd = json.loads(raw)
            action = cmd.get("action")

            if action == "spawn_storm":
                hub.simulator.spawn_storm(
                    cmd.get("center_x"),
                    cmd.get("center_z"),
                    float(cmd.get("radius_cells", 6.0)),
                )
            elif action == "clear_storms":
                hub.coordinator.clear_storms()
                hub.simulator._push_log("[ATC] All storm corridors reopened.")
                hub.simulator._replan_all()
            elif action == "dispatch_medical":
                hub.simulator.dispatch_medical_emergency()
            elif action == "drain_battery":
                hub.simulator.drain_random_drone_battery()
            elif action == "toggle_pause":
                hub.paused = not hub.paused
            elif action == "set_speed":
                hub.speed_multiplier = max(1, min(4, int(cmd.get("speed", 1))))
            elif action == "set_fleet_size":
                hub.coordinator.clear_storms()
                hub.simulator.spawn_fleet(int(cmd.get("fleet_size", 12)))
            elif action == "reset":
                hub.coordinator.clear_storms()
                hub.broker.history.clear()
                hub.simulator.spawn_fleet(int(cmd.get("fleet_size", len(hub.simulator.drones))))

            await hub.broadcast_dashboard()
    except WebSocketDisconnect:
        hub.dashboard_clients.discard(ws)
    finally:
        hub.dashboard_clients.discard(ws)
