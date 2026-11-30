from __future__ import annotations
"""Tests for AirspaceBroker (Gemini + deterministic fallback) and FastAPI WebSocket/REST endpoints."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from agents import AirspaceBroker, VALID_ACTIONS, negotiate_conflict_async
from main import app, hub
from models import ContentionCandidate, DroneState, MISSION_CARGO, MISSION_MEDICAL, Vertiport


def _sample_candidate() -> ContentionCandidate:
    d_a = DroneState(
        id="EV-00",
        pos=(18, 3, 20),
        goal=(34, 3, 34),
        soc=85.0,
        mission_priority=MISSION_MEDICAL,
        mission_label="Medical Organ",
    )
    d_b = DroneState(
        id="EV-04",
        pos=(19, 3, 20),
        goal=(5, 3, 5),
        soc=24.0,
        mission_priority=MISSION_CARGO,
        mission_label="Standard Cargo",
    )
    return ContentionCandidate(
        drone_a_id="EV-00",
        drone_b_id="EV-04",
        voxel=(19, 3, 20),
        urgency_a=10.34,
        urgency_b=9.66,
        reason="close_urgency_tie",
        drones_snapshot=[d_a, d_b],
    )


@pytest.mark.asyncio
async def test_broker_deterministic_fallback_schema():
    broker = AirspaceBroker(api_key="")
    assert not broker.llm_enabled
    vertiports = [Vertiport(id="VP-NW", name="North-West", pos=(5, 3, 5))]
    decision = await broker.negotiate(_sample_candidate(), vertiports, tick=5)

    assert decision.source == "deterministic_fallback"
    assert decision.winner_id == "EV-00"
    assert decision.yielding_id == "EV-04"
    assert decision.agreed_action in VALID_ACTIONS
    assert 5.0 <= decision.credit_transfer <= 25.0
    assert "EV-04" in decision.radio_transcript

    strict_dict = await negotiate_conflict_async(_sample_candidate(), vertiports, tick=6, broker=broker)
    assert set(strict_dict.keys()) == {
        "winner_id",
        "yielding_id",
        "agreed_action",
        "credit_transfer",
        "radio_transcript",
    }


@pytest.mark.asyncio
async def test_broker_gemini_success_and_error_fallback():
    broker = AirspaceBroker(api_key="fake-test-key", model="gemini-2.5-flash")
    assert broker.llm_enabled
    vertiports = [Vertiport(id="VP-NW", name="North-West", pos=(5, 3, 5))]

    gemini_payload = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(
                                {
                                    "winner_id": "EV-00",
                                    "yielding_id": "EV-04",
                                    "agreed_action": "reroute_altitude_up",
                                    "credit_transfer": 12.5,
                                    "radio_transcript": "EV-04 climbing to 40m to yield corridor to Medical EV-00 for 12.5 credits.",
                                }
                            )
                        }
                    ]
                }
            }
        ]
    }
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = gemini_payload

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value.post = AsyncMock(return_value=mock_resp)

    with patch("agents.httpx.AsyncClient", return_value=mock_client):
        decision = await broker.negotiate(_sample_candidate(), vertiports, tick=10)

    assert decision.source == "gemini:gemini-2.5-flash"
    assert decision.agreed_action == "reroute_altitude_up"
    assert decision.credit_transfer == 12.5

    # Verify graceful fallback on HTTP failure
    failing_client = AsyncMock()
    failing_client.__aenter__.return_value.post = AsyncMock(side_effect=RuntimeError("API down"))
    with patch("agents.httpx.AsyncClient", return_value=failing_client):
        fallback_decision = await broker.negotiate(_sample_candidate(), vertiports, tick=11)

    assert fallback_decision.source == "deterministic_fallback"
    assert fallback_decision.winner_id == "EV-00"


def test_broker_cooldown_deduplication():
    broker = AirspaceBroker(api_key="", cooldown_ticks=6)
    cand = _sample_candidate()
    assert broker.should_negotiate(cand, current_tick=1)
    broker._last_pair_tick[broker._pair_key("EV-00", "EV-04")] = 1
    assert not broker.should_negotiate(cand, current_tick=4)
    assert broker.should_negotiate(cand, current_tick=8)


def test_rest_and_websocket_protocol():
    with TestClient(app) as client:
        # HTML preview UI served cleanly
        home = client.get("/")
        assert home.status_code == 200
        assert "eVTOL 4D Corridor Simulator" in home.text

        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        # Chaos endpoints
        storm_res = client.post("/api/chaos/storm", json={"center_x": 20, "center_z": 20, "radius_cells": 5.0})
        assert storm_res.status_code == 200
        assert storm_res.json()["storm"]["center_x"] == 20

        med_res = client.post("/api/chaos/medical")
        assert med_res.status_code == 200
        assert med_res.json()["drone"]["mission_priority"] == 10.0

        clear_res = client.delete("/api/chaos/storms")
        assert clear_res.status_code == 200

        # Godot WebSocket protocol (/ws)
        with client.websocket_connect("/ws") as ws:
            ws.send_text(json.dumps({"type": "init_obstacles", "obstacles": [[10, 1, 10], [10, 2, 10]]}))
            ack = json.loads(ws.receive_text())
            assert ack == {"type": "init_ack", "obstacle_count": 2}

            ws.send_text(
                json.dumps(
                    {
                        "type": "state_sync",
                        "drones": [
                            {"id": "EV-00", "pos": [12, 3, 12], "goal": [16, 3, 12], "soc": 90.0, "mission_priority": 10.0},
                            {"id": "EV-01", "pos": [13, 3, 12], "goal": [11, 3, 12], "soc": 80.0, "mission_priority": 1.0},
                        ],
                    }
                )
            )
            upd = json.loads(ws.receive_text())
            assert upd["type"] == "routes_update"
            assert "collisions_prevented" in upd["metrics"]
            assert "storm_active" in upd["metrics"]
            assert "active_brokers" in upd["metrics"]
            assert "active_storm_voxels" in upd["metrics"]
            assert "active_negotiations" in upd["metrics"]
            assert "EV-00" in upd["routes"]
            assert "EV-01" in upd["routes"]
            # Hard safety: different next voxels at t+1 and no edge swap
            next_0 = tuple(upd["routes"]["EV-00"][1])
            next_1 = tuple(upd["routes"]["EV-01"][1])
            assert next_0 != next_1
            assert not (next_0 == (13, 3, 12) and next_1 == (12, 3, 12))

            ws.send_text(json.dumps({"type": "spawn_storm", "center": [20, 20], "radius": 6, "active": True}))
            storm_ack = json.loads(ws.receive_text())
            assert storm_ack["type"] == "storm_ack"
            assert storm_ack["active_storm_voxels"] > 0

            ws.send_text(json.dumps({"type": "spawn_storm", "center": [20, 20], "radius": 6, "active": False}))
            storm_cleared = json.loads(ws.receive_text())
            assert storm_cleared["type"] == "storm_cleared"
            assert storm_cleared["active_storm_voxels"] == 0

        # Browser dashboard WebSocket (/ws/dashboard)
        with client.websocket_connect("/ws/dashboard") as dash_ws:
            init_msg = json.loads(dash_ws.receive_text())
            assert init_msg["type"] == "world_init"
            assert init_msg["data"]["grid"]["x"] == 40
            dash_ws.send_text(json.dumps({"action": "spawn_storm", "center_x": 18, "center_z": 18}))
            snap_msg = json.loads(dash_ws.receive_text())
            assert snap_msg["type"] == "world_snapshot"
            assert len(snap_msg["data"]["storms"]) >= 1

        # Cleanup storms after test
        client.post("/api/sim/reset", json={"fleet_size": 12})
        assert len(hub.coordinator.storms) == 0
