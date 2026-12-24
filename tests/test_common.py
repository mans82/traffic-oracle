from pathlib import Path

from traffic_oracle.common import read_json, write_json


def test_read_json_missing_file_returns_empty(tmp_path: Path):
    assert read_json(tmp_path / "token-state.json") == {}


def test_read_json_empty_file_returns_empty(tmp_path: Path):
    path = tmp_path / "token-state.json"
    path.write_text("")
    assert read_json(path) == {}


def test_write_then_read_json_round_trips(tmp_path: Path):
    path = tmp_path / "token-state.json"
    write_json(path, {"snapp_access": "a", "snapp_refresh": "b"})
    assert read_json(path) == {"snapp_access": "a", "snapp_refresh": "b"}
