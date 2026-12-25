from __future__ import annotations

from tests.conftest import signed_headers


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_hmac_auth_rejects_missing_and_tampered_headers(client):
    assert client.get("/ide/workspaces").status_code == 401

    bad = signed_headers("user-1")
    bad["x-hermes-signature"] = "0" * 64
    assert client.get("/ide/workspaces", headers=bad).status_code == 401

    good = signed_headers("user-1", team_id="team-9")
    assert client.get("/ide/workspaces", headers=good).status_code == 200


def test_ws_token_issue_and_agent_pairing_lifecycle(client):
    headers = signed_headers("user-42")
    ws_tok = client.post("/ide/ws-token", headers=headers)
    assert ws_tok.status_code == 200
    body = ws_tok.json()
    assert "." in body["token"]

    pair_resp = client.post(
        "/ide/agents",
        headers=headers,
        json={"name": "Workstation", "authorized_folders": ["E:\\Fox"]},
    )
    assert pair_resp.status_code == 200
    created = pair_resp.json()
    assert created["token"].startswith("hla_")

    list_resp = client.get("/ide/agents", headers=headers)
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1
    assert list_resp.json()[0]["status"] == "offline"

    rev_resp = client.delete(f"/ide/agents/{created['id']}", headers=headers)
    assert rev_resp.status_code == 200
    assert rev_resp.json()["status"] == "revoked"


def test_workspace_crud_and_free_only_manual_guard(client):
    headers = signed_headers("user-99")
    ws_resp = client.post(
        "/ide/workspaces",
        headers=headers,
        json={"name": "Fox IDE", "root_path": "E:\\Fox"},
    )
    assert ws_resp.status_code == 200
    ws_id = ws_resp.json()["id"]

    # Attempting to manually pick a paid OpenRouter/OpenAI model is blocked
    paid_run = client.post(
        "/ide/runs",
        headers=headers,
        json={
            "workspace_id": ws_id,
            "prompt": "Fix bugs",
            "routing_mode": "manual",
            "selected_model_id": "openrouter:openai/gpt-4o",
        },
    )
    assert paid_run.status_code == 403

    # Listing free models returns only zero-cost verified entries
    models_resp = client.get("/ide/models", headers=headers)
    assert models_resp.status_code == 200
    models = models_resp.json()
    assert len(models) > 0
    assert all(
        m["free_tier_verified"] is True
        and m["input_cost_per_million"] == 0.0
        and m["output_cost_per_million"] == 0.0
        for m in models
    )
