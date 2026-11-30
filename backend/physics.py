"""Mathematical physics, battery discharge, and urgency bidding models."""

from __future__ import annotations

import math
from typing import Iterable, Optional, Tuple

from models import (
    ALTITUDE_PENALTY_ALPHA,
    CELL_SIZE_M,
    E_CAP_WH,
    K_CLIMB_W_PER_MPS,
    K_DRAG_W_PER_MPS2,
    K_HOVER_W_PER_KG,
    M_EMPTY_KG,
    MISSION_CARGO,
    MISSION_EXPRESS,
    MISSION_LABELS,
    MISSION_MEDICAL,
    MISSION_REPOSITION,
    P_AVIONICS_W,
    URGENCY_W1_BATTERY,
    URGENCY_W2_MISSION,
    URGENCY_W3_DELAY,
    Vertiport,
    Voxel,
)


def mission_label_for(priority: float) -> str:
    """Return human-readable mission class label for a numeric priority."""
    closest = min(MISSION_LABELS.keys(), key=lambda k: abs(k - priority))
    if abs(closest - priority) < 0.5:
        return MISSION_LABELS[closest]
    if priority >= MISSION_MEDICAL:
        return "Medical Organ"
    if priority >= MISSION_EXPRESS:
        return "Express Commercial"
    if priority >= MISSION_CARGO:
        return "Standard Cargo"
    return "Repositioning Empty"


def compute_power_draw_w(
    vel_mps: Tuple[float, float, float],
    payload_kg: float = 4.0,
) -> float:
    """Compute instantaneous eVTOL electrical power draw (Watts).

    P_total = P_avionics + k_hover*(m_empty + m_p) + k_climb*max(0, v_y) + k_drag*||v_xz||^2
    """
    vx, vy, vz = vel_mps
    horiz_speed_sq = vx * vx + vz * vz
    climb_speed = max(0.0, vy)
    total_mass = M_EMPTY_KG + max(0.0, payload_kg)
    return (
        P_AVIONICS_W
        + (K_HOVER_W_PER_KG * total_mass)
        + (K_CLIMB_W_PER_MPS * climb_speed)
        + (K_DRAG_W_PER_MPS2 * horiz_speed_sq)
    )


def compute_delta_soc(
    power_w: float,
    dt_sec: float,
    capacity_wh: float = E_CAP_WH,
) -> float:
    """Convert power draw (W) over dt_sec into SoC percentage change (negative drain)."""
    if dt_sec <= 0.0 or capacity_wh <= 0.0:
        return 0.0
    return -((power_w * dt_sec) / (3600.0 * capacity_wh)) * 100.0


def step_drone_battery(
    soc: float,
    vel_mps: Tuple[float, float, float],
    dt_sec: float,
    payload_kg: float = 4.0,
) -> Tuple[float, float]:
    """Update battery SoC after dt_sec at given velocity; return (new_soc, power_w)."""
    power_w = compute_power_draw_w(vel_mps, payload_kg)
    delta = compute_delta_soc(power_w, dt_sec)
    new_soc = max(0.0, min(100.0, soc + delta))
    return new_soc, power_w


def compute_urgency(
    soc: float,
    mission_priority: float,
    delay_sec: float = 0.0,
) -> float:
    """Compute Multi-Agent Utility Bidding Urgency Score U_i.

    U_i = w1 * ((100 - SoC_i) / 100)^2 + w2 * C_mission + w3 * (t_delayed / 60)
    """
    clamped_soc = max(0.0, min(100.0, soc))
    low_bat_factor = ((100.0 - clamped_soc) / 100.0) ** 2
    return (
        (URGENCY_W1_BATTERY * low_bat_factor)
        + (URGENCY_W2_MISSION * mission_priority)
        + (URGENCY_W3_DELAY * (max(0.0, delay_sec) / 60.0))
    )


def heuristic_distance(
    a: Voxel,
    b: Voxel,
    alpha: float = ALTITUDE_PENALTY_ALPHA,
    w_h: float = 1.0,
) -> float:
    """3D A* heuristic penalizing vertical climb: sqrt(dx^2 + (2.5 * dy)^2 + dz^2)."""
    dx = a[0] - b[0]
    dy = a[1] - b[1]
    dz = a[2] - b[2]
    return w_h * math.sqrt((dx * dx) + ((alpha * dy) ** 2) + (dz * dz))


def find_nearest_vertiport(
    pos: Voxel,
    vertiports: Iterable[Vertiport],
) -> Optional[Vertiport]:
    """Select the nearest charging-capable vertiport using altitude-weighted distance."""
    candidates = [vp for vp in vertiports if vp.is_charging_hub]
    if not candidates:
        candidates = list(vertiports)
    if not candidates:
        return None
    return min(candidates, key=lambda vp: heuristic_distance(pos, vp.pos))


def estimate_step_energy_wh(
    start: Voxel,
    end: Voxel,
    payload_kg: float = 4.0,
    dt_sec: float = 1.0,
) -> float:
    """Estimate energy consumed (Wh) transitioning between two adjacent voxels over dt_sec."""
    vx = ((end[0] - start[0]) * CELL_SIZE_M) / dt_sec
    vy = ((end[1] - start[1]) * CELL_SIZE_M) / dt_sec
    vz = ((end[2] - start[2]) * CELL_SIZE_M) / dt_sec
    power_w = compute_power_draw_w((vx, vy, vz), payload_kg)
    return (power_w * dt_sec) / 3600.0
