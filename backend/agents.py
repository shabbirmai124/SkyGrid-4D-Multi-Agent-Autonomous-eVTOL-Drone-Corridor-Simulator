from __future__ import annotations
"""Asynchronous Airspace Broker using Gemini 2.5 Flash structured JSON with deterministic fallback."""

import asyncio
import json
import os
from pathlib import Path
from typing import Awaitable, Callable, Dict, Iterable, List, Optional, Set, Tuple

import httpx

from models import (
    ContentionCandidate,
    DroneState,
    LOW_SOC_THRESHOLD,
    NegotiationDecision,
    Vertiport,
)
from physics import find_nearest_vertiport

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    _env_file = Path(__file__).resolve().parent / ".env"
    if _env_file.exists():
        for _line in _env_file.read_text(encoding="utf-8").splitlines():
            _stripped = _line.strip()
            if _stripped and not _stripped.startswith("#") and "=" in _stripped:
                _k, _v = _stripped.split("=", 1)
                os.environ.setdefault(_k.strip(), _v.strip())

VALID_ACTIONS: Tuple[str, ...] = (
    "reroute_altitude_up",
    "reroute_altitude_down",
    "hold_sector",
    "lateral_yield",
    "divert_to_charger",
)

GEMINI_RESPONSE_SCHEMA: Dict[str, object] = {
    "type": "OBJECT",
    "properties": {
        "winner_id": {"type": "STRING"},
        "yielding_id": {"type": "STRING"},
        "agreed_action": {
            "type": "STRING",
            "enum": list(VALID_ACTIONS),
        },
        "credit_transfer": {"type": "NUMBER"},
        "radio_transcript": {"type": "STRING"},
    },
    "required": [
        "winner_id",
        "yielding_id",
        "agreed_action",
        "credit_transfer",
        "radio_transcript",
    ],
}


class AirspaceBroker:
    """Async non-blocking ATC negotiation agent for close-tie and storm bottlenecks."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        cooldown_ticks: int = 20,
        timeout_sec: float = 2.5,
    ) -> None:
        self.api_key: str = api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "").strip()
        self.model: str = model or os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
        self.cooldown_ticks: int = cooldown_ticks
        self.timeout_sec: float = timeout_sec
        self._last_pair_tick: Dict[Tuple[str, str], int] = {}
        self._inflight_pairs: Set[Tuple[str, str]] = set()
        self._tasks: Set[asyncio.Task[None]] = set()
        self.broker_log_queue: asyncio.Queue[str] = asyncio.Queue()
        self.history: List[NegotiationDecision] = []

    @property
    def llm_enabled(self) -> bool:
        return bool(self.api_key)

    @staticmethod
    def _pair_key(a_id: str, b_id: str) -> Tuple[str, str]:
        return (a_id, b_id) if a_id <= b_id else (b_id, a_id)

    def should_negotiate(self, candidate: ContentionCandidate, current_tick: int) -> bool:
        pair = self._pair_key(candidate.drone_a_id, candidate.drone_b_id)
        if pair in self._inflight_pairs:
            return False
        last_tick = self._last_pair_tick.get(pair)
        if last_tick is not None and (current_tick - last_tick) < self.cooldown_ticks:
            return False
        return True

    def build_prompt_payload(
        self,
        candidate: ContentionCandidate,
        vertiports: Iterable[Vertiport],
    ) -> Dict[str, object]:
        agents_data: List[Dict[str, object]] = []
        vp_list: List[Vertiport] = list(vertiports)
        for d in candidate.drones_snapshot:
            eta_sec: int = (
                abs(d.goal[0] - d.pos[0])
                + abs(d.goal[1] - d.pos[1])
                + abs(d.goal[2] - d.pos[2])
            )
            nearest_vp = find_nearest_vertiport(d.pos, vp_list)
            agents_data.append(
                {
                    "id": d.id,
                    "pos": [int(d.pos[0]), int(d.pos[1]), int(d.pos[2])],
                    "goal": [int(d.goal[0]), int(d.goal[1]), int(d.goal[2])],
                    "soc_percent": round(d.soc, 2),
                    "mission_priority": d.mission_priority,
                    "mission_label": d.mission_label,
                    "delay_sec": round(d.delay_sec, 2),
                    "eta_seconds": eta_sec,
                    "nearest_charging_pad": nearest_vp.id if nearest_vp else None,
                }
            )
        return {
            "event_reason": candidate.reason,
            "contending_voxel": [
                int(candidate.voxel[0]),
                int(candidate.voxel[1]),
                int(candidate.voxel[2]),
            ],
            "urgency_scores": {
                candidate.drone_a_id: candidate.urgency_a,
                candidate.drone_b_id: candidate.urgency_b,
            },
            "conflicting_agents": agents_data,
            "available_charging_pads": [
                {
                    "id": vp.id,
                    "name": vp.name,
                    "pos": [int(vp.pos[0]), int(vp.pos[1]), int(vp.pos[2])],
                }
                for vp in vp_list
                if vp.is_charging_hub
            ],
        }

    def deterministic_negotiate(
        self,
        candidate: ContentionCandidate,
        vertiports: Iterable[Vertiport],
        tick: int,
    ) -> NegotiationDecision:
        """Rule-based utility broker fallback matching exact structured output schema."""
        if len(candidate.drones_snapshot) >= 2:
            d_a = candidate.drones_snapshot[0]
            d_b = candidate.drones_snapshot[1]
        else:
            d_a = DroneState(id=candidate.drone_a_id, pos=candidate.voxel, goal=candidate.voxel)
            d_b = DroneState(id=candidate.drone_b_id, pos=candidate.voxel, goal=candidate.voxel)

        score_a = (candidate.urgency_a, d_a.mission_priority, 100.0 - d_a.soc)
        score_b = (candidate.urgency_b, d_b.mission_priority, 100.0 - d_b.soc)
        if score_a >= score_b:
            winner, yielding = d_a, d_b
        else:
            winner, yielding = d_b, d_a

        if yielding.soc < LOW_SOC_THRESHOLD:
            action = "divert_to_charger"
        elif yielding.pos[1] <= 4:
            action = "reroute_altitude_up"
        elif yielding.pos[1] >= 6:
            action = "reroute_altitude_down"
        elif candidate.reason == "storm_corridor_bottleneck":
            action = "lateral_yield"
        else:
            action = "hold_sector"

        urg_gap: float = round(abs(candidate.urgency_a - candidate.urgency_b), 2)
        credit_transfer: float = round(
            min(25.0, max(5.0, 10.0 + (2.0 - min(2.0, urg_gap)) * 3.5)), 1
        )
        alt_m: int = yielding.pos[1] * 10
        vp = find_nearest_vertiport(yielding.pos, vertiports)
        pad_note: str = f" (nearest pad {vp.id})" if vp and action == "divert_to_charger" else ""

        transcript: str = (
            f"{yielding.id} yielding ({candidate.voxel[0]},{candidate.voxel[1]},{candidate.voxel[2]}) "
            f"alt {alt_m}m to {winner.mission_label} {winner.id} "
            f"(+{credit_transfer} cr via {action}{pad_note})."
        )
        return NegotiationDecision(
            winner_id=winner.id,
            yielding_id=yielding.id,
            agreed_action=action,
            credit_transfer=credit_transfer,
            radio_transcript=transcript,
            source="deterministic_fallback",
            tick=tick,
            reason=candidate.reason,
            urgency_gap=urg_gap,
        )

    async def call_gemini(
        self,
        candidate: ContentionCandidate,
        vertiports: Iterable[Vertiport],
        tick: int,
    ) -> NegotiationDecision:
        """Query Gemini 2.5 Flash REST API with enforced JSON schema; raise on invalid/error."""
        prompt_payload = self.build_prompt_payload(candidate, vertiports)
        instruction: str = (
            "You are an autonomous Urban Air Mobility ATC Airspace Broker. "
            "Resolve the corridor contention between the two eVTOL drones fairly and safely. "
            "Prioritize Medical Organ transport and critically low battery (<24% SoC). "
            "Pick winner_id and yielding_id strictly from the two contending agent IDs, "
            "choose one agreed_action from the schema enum, assign priority credit_transfer (5.0-25.0), "
            "and write a concise realistic ATC radio_transcript (under 180 chars).\n\n"
            f"Scenario JSON:\n{json.dumps(prompt_payload)}"
        )

        url: str = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent"
        )
        body: Dict[str, object] = {
            "contents": [{"parts": [{"text": instruction}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
                "responseSchema": GEMINI_RESPONSE_SCHEMA,
            },
        }
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }

        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            resp = await client.post(url, json=body, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        text: str = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(text)

        valid_ids = {candidate.drone_a_id, candidate.drone_b_id}
        winner_id: str = str(parsed["winner_id"])
        yielding_id: str = str(parsed["yielding_id"])
        if winner_id not in valid_ids or yielding_id not in valid_ids or winner_id == yielding_id:
            raise ValueError(f"Invalid agent IDs returned by Gemini: {parsed}")

        action: str = str(parsed["agreed_action"])
        if action not in VALID_ACTIONS:
            raise ValueError(f"Unsupported agreed_action: {action}")

        return NegotiationDecision(
            winner_id=winner_id,
            yielding_id=yielding_id,
            agreed_action=action,
            credit_transfer=round(float(parsed["credit_transfer"]), 2),
            radio_transcript=str(parsed["radio_transcript"])[:240],
            source=f"gemini:{self.model}",
            tick=tick,
            reason=candidate.reason,
            urgency_gap=round(abs(candidate.urgency_a - candidate.urgency_b), 2),
        )

    async def negotiate(
        self,
        candidate: ContentionCandidate,
        vertiports: Iterable[Vertiport],
        tick: int,
    ) -> NegotiationDecision:
        """Resolve contention using Gemini API if configured, else deterministic fallback."""
        decision: Optional[NegotiationDecision] = None
        if self.llm_enabled:
            try:
                decision = await self.call_gemini(candidate, vertiports, tick)
            except Exception:
                decision = None

        if decision is None:
            decision = self.deterministic_negotiate(candidate, vertiports, tick)

        self._record_decision(decision)
        return decision

    def _record_decision(self, decision: NegotiationDecision) -> None:
        self.history.append(decision)
        if len(self.history) > 100:
            self.history = self.history[-100:]
        self.broker_log_queue.put_nowait(
            f"[TICK {decision.tick} | BROKER] {decision.yielding_id} yielded via {decision.agreed_action} "
            f"to {decision.winner_id} (+{decision.credit_transfer} cr) — {decision.radio_transcript}"
        )

    def drain_logs(self) -> List[str]:
        """Non-blocking drain of queued LLM negotiation transcripts."""
        drained: List[str] = []
        while True:
            try:
                drained.append(self.broker_log_queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        return drained

    def schedule_negotiation(
        self,
        candidate: ContentionCandidate,
        vertiports: List[Vertiport],
        tick: int,
        on_decision: Callable[[NegotiationDecision], Awaitable[None] | None],
    ) -> bool:
        """Schedule asynchronous non-blocking negotiation via asyncio.create_task()."""
        if not self.should_negotiate(candidate, tick):
            return False

        pair = self._pair_key(candidate.drone_a_id, candidate.drone_b_id)
        self._inflight_pairs.add(pair)
        self._last_pair_tick[pair] = tick

        async def _runner() -> None:
            try:
                decision = await self.negotiate(candidate, vertiports, tick)
                result = on_decision(decision)
                if asyncio.iscoroutine(result):
                    await result
            finally:
                self._inflight_pairs.discard(pair)

        task = asyncio.create_task(_runner())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return True


_default_broker = AirspaceBroker()


async def negotiate_conflict_async(
    candidate: ContentionCandidate,
    vertiports: Iterable[Vertiport],
    tick: int,
    broker: Optional[AirspaceBroker] = None,
) -> Dict[str, object]:
    """Async entrypoint returning strict 5-key JSON broker dict without blocking caller."""
    active_broker = broker or _default_broker
    decision = await active_broker.negotiate(candidate, vertiports, tick)
    return {
        "winner_id": decision.winner_id,
        "yielding_id": decision.yielding_id,
        "agreed_action": decision.agreed_action,
        "credit_transfer": float(decision.credit_transfer),
        "radio_transcript": decision.radio_transcript,
    }
