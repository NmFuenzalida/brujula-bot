import json

from app.services import neon_usage_service


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


def test_compute_seconds_are_converted_to_cu_hours(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["authorization"] = request.headers["Authorization"]
        captured["timeout"] = timeout
        return FakeResponse({"project": {"cpu_used_sec": 18_000}})

    monkeypatch.setattr(neon_usage_service.urllib.request, "urlopen", fake_urlopen)

    result = neon_usage_service.get_project_compute_hours("secret", "project/id")

    assert result == 5
    assert captured == {"authorization": "Bearer secret", "timeout": 10}


def test_missing_compute_metric_raises(monkeypatch):
    monkeypatch.setattr(
        neon_usage_service.urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse({"project": {}}),
    )

    try:
        neon_usage_service.get_project_compute_hours("secret", "project")
    except neon_usage_service.NeonUsageError as error:
        assert "cpu_used_sec" in str(error)
    else:
        raise AssertionError("Expected NeonUsageError")
