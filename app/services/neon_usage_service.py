"""Consulta de consumo de Neon sin despertar el compute PostgreSQL."""

import json
import urllib.error
import urllib.parse
import urllib.request


class NeonUsageError(RuntimeError):
    pass


def get_project_compute_hours(api_key: str, project_id: str) -> float:
    """Devuelve las CU-hours acumuladas del periodo de facturacion vigente."""
    encoded_project = urllib.parse.quote(project_id, safe="")
    url = f"https://console.neon.tech/api/v2/projects/{encoded_project}"
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as e:
        raise NeonUsageError(f"Neon HTTP {e.code}") from e
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise NeonUsageError("No se pudo consultar el consumo de Neon") from e

    seconds = payload.get("project", {}).get("cpu_used_sec")
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
        raise NeonUsageError("Neon no devolvio cpu_used_sec")
    return max(float(seconds), 0.0) / 3600
