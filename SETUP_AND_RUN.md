# Setup & Run Guide — SkyGrid-4D Autonomous eVTOL Simulator

## 1. Prerequisites

- **Python 3.11+** (Standard CPython)
- **Godot Engine 4.3+ (Standard Edition — no .NET SDK required)**

---

## 2. Start the Python 3.11+ Multi-Agent Backend

### Windows (PowerShell)

```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Optional: Enable live Gemini 2.5 Flash LLM negotiations (works 100% offline without this!)
# $env:GEMINI_API_KEY="your-api-key-here"

uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

### Linux / macOS (Bash/Zsh)

```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Optional: Enable live Gemini 2.5 Flash LLM negotiations (works 100% offline without this!)
# export GEMINI_API_KEY="your-api-key-here"

uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

Once running:
- **Godot WebSocket Endpoint:** `ws://127.0.0.1:8000/ws`
- **Browser Mission Control Preview UI:** `http://127.0.0.1:8000`
- **Health Check:** `http://127.0.0.1:8000/api/health` (and `/health`)

---

## 3. Launch the Godot 4.3+ 3D Simulator

### Option A: Open the Included Project (`godot_sim/`)
1. Launch **Godot 4.3+ (Standard Edition)**.
2. Click **Import** and select `godot_sim/project.godot`.
3. Ensure the Python backend is running on port `8000`.
4. Press **F5** to launch the `1440×840` SkyGrid-4D 3D world (`gl_compatibility` renderer).

### Option B: 5-Click Blank Project Setup
1. Create a new Godot 4.3+ project using the **Compatibility (`gl_compatibility`)** renderer and place `CityGenerator.gd`, `DroneController.gd`, `TrajectoryRenderer.gd`, and `SimManager.gd` under `res://scripts/`.
2. Create a single root `Node3D` named `Main` in an empty scene.
3. Attach `res://scripts/SimManager.gd` to `Main`.
4. Save the scene as `res://scenes/Main.tscn`.
5. Press **F5** — `SimManager.gd` self-bootstraps the single-draw-call `MultiMeshInstance3D` city, road avenues (`x % 5 == 0` / `z % 5 == 0`), 4 corner charging Vertiports with 5×5 clearance zones, free-fly `Camera3D`, `ImmediateMesh` trajectory renderer, 16 autonomous 4-rotor eVTOLs, auto-reconnecting `WebSocketPeer`, and the dark-glass `CanvasLayer` HUD.

---

## 4. Camera & HUD Controls

| Input / Control | Action |
| :--- | :--- |
| **Right-Click + Drag** | Free-look pitch & yaw |
| **W / A / S / D** (or Arrow keys) | Fly forward / strafe |
| **Q / E** | Descend / climb camera altitude |
| **Shift** | 2× camera fly speed boost |
| **Mouse Wheel** | Dolly zoom forward / backward |
| **`[Toggle Severe Storm Zone]`** | Drops/clears translucent red no-fly storm cylinder at `(20, 20)` `r = 6` (`791` voxels across `y = 1..7`) |
| **`[Dispatch Priority-10 Medical eVTOL]`** | Launches a Priority-10 crimson medical eVTOL `(2, 1, 2) -> (37, 1, 37)` |
| **`[Toggle 3D Paths]`** | Toggles unshaded `ImmediateMesh` 3D waypoint lasers without hiding the storm cylinder |
| **`[Toggle Heatmap]`** | Toggles ground corridor traffic heatmap |

---

## 5. Verification Checklist

1. **Automated Tests:**
   ```bash
   cd backend
   pip install -r requirements-dev.txt
   pytest -v
   ```
   Verify all tests pass (`0` collisions, 5×5 Vertiport & road avenue clearance, storm escape rule, `MAX_EXPANSIONS = 1200` cap, `prune_old_reservations`, `negotiate_conflict_async`, and exact `/ws` `init_ack` / `routes_update` protocol).
2. **Backend Startup:** Run `uvicorn main:app --host 127.0.0.1 --port 8000 --reload` and verify `GET http://127.0.0.1:8000/api/health` returns `{"status": "ok"}`.
3. **Browser Preview:** Open `http://127.0.0.1:8000`, click **Spawn Storm Zone**, **Dispatch Medical EV (P10)**, and **Drain Low-SoC (<24%)** to observe live 4D rerouting and ATC transcripts.
4. **Godot Sync:** Press **F5** in Godot and confirm:
   - Status badge switches to `ONLINE 4Hz` and feed logs `Connected to SkyGrid-4D Coordinator!` + `Obstacle map synced (...)`.
   - Clicking **`Toggle Severe Storm Zone`** renders the translucent red cylinder and dynamically reroutes traffic around `(20, 20)`.
   - Clicking **`Dispatch Priority-10 Medical eVTOL`** spawns a crimson Priority-10 aircraft from `(2, 1, 2)` to `(37, 1, 37)`.
   - Aircraft below `24%` SoC turn pulsing amber, divert to the nearest corner Vertiport, recharge at `+30%/s` to `98%+`, and resume deliveries.
