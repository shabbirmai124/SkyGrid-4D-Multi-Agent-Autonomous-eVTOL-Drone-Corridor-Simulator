from __future__ import annotations
"""Core data models and physical constants for the SkyGrid-4D eVTOL Simulator."""

from enum import Enum
from typing import Dict, List, Optional, Set, Tuple

from pydantic import BaseModel, Field

# Shared World Constants (SkyGrid-4D Section 2)
GRID_X: int = 40
GRID_Y: int = 8  # Layer 0 = ground, Layer 1 = vertiport pad, Layers 2..7 = flight corridors
GRID_Z: int = 40
CELL_SIZE: float = 10.0
CELL_SIZE_M: float = 10.0
DT_STEP_SEC: float = 1.0
MAX_EXPANSIONS: int = 1200

# Fixed Vertiport Charging Hubs [x, y, z]
VERTIPORT_PADS: Tuple[Tuple[int, int, int], ...] = (
    (2, 1, 2),
    (37, 1, 2),
    (2, 1, 37),
    (37, 1, 37),
)
VERTIPORT_COORDS: Tuple[Tuple[int, int, int], ...] = VERTIPORT_PADS
VERTIPORT_XZ: Set[Tuple[int, int]] = {(pad[0], pad[2]) for pad in VERTIPORT_PADS}

# Mission priority weights (C_mission)
MISSION_MEDICAL: float = 10.0
MISSION_EXPRESS: float = 4.0
MISSION_CARGO: float = 1.0
MISSION_REPOSITION: float = 0.2

MISSION_LABELS: Dict[float, str] = {
    MISSION_MEDICAL: "Medical Organ",
    MISSION_EXPRESS: "Express Commercial",
    MISSION_CARGO: "Standard Cargo",
    MISSION_REPOSITION: "Repositioning Empty",
}

# Realistic eVTOL battery & aerodynamic constants
M_EMPTY_KG: float = 15.0
P_AVIONICS_W: float = 80.0
K_HOVER_W_PER_KG: float = 120.0
K_CLIMB_W_PER_MPS: float = 250.0
K_DRAG_W_PER_MPS2: float = 1.8
E_CAP_WH: float = 1500.0
LOW_SOC_THRESHOLD: float = 24.0
RECHARGE_TARGET_SOC: float = 98.0
RECHARGE_RATE_SOC_PER_SEC: float = 30.0

# Multi-agent urgency bidding weights
URGENCY_W1_BATTERY: float = 15.0
URGENCY_W2_MISSION: float = 1.0
URGENCY_W3_DELAY: float = 0.5
CLOSE_TIE_THRESHOLD: float = 2.5
MANHATTAN_CONFLICT_RANGE: int = 5

# A* heuristic vertical climb penalty
ALTITUDE_PENALTY_ALPHA: float = 2.5

Voxel = Tuple[int, int, int]  # (x, y_alt, z)


class DroneStatus(str, Enum):
    EN_ROUTE = "EN_ROUTE"
    HOLDING = "HOLDING"
    DIVERTING_CHARGE = "DIVERTING_CHARGE"
    CHARGING = "CHARGING"


class Vertiport(BaseModel):
    id: str
    name: str
    pos: Voxel
    is_charging_hub: bool = True
    occupant_id: Optional[str] = None


class StormZone(BaseModel):
    id: str = "STORM-ACTIVE"
    center_x: int
    center_z: int
    radius_cells: float = 6.0
    min_y: int = 1
    max_y: int = GRID_Y - 1
    label: str = "Severe Storm Cell"


class DroneState(BaseModel):
    id: str
    pos: Voxel
    goal: Voxel
    soc: float = Field(default=95.0, ge=0.0, le=100.0)
    mission_priority: float = MISSION_CARGO
    delay_sec: float = 0.0
    payload_kg: float = 4.0
    status: DroneStatus = DroneStatus.EN_ROUTE
    vel_mps: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    power_w: float = 0.0
    mission_label: str = "Standard Cargo"
    target_vertiport_id: Optional[str] = None
    deliveries_completed: int = 0
    urgency: float = 0.0


class ContentionCandidate(BaseModel):
    drone_a_id: str
    drone_b_id: str
    voxel: Voxel
    urgency_a: float
    urgency_b: float
    reason: str
    drones_snapshot: List[DroneState]


class NegotiationDecision(BaseModel):
    winner_id: str
    yielding_id: str
    agreed_action: str
    credit_transfer: float
    radio_transcript: str
    source: str = "deterministic_fallback"
    tick: int = 0
    reason: str = ""
    urgency_gap: float = 0.0
