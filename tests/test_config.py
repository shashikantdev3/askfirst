from app.config import ROOT, load_settings


def test_settings_load_from_toml_without_cloud():
    s = load_settings()
    assert s.live_model  # set in askfirst.toml, not in code
    assert s.pending_ttl_seconds == 60
    assert s.store in ("memory", "firestore")


def test_env_overrides_toml(monkeypatch):
    monkeypatch.setenv("ASKFIRST_LIVE_LOCATION", "us-central1")
    monkeypatch.setenv("ASKFIRST_PENDING_TTL", "30")
    s = load_settings()
    assert s.live_location == "us-central1"
    assert s.pending_ttl_seconds == 30.0


def test_the_deployed_text_agent_keeps_nothing_running_while_idle():
    import json

    path = ROOT / "agent_engine" / "askfirst" / ".agent_engine_config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    assert config["min_instances"] == 0 and config["max_instances"] == 1
    assert config["resource_limits"] == {"cpu": "1", "memory": "2Gi"}
