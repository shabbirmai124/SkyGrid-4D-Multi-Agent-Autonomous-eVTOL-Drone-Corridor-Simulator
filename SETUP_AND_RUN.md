# Setup & Run Guide — SkyGrid-4D Autonomous eVTOL Simulator

## 1. Start the Python 3.11+ Multi-Agent Backend

### Option A: Using the pre-configured virtual environment (`backend/.venv`)

```powershell
cd backend
.venv\Scripts\activate
# Optional: set your Google AI Studio API key for live Gemini 2.5 Flash negotiations
# $env:GEMINI_API_KEY="your-api-key-here"
uvicorn main:app --reload --port 8000
```

### Option B: Fresh virtual environment setup

```powershell
cd backend
python -m venv venv
# Windows:
venv\Scripts\activate
# Linux / macOS:
# source venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Once running:
- **Godot WebSocket Endpoint:** `ws://127.0.0.1:8000/ws`
- **Browser Mission Control Preview UI:** `http://127.0.0.1:8000`
- **Health Check:** `http://127.0.0.1:8000/api/health`

---

## 2. Launch the Godot 4.3+ 3D Frontend

### Option A: Open the Included Project (`godot_sim/`)
1. Launch **Godot 4.3+ (Standard)**.
2. Click **Import** and select [`godot_sim/project.godot`](godot_sim/project.godot).
3. Ensure the Python backend is running on port `8000`.
4. Press **F5** to launch the `1280×720` SkyGrid-4D 3D world.

### Option B: 5-Click Blank Project Setup
1. Create a new Godot 4.3+ project using the **Compatibility (`gl_compatibility`)** renderer and place `CityGenerator.gd`, `DroneController.gd`, `TrajectoryRenderer.gd`, and `SimManager.gd` under `res://scripts/`.
2. Create a single root `Node3D` named `Main` in an empty scene.
3. Attach `res://scripts/SimManager.gd` to `Main`.
4. Save the scene as `res://scenes/Main.tscn`.
5. Press **F5** — `SimManager.gd` self-bootstraps the `MultiMeshInstance3D` city, 4 corner charging Vertiports, free-fly `Camera3D`, `ImmediateMesh` trajectory renderer, 16 autonomous eVTOLs, and the live `CanvasLayer` HUD.

---

## 3. Verification Checklist

1. **Automated Tests:**
   ```powershell
   cd backend
   .venv\Scripts\python.exe -m pytest -v
   ```
   Verify all tests pass (`0` collisions, `MAX_EXPANSIONS = 1200` cap, `prune_old_reservations`, `negotiate_conflict_async`, and WebSocket contracts).
2. **Backend Startup:** Run `uvicorn main:app --reload --port 8000` and verify `GET http://127.0.0.1:8000/api/health` returns `{"status": "ok"}`.
3. **Browser Preview:** Open `http://127.0.0.1:8000`, click **Spawn Storm Zone**, **Dispatch Medical EV (P10)**, and **Drain Low-SoC (<22%)** to observe live 4D rerouting and ATC transcripts.
4. **Godot Sync:** Press **F5** in Godot and confirm the right-side feed logs `Connected to SkyGrid-4D Coordinator!`, `Toggle Storm Zone` renders the translucent red cylinder and updates `Active Storm Voxels`, and `Dispatch Priority-10 Medical` spawns a red priority-10 eVTOL from `(2, 1, 2)` to `(37, 1, 37)`.
