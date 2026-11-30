# SkyGrid-4D — Multi-Agent Autonomous eVTOL & Drone Corridor Simulator

A decoupled **4D Space-Time Urban Air Mobility (UAM) Simulator** combining a **Python 3.11+ FastAPI Multi-Agent Coordinator** with a **Godot 4.3+ (`gl_compatibility`) 3D Frontend** and an out-of-the-box **Browser Mission Control Preview UI** over WebSockets.

![SkyGrid-4D 3D Urban Air Corridor Overview](docs/images/02_city_3d_corridor_overview.jpg)

---

## Table of Contents

1. [System Architecture & Decoupled 4 Hz Loop](#1-system-architecture--decoupled-4-hz-loop)
2. [WebSocket Wire Protocol](#2-websocket-wire-protocol)
3. [Discrete 40×40×8 Voxel Space & Vertiport Clearance](#3-discrete-40408-voxel-space--vertiport-clearance)
4. [4D Space-Time A* Pathfinder & Safety Constraints](#4-4d-space-time-a-pathfinder--safety-constraints)
5. [Realistic eVTOL Power & Battery Discharge Physics](#5-realistic-evtol-power--battery-discharge-physics)
6. [Multi-Agent Urgency Utility Bidding](#6-multi-agent-urgency-utility-bidding)
7. [Async LLM Airspace Broker (Gemini 2.5 Flash + Fallback)](#7-async-llm-airspace-broker-gemini-25-flash--fallback)
8. [Dynamic Storm Chaos & Medical Emergency Rerouting](#8-dynamic-storm-chaos--medical-emergency-rerouting)
9. [Godot 4.3+ Single-Draw-Call Engine & Pure-Code HUD](#9-godot-43-single-draw-call-engine--pure-code-hud)
10. [Browser Mission Control UI & Measured Benchmarks](#10-browser-mission-control-ui--measured-benchmarks)
11. [Project Manifest & Quick Start](#11-project-manifest--quick-start)

---

## 1. System Architecture & Decoupled 4 Hz Loop

![SkyGrid-4D Decoupled System Architecture](docs/images/01_system_architecture.jpg)

To deliver smooth 60 FPS 3D rendering on standard laptops (16 GB RAM, integrated graphics) without blocking on combinatorial search or external LLM network latency, SkyGrid-4D separates visual physics from multi-agent coordination across `ws://127.0.0.1:8000/ws`:

- **Frontend / Physics World (`godot_sim/`):** Renders the city grid, executes frame-by-frame motion interpolation and continuous battery discharge in `_physics_process(delta)`, displays `ImmediateMesh` trajectories, and sends world state snapshots at **4 Hz (every 0.25 s)**.
- **Backend / Multi-Agent Brain (`backend/`):** Maintains the 4D space-time reservation table, sorts aircraft descending by utility urgency $U_i$, computes collision-free lookahead waypoints using capped 4D $A^*$ (`MAX_EXPANSIONS = 1200`), and schedules close-tie negotiations asynchronously via `asyncio.create_task()` into a non-blocking `asyncio.Queue`.
- **Standalone Browser Preview (`backend/static/`):** When Godot is not connected, an embedded Python simulation engine (`BuiltinFleetSimulator`) runs the exact same physics and 4D coordinator at 4 Hz so you can test and inspect every feature immediately at `http://127.0.0.1:8000`.

---

## 2. WebSocket Wire Protocol

Every JSON frame exchanged over `ws://127.0.0.1:8000/ws` uses explicit 3-element integer arrays `[x, y, z]` and strict shared keys:

| Direction | Message `type` | Trigger | Payload Keys |
| :--- | :--- | :--- | :--- |
| **Godot → Python** | `init_obstacles` | Once on `STATE_OPEN` | `obstacles: [[x, y, z], ...]` |
| **Python → Godot** | `init_ack` | Reply to `init_obstacles` | `obstacle_count: int` |
| **Godot → Python** | `spawn_storm` | User toggles Severe Storm Zone | `center: [cx, cy, cz]`, `radius: 6`, `active: bool` |
| **Godot → Python** | `state_sync` | Every `0.25s` (4 Hz) | `drones: [{id, pos, goal, soc, mission_priority, delay_sec}]` |
| **Python → Godot** | `routes_update` | Immediate response | `tick`, `routes: {id: [[x,y,z], ...]}`, `logs`, `metrics: {collisions_prevented, storm_active, active_brokers, active_storm_voxels, active_negotiations}` |

---

## 3. Discrete 40×40×8 Voxel Space & Vertiport Clearance

![Discrete 40x40x8 Voxel Grid and Vertiport 3x3 Clearance](docs/images/03_voxel_grid_and_vertiports.jpg)

The urban airspace is discretized into `10.0m × 10.0m × 10.0m` voxels (`GRID_X = 40`, `GRID_Y = 8`, `GRID_Z = 40`), spanning `0.0m–390.0m` horizontally and `0.0m–70.0m` vertically:

- **Layer `0` (`0m`):** Ground plane and skyscraper foundations.
- **Layer `1` (`10m`):** Reserved exclusively for **Vertiport approach & charging pads** (plus current start/goal transitions). En-route cruising at `ny == 1` outside vertiport columns is forbidden for safety.
- **Layers `2–7` (`20m–70m`):** Active multi-altitude flight corridors.
- **4 Fixed Corner Vertiport Charging Hubs:**
  - `VP-NW`: `[2, 1, 2]` (Northwest Hub)
  - `VP-NE`: `[37, 1, 2]` (Northeast Hub)
  - `VP-SW`: `[2, 1, 37]` (Southwest Hub)
  - `VP-SE`: `[37, 1, 37]` (Southeast Hub)
- **5×5 Clearance Zones & Open Road Avenues:** Both [`CityGenerator.gd`](godot_sim/scripts/CityGenerator.gd) and [`airspace_grid.py`](backend/airspace_grid.py) enforce an obstacle-free **5×5 horizontal footprint** (`abs(x - px) <= 2` and `abs(z - pz) <= 2`) around `(2,2)`, `(37,2)`, `(2,37)`, and `(37,37)` across all altitudes `0..7`, and keep all **road avenues (`x % 5 == 0` or `z % 5 == 0`)** clear of buildings.

---

## 4. 4D Space-Time A* Pathfinder & Safety Constraints

![4D Space-Time A* Conflict Resolution Diagram](docs/images/04_4d_astar_conflict_resolution.jpg)

Inside [`AirspaceCoordinator`](backend/airspace_grid.py), agents plan over state nodes `(x, y, z, t)` with discrete time slices $\Delta t = 1\,\text{s}$:

1. **Vertical Climb Penalty Heuristic:**
   $$h(n) = \sqrt{(x_n - x_{\text{goal}})^2 + \bigl(2.5 \cdot (y_n - y_{\text{goal}})\bigr)^2 + (z_n - z_{\text{goal}})^2}$$
   Combined with asymmetric step costs (**Climb:** `1.45`, **Descend:** `1.05`, **Horizontal:** `1.0`, **Hover at non-goal:** `1.20`, **Hold at goal:** `0.20`), aircraft strongly prefer lateral detours around buildings over energy-intensive climbs.
2. **Hard Safety Constraints:**
   - **Vertex Exclusion:** No two aircraft may reserve `(nx, ny, nz, nt)`. Blocked transitions increment `collisions_prevented`.
   - **Edge-Swap Prevention:** If another agent occupies `(nx, ny, nz)` at `t` and plans to occupy `(x, y, z)` at `nt = t + 1`, the head-on swap is rejected and `collisions_prevented` increments.
   - **Storm Escape Rule:** Voxels in `storm_obstacles` are blocked unless the drone's current voxel `(cx, cy, cz)` is already inside `storm_obstacles`, allowing trapped aircraft to evacuate directly into clear air without re-entering.
3. **Bounded Deterministic Execution:**
   - Path search uses a monotonic `tie_id` heap tie-breaker and terminates when reaching `goal`, reaching lookahead prefix `len(path) >= 10` (returning `path[:6]`), or hitting `MAX_EXPANSIONS = 1200` (returning `best_partial_path[:6]` or safe hover `[start, start]`).
   - `prune_old_reservations(current_tick)` evicts expired keys (`time_step < sim_tick`) every tick to prevent memory growth.

---

## 5. Realistic eVTOL Power & Battery Discharge Physics

![eVTOL Power and Battery SoC Discharge Curves](docs/images/05_battery_discharge_curves.jpg)

Both [`DroneController.gd`](godot_sim/scripts/DroneController.gd) and [`physics.py`](backend/physics.py) evaluate instantaneous electrical power draw (Watts) from aerodynamic state and payload mass $m_p$:

$$P_{\text{total}} = P_{\text{avionics}} + k_{\text{hover}} \cdot (m_{\text{empty}} + m_p) + k_{\text{climb}} \cdot \max(0, v_y) + k_{\text{drag}} \cdot \|\vec{v}_{xz}\|^2$$

$$\Delta SoC = -\frac{P_{\text{total}} \cdot \delta t}{3600 \cdot E_{\text{cap}}} \times 100$$

| Parameter | Value | Measured Power (`m_p = 4.0 kg`) |
| :--- | :--- | :--- |
| `m_empty`, `E_cap` | `15.0 kg`, `1500.0 Wh` | — |
| `P_avionics`, `k_hover` | `80.0 W`, `120.0 W/kg` | **Hover:** `2360.0 W` |
| `k_drag` | `1.8 W/(m/s)²` | **Horizontal Cruise (`10 m/s`):** `2540.0 W` |
| `k_climb` | `250.0 W/(m/s)` | **Climb (`2 m/s` vertical + `10 m/s` horiz):** `3040.0 W` |

- **Autonomous Charging State Machine:** In Godot (`SIM_ENERGY_SCALE = 18.0` for live demo cycles), when $SoC < 24.0\%$, the drone sets `is_charging_divert = true`, switches color to pulsing amber/orange, and overrides `goal_pos` to the nearest hub in `VERTIPORT_PADS`. Upon arrival (`distance_to(target_world_pos) < 1.5`), it fast-charges at `+30.0%/s` until $SoC \ge 98.0\%$ before resuming obstacle-free deliveries via `city.get_random_free_goal()`.

---

## 6. Multi-Agent Urgency Utility Bidding

![Multi-Agent Urgency Utility Score vs Battery SoC](docs/images/06_urgency_bidding_matrix.jpg)

Rather than first-come-first-served routing, `AirspaceCoordinator.compute_urgency` ranks every drone before allocating 4D space-time reservations:

$$U_i = 15.0 \left(\frac{100.0 - \text{clamp}(SoC_i, 0, 100)}{100.0}\right)^2 + C_{\text{mission}} + 0.5 \left(\frac{t_{\text{delayed}}}{60.0}\right)$$

- **Mission Classes ($C_{\text{mission}}$):** Medical Organ (`10.0`), Express Commercial (`4.0`), Standard Cargo (`1.0`), Repositioning Empty (`0.2`).
- **Quadratic Battery Safety Override:** A full-battery Medical drone scores `10.0`, while a standard Cargo drone dropping to `15% SoC` reaches `11.84`—automatically taking landing priority over healthy emergency traffic so no aircraft loses power mid-air.

---

## 7. Async LLM Airspace Broker (Gemini 2.5 Flash + Fallback)

![Async Non-Blocking LLM Airspace Broker Pipeline](docs/images/07_llm_negotiation_sequence.jpg)

In [`agents.py`](backend/agents.py), high-contention encounters trigger asynchronous ATC negotiation without stalling the 4 Hz simulation loop:

1. **Trigger Conditions:** Two aircraft are within 3D Manhattan distance $\le 5$ voxels, their urgency scores are nearly tied ($\lvert U_A - U_B \rvert \le 2.5$ or either is Medical Priority `>= 10.0`), and the sorted pair has not been brokered in the last **20 ticks**.
2. **Background Dispatch:** `asyncio.create_task()` invokes `AirspaceBroker.negotiate(...)`. When `GEMINI_API_KEY` is set, an async `POST` (`timeout=2.5s`) queries `gemini-2.5-flash` with JSON `responseSchema` enforcement (`winner_id`, `yielding_id`, `agreed_action`, `credit_transfer`, `radio_transcript`).
3. **100% Offline Fallback:** If no API key is configured—or on timeout/HTTP error—`deterministic_negotiate()` produces the exact same 5-key JSON structure immediately.
4. **Queue Drain:** Transcripts enter `broker_log_queue: asyncio.Queue[str]` and are drained non-blockingly (`drain_logs()`) into `routes_update["logs"]` on the next tick.

---

## 8. Dynamic Storm Chaos & Medical Emergency Rerouting

![Severe Storm Cylinder Rerouting Visualization](docs/images/08_storm_chaos_rerouting.jpg)

Triggering `[Toggle Storm Zone]` in Godot (or clicking **Spawn Storm Zone** in the browser UI) injects a cylindrical no-fly weather obstacle satisfying $(x - c_x)^2 + (z - c_z)^2 \le r^2$ across all flight altitudes `y in 1..7`. With default radius `r = 6` at `(20, 20)`, **791 storm voxels** activate immediately, prompting `AirspaceCoordinator` to part traffic cleanly around the storm cylinder while `[Dispatch Priority-10 Medical]` injects high-priority red eVTOL flights across `(2, 1, 2) -> (37, 1, 37)`.

---

## 9. Godot 4.3+ Single-Draw-Call Engine & Pure-Code HUD

![Godot 4.3+ Telemetry HUD and ImmediateMesh Trajectories (Illustrative View)](docs/images/09_godot_hud_and_trajectories.jpg)

*Illustrative diagram of the `1440×840` Godot 4.3+ window layout built programmatically by [`SimManager.gd`](godot_sim/scripts/SimManager.gd).*

- **Zero Manual Inspector Wiring:** [`Main.tscn`](godot_sim/scenes/Main.tscn) contains only a single root `Node3D` (`Main`) running `SimManager.gd`, which instantiates `CityGenerator`, `TrajectoryRenderer`, `WorldEnvironment`, `DirectionalLight3D`, 16 autonomous 4-rotor `DroneController` aircraft, auto-reconnecting `WebSocketPeer`, and the dark-glass `CanvasLayer` HUD (`Toggle Severe Storm Zone`, `Dispatch Priority-10 Medical eVTOL`, `Toggle 3D Paths`, `Toggle Heatmap`) in `_ready()`.
- **Low-Overhead Rendering:** All city buildings render in **1 draw call** via `MultiMeshInstance3D`, road avenues (`x % 5 == 0` / `z % 5 == 0`) render in **1 draw call**, and all live trajectories render in **1 unshaded `ImmediateMesh` pass**.
- **Color Coding:** Crimson (`Medical 10.0`), Cyan (`Express 4.0`), Emerald (`Standard 1.0`), Pulsing Amber (`SoC < 24%` / `is_charging_divert`).

---

## 10. Browser Mission Control UI & Measured Benchmarks

![Browser Mission Control Telemetry Dashboard (Illustrative View)](docs/images/10_browser_mission_control_benchmark.jpg)

*Illustrative overview of the Browser Mission Control telemetry panel served at `http://127.0.0.1:8000` by [`main.py`](backend/main.py).*

### Measured Simulation & Test Verification

| Benchmark / Check | Measured Result | Scope / Conditions |
| :--- | :--- | :--- |
| **4D Replan Latency (16–17 drones, 80 ticks)** | **Avg `21.13 ms` · p95 `26.11 ms` · Max `38.56 ms`** | Includes medical dispatch, `791`-voxel storm zone, and low-SoC drain |
| **Conflict Prevention (80-tick benchmark)** | **`5,003` blocked transitions · `27` deliveries** | Measured via `BuiltinFleetSimulator` + `AirspaceCoordinator` |
| **Multi-Tick Stress Test (`pytest`)** | **`0` actual collisions across 120 substeps** | 18 drones + storm + medical dispatch + `<22%` charging diversion |
| **Automated Test Suite (`pytest -v`)** | **`11 passed` in `1.91 s`** | Unit + REST + `/ws` + `/ws/dashboard` + mocked Gemini & fallback |

---

## 11. Project Manifest & Quick Start

```text
├── README.md                              # Architecture, math models, and illustrated guide
├── SETUP_AND_RUN.md                       # Step-by-step terminal & 5-click Godot setup
├── backend/
│   ├── requirements.txt                   # fastapi, uvicorn, websockets, pydantic, httpx
│   ├── requirements-dev.txt               # pytest, pytest-asyncio, python-dotenv
│   ├── models.py                          # Grid constants, Vertiports, Pydantic schemas
│   ├── physics.py                         # Power draw, ΔSoC, urgency, and A* heuristic
│   ├── airspace_grid.py                   # 4D Space-Time A*, reservations, storm grid
│   ├── agents.py                          # Async Gemini 2.5 Flash + deterministic broker
│   ├── sim_engine.py                      # Standalone 4 Hz physics fleet simulator
│   ├── main.py                            # FastAPI server (/ws, /ws/dashboard, REST, /)
│   ├── static/                            # Browser Mission Control HTML/CSS/JS UI
│   └── tests/                             # Automated physics, A*, broker & WS test suite
├── godot_sim/
│   ├── project.godot                      # Godot 4.3+ Compatibility renderer (1440x840)
│   ├── scenes/Main.tscn                   # Single root Node3D mounting SimManager.gd
│   └── scripts/
│       ├── CityGenerator.gd               # MultiMesh city & roads, 5x5 Vertiports, free-fly cam
│       ├── DroneController.gd             # 4 spinning rotors, Label3D, flight & battery physics
│       ├── TrajectoryRenderer.gd          # ImmediateMesh toggleable routes + storm cylinder
│       └── SimManager.gd                  # Self-bootstrapping coordinator, auto-reconnect WS & HUD
└── docs/images/                           # 10 architecture, math, 3D & UI visuals
```

### Quick Start

```powershell
# 1. Start the Python 3.11+ coordinator & browser Mission Control UI
cd backend
.venv\Scripts\activate
uvicorn main:app --reload --port 8000
```

- Open **`http://127.0.0.1:8000`** for immediate standalone testing and live telemetry.
- Open **[`godot_sim/project.godot`](godot_sim/project.godot)** in **Godot 4.3+** and press **F5** to launch the 3D simulator connected to `ws://127.0.0.1:8000/ws`. See [`SETUP_AND_RUN.md`](SETUP_AND_RUN.md) for 5-click blank-scene instructions and the full verification checklist.
