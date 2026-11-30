(() => {
  const canvas = document.getElementById("airspace-canvas");
  const ctx = canvas.getContext("2d");
  const sparkCanvas = document.getElementById("sparkline-canvas");
  const sparkCtx = sparkCanvas.getContext("2d");

  const state = {
    grid: { x: 40, y: 8, z: 40, cell_size_m: 10 },
    buildings: [],
    vertiports: [],
    snapshot: null,
    selectedDroneId: null,
    stormToolActive: false,
    showHeatmap: true,
    historySeries: [], // { soc, prevented }
    ws: null,
  };

  function missionColor(d) {
    if (d.status === "DIVERTING_CHARGE" || d.status === "CHARGING") return "#fb923c";
    if (d.mission_priority >= 9.5) return "#ff4d6d";
    if (d.mission_priority >= 3.5) return "#fbbf24";
    if (d.mission_priority >= 0.8) return "#38bdf8";
    return "#94a3b8";
  }

  function connectWS() {
    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${window.location.host}/ws/dashboard`);
    state.ws = ws;

    ws.onmessage = (evt) => {
      const msg = JSON.parse(evt.data);
      if (msg.type === "world_init") {
        state.grid = msg.data.grid;
        state.buildings = msg.data.buildings || [];
        state.vertiports = msg.data.vertiports || [];
        state.snapshot = msg.data.snapshot;
      } else if (msg.type === "world_snapshot") {
        state.snapshot = msg.data;
        if (msg.data.vertiports) state.vertiports = msg.data.vertiports;
      }
      if (state.snapshot) {
        updateHistory(state.snapshot);
        renderAll();
      }
    };

    ws.onclose = () => {
      document.getElementById("mode-pill").textContent = "Reconnecting...";
      setTimeout(connectWS, 1500);
    };
  }

  function sendCmd(payload) {
    if (state.ws && state.ws.readyState === WebSocket.OPEN) {
      state.ws.send(JSON.stringify(payload));
    }
  }

  function updateHistory(snap) {
    const m = snap.metrics || {};
    state.historySeries.push({
      soc: m.avg_soc ?? 0,
      prevented: m.collisions_prevented ?? 0,
    });
    if (state.historySeries.length > 60) {
      state.historySeries.shift();
    }
  }

  function renderAll() {
    const snap = state.snapshot;
    if (!snap) return;

    const modePill = document.getElementById("mode-pill");
    modePill.textContent = snap.mode === "godot" ? "Mode: Godot 4 Live Sync" : "Mode: Standalone Sim";
    modePill.className = snap.mode === "godot" ? "pill pill-safe" : "pill pill-info";

    const brokerPill = document.getElementById("broker-pill");
    brokerPill.textContent = snap.llm_enabled
      ? `Broker: ${snap.llm_model}`
      : "Broker: Deterministic Fallback";
    brokerPill.className = snap.llm_enabled ? "pill pill-safe" : "pill pill-muted";

    document.getElementById("tick-pill").textContent = `TICK ${snap.tick ?? 0}`;
    document.getElementById("btn-pause").textContent = snap.paused ? "Resume" : "Pause";

    const m = snap.metrics || {};
    document.getElementById("kpi-collisions").textContent = m.actual_collisions ?? 0;
    document.getElementById("kpi-prevented").textContent = m.collisions_prevented ?? 0;
    document.getElementById("kpi-deliveries").textContent = m.deliveries_completed ?? 0;
    document.getElementById("kpi-delay").textContent = Number(m.avg_delay_sec ?? 0).toFixed(1);
    document.getElementById("kpi-soc").textContent = `${Number(m.avg_soc ?? 0).toFixed(1)}%`;
    document.getElementById("kpi-energy").textContent = `${Number(m.energy_saved_pct ?? 0).toFixed(1)}%`;

    renderCanvas(snap);
    renderSparkline();
    renderInspector(snap);
    renderFeeds(snap);
  }

  function renderCanvas(snap) {
    const W = canvas.width;
    const H = canvas.height;
    const gx = state.grid.x || 40;
    const gz = state.grid.z || 40;
    const cellPx = W / gx;

    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = "#080e1a";
    ctx.fillRect(0, 0, W, H);

    // Road avenues (x % 5 == 0 and z % 5 == 0)
    ctx.fillStyle = "rgba(56, 189, 248, 0.055)";
    for (let i = 0; i < gx; i += 5) {
      ctx.fillRect(i * cellPx, 0, cellPx, H);
    }
    for (let j = 0; j < gz; j += 5) {
      ctx.fillRect(0, j * cellPx, W, cellPx);
    }

    // Grid lines
    ctx.strokeStyle = "rgba(148, 163, 184, 0.08)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let i = 0; i <= gx; i++) {
      const p = i * cellPx;
      ctx.moveTo(p, 0);
      ctx.lineTo(p, H);
      ctx.moveTo(0, p);
      ctx.lineTo(W, p);
    }
    ctx.stroke();

    // Corridor Heatmap
    if (state.showHeatmap && Array.isArray(snap.heatmap)) {
      let maxHits = 1;
      for (const h of snap.heatmap) {
        if (h.hits > maxHits) maxHits = h.hits;
      }
      for (const h of snap.heatmap) {
        const intensity = Math.min(1, h.hits / maxHits);
        ctx.fillStyle = `rgba(56, 189, 248, ${(0.08 + intensity * 0.28).toFixed(3)})`;
        ctx.fillRect(h.x * cellPx, h.z * cellPx, cellPx, cellPx);
      }
    }

    // City Buildings
    for (const b of state.buildings) {
      const shade = 24 + b.h * 9;
      ctx.fillStyle = `rgb(${shade}, ${shade + 10}, ${shade + 28})`;
      ctx.strokeStyle = "rgba(100, 116, 139, 0.35)";
      ctx.lineWidth = 1;
      const bx = b.x * cellPx;
      const bz = b.z * cellPx;
      const bw = b.w * cellPx;
      const bd = b.d * cellPx;
      ctx.fillRect(bx + 1, bz + 1, bw - 2, bd - 2);
      ctx.strokeRect(bx + 1, bz + 1, bw - 2, bd - 2);
    }

    // Active Storm Zones
    for (const s of snap.storms || []) {
      const sx = (s.center_x + 0.5) * cellPx;
      const sz = (s.center_z + 0.5) * cellPx;
      const sr = s.radius_cells * cellPx;
      const grad = ctx.createRadialGradient(sx, sz, sr * 0.15, sx, sz, sr);
      grad.addColorStop(0, "rgba(251, 113, 133, 0.35)");
      grad.addColorStop(1, "rgba(251, 113, 133, 0.08)");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(sx, sz, sr, 0, Math.PI * 2);
      ctx.fill();

      ctx.strokeStyle = "rgba(251, 113, 133, 0.85)";
      ctx.setLineDash([6, 4]);
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.setLineDash([]);

      ctx.fillStyle = "#fecdd3";
      ctx.font = "bold 11px monospace";
      ctx.textAlign = "center";
      ctx.fillText(`STORM ${s.id}`, sx, sz - 4);
    }

    // Rooftop Vertiports
    for (const vp of state.vertiports) {
      const [vx, vy, vz] = vp.pos;
      const cx = (vx + 0.5) * cellPx;
      const cz = (vz + 0.5) * cellPx;
      ctx.fillStyle = "rgba(52, 211, 153, 0.22)";
      ctx.strokeStyle = "#34d399";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.rect(vx * cellPx - 3, vz * cellPx - 3, cellPx + 6, cellPx + 6);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = "#34d399";
      ctx.font = "bold 10px monospace";
      ctx.textAlign = "center";
      ctx.fillText(vp.id, cx, cz - cellPx * 0.65);
    }

    // Planned Routes
    for (const d of snap.drones || []) {
      const color = missionColor(d);
      if (Array.isArray(d.route) && d.route.length > 1) {
        ctx.strokeStyle = color + "88";
        ctx.lineWidth = d.id === state.selectedDroneId ? 2.6 : 1.5;
        ctx.setLineDash([4, 4]);
        ctx.beginPath();
        d.route.forEach((pt, idx) => {
          const px = (pt[0] + 0.5) * cellPx;
          const pz = (pt[2] + 0.5) * cellPx;
          if (idx === 0) ctx.moveTo(px, pz);
          else ctx.lineTo(px, pz);
        });
        ctx.stroke();
        ctx.setLineDash([]);
      }
      // Goal marker for selected drone
      if (d.id === state.selectedDroneId && Array.isArray(d.goal)) {
        const gxPx = (d.goal[0] + 0.5) * cellPx;
        const gzPx = (d.goal[2] + 0.5) * cellPx;
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(gxPx, gzPx, cellPx * 0.48, 0, Math.PI * 2);
        ctx.stroke();
      }
    }

    // Drones
    for (const d of snap.drones || []) {
      const wp = d.world_pos || [d.pos[0] * 10, d.pos[1] * 10, d.pos[2] * 10];
      const cx = (wp[0] / (state.grid.cell_size_m || 10) + 0.5) * cellPx;
      const cz = (wp[2] / (state.grid.cell_size_m || 10) + 0.5) * cellPx;
      const color = missionColor(d);
      const isSelected = d.id === state.selectedDroneId;
      const radius = isSelected ? cellPx * 0.52 : cellPx * 0.38;

      // Altitude halo
      ctx.strokeStyle = isSelected ? "#ffffff" : "rgba(255,255,255,0.22)";
      ctx.lineWidth = isSelected ? 2 : 1;
      ctx.beginPath();
      ctx.arc(cx, cz, radius + 3, 0, Math.PI * 2);
      ctx.stroke();

      // SoC arc
      const socFrac = Math.max(0, Math.min(1, d.soc / 100));
      ctx.strokeStyle = d.soc < 24 ? "#fb7185" : "#34d399";
      ctx.lineWidth = 2.2;
      ctx.beginPath();
      ctx.arc(cx, cz, radius + 3, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * socFrac);
      ctx.stroke();

      // Drone body
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(cx, cz, radius, 0, Math.PI * 2);
      ctx.fill();

      // ID + altitude tag
      ctx.fillStyle = "#e2e8f0";
      ctx.font = "600 10px monospace";
      ctx.textAlign = "center";
      ctx.fillText(`${d.id} · ${d.pos[1] * 10}m`, cx, cz + radius + 12);
    }
  }

  function renderSparkline() {
    const W = sparkCanvas.width;
    const H = sparkCanvas.height;
    sparkCtx.clearRect(0, 0, W, H);
    const series = state.historySeries;
    if (series.length < 2) return;

    // Avg SoC curve (0..100%)
    sparkCtx.strokeStyle = "#34d399";
    sparkCtx.lineWidth = 2;
    sparkCtx.beginPath();
    series.forEach((pt, idx) => {
      const x = (idx / (series.length - 1)) * (W - 12) + 6;
      const y = H - 8 - (pt.soc / 100) * (H - 18);
      if (idx === 0) sparkCtx.moveTo(x, y);
      else sparkCtx.lineTo(x, y);
    });
    sparkCtx.stroke();

    sparkCtx.fillStyle = "#94a3b8";
    sparkCtx.font = "10px monospace";
    sparkCtx.fillText("Avg Fleet SoC % (Live)", 8, 13);
  }

  function renderInspector(snap) {
    const box = document.getElementById("drone-inspector");
    const d = (snap.drones || []).find((item) => item.id === state.selectedDroneId);
    if (!d) {
      box.className = "inspector-empty";
      box.textContent = "Click any eVTOL on the map to inspect real-time physics, power draw, and urgency score.";
      return;
    }
    box.className = "inspector-grid";
    box.innerHTML = `
      <div class="inspector-row"><span>Agent ID</span><strong>${d.id} (${d.mission_label})</strong></div>
      <div class="inspector-row"><span>Status</span><strong>${d.status}</strong></div>
      <div class="inspector-row"><span>Voxel / Altitude</span><strong>(${d.pos.join(", ")}) · ${d.pos[1] * 10}m</strong></div>
      <div class="inspector-row"><span>Goal Voxel</span><strong>(${d.goal.join(", ")})</strong></div>
      <div class="inspector-row"><span>Battery SoC</span><strong>${Number(d.soc).toFixed(2)}%</strong></div>
      <div class="inspector-row"><span>Power Draw</span><strong>${Number(d.power_w).toFixed(0)} W</strong></div>
      <div class="inspector-row"><span>Urgency Score</span><strong>${Number(d.urgency).toFixed(2)}</strong></div>
      <div class="inspector-row"><span>Payload / Delay</span><strong>${d.payload_kg} kg · ${Number(d.delay_sec).toFixed(1)}s</strong></div>
    `;
  }

  function renderFeeds(snap) {
    const negotiations = snap.negotiations || [];
    document.getElementById("neg-count").textContent = negotiations.length;
    const feed = document.getElementById("negotiation-feed");
    if (negotiations.length === 0) {
      feed.innerHTML = `<div class="feed-empty">Waiting for close-tie or storm-corridor contention...</div>`;
    } else {
      feed.innerHTML = [...negotiations]
        .reverse()
        .map(
          (n) => `
          <div class="neg-item">
            <div class="neg-top">
              <span>${n.winner_id} ▸ ${n.yielding_id} · ${n.agreed_action} (+${n.credit_transfer} cr)</span>
              <span class="neg-source">${n.source}</span>
            </div>
            <div class="neg-transcript">${n.radio_transcript}</div>
          </div>`
        )
        .join("");
    }

    const rawLogs = document.getElementById("raw-logs");
    rawLogs.innerHTML = (snap.logs || [])
      .slice()
      .reverse()
      .map((line) => `<div>${line}</div>`)
      .join("");
  }

  canvas.addEventListener("click", (evt) => {
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    const xPx = (evt.clientX - rect.left) * scaleX;
    const zPx = (evt.clientY - rect.top) * scaleY;
    const gx = state.grid.x || 40;
    const cellPx = canvas.width / gx;
    const gridX = Math.floor(xPx / cellPx);
    const gridZ = Math.floor(zPx / cellPx);

    if (state.stormToolActive) {
      sendCmd({ action: "spawn_storm", center_x: gridX, center_z: gridZ, radius_cells: 5.5 });
      return;
    }

    if (!state.snapshot) return;
    let closest = null;
    let minDist = 1.8 * cellPx;
    for (const d of state.snapshot.drones || []) {
      const wp = d.world_pos || [d.pos[0] * 10, d.pos[1] * 10, d.pos[2] * 10];
      const dx = (wp[0] / 10 + 0.5) * cellPx - xPx;
      const dz = (wp[2] / 10 + 0.5) * cellPx - zPx;
      const dist = Math.hypot(dx, dz);
      if (dist < minDist) {
        minDist = dist;
        closest = d.id;
      }
    }
    state.selectedDroneId = closest;
    renderAll();
  });

  document.getElementById("btn-pause").addEventListener("click", () => sendCmd({ action: "toggle_pause" }));
  document.getElementById("btn-reset").addEventListener("click", () => {
    const fleetSize = Number(document.getElementById("fleet-size").value);
    sendCmd({ action: "reset", fleet_size: fleetSize });
  });
  document.getElementById("fleet-size").addEventListener("change", (e) => {
    sendCmd({ action: "set_fleet_size", fleet_size: Number(e.target.value) });
  });
  document.querySelectorAll("[data-speed]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-speed]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      sendCmd({ action: "set_speed", speed: Number(btn.dataset.speed) });
    });
  });

  document.getElementById("btn-dispatch-med").addEventListener("click", () =>
    sendCmd({ action: "dispatch_medical" })
  );
  document.getElementById("btn-spawn-storm").addEventListener("click", () =>
    sendCmd({ action: "spawn_storm" })
  );
  document.getElementById("btn-drain-bat").addEventListener("click", () =>
    sendCmd({ action: "drain_battery" })
  );
  document.getElementById("btn-clear-storms").addEventListener("click", () =>
    sendCmd({ action: "clear_storms" })
  );

  const stormToolBtn = document.getElementById("btn-storm-tool");
  stormToolBtn.addEventListener("click", () => {
    state.stormToolActive = !state.stormToolActive;
    stormToolBtn.classList.toggle("active", state.stormToolActive);
  });

  const heatmapBtn = document.getElementById("btn-heatmap");
  heatmapBtn.addEventListener("click", () => {
    state.showHeatmap = !state.showHeatmap;
    heatmapBtn.classList.toggle("active", state.showHeatmap);
    renderAll();
  });

  connectWS();
})();
