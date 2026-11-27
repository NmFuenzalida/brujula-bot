"""Clima vía Open-Meteo. Sin API key, sin registro, gratis.

Llamadas HTTP directas (no usa el LLM → cero tokens), con el mismo estilo de
urllib + errores tipados que app/services/llm_client.py. Una sola llamada de
forecast trae hoy y mañana, así que sirve para el resumen matinal y el nocturno.
"""

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

logger = logging.getLogger(__name__)

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"

_TIMEOUT = 10

# Open-Meteo a veces va detrás de Cloudflare; un User-Agent de navegador evita 403
# (mismo motivo que en llm_client).
_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"

# Código WMO de Open-Meteo -> (emoji, descripción en español). Agrupado para no
# enumerar los 100 valores; cubre lo común en Chile.
_WMO = {
    0: ("☀️", "despejado"),
    1: ("🌤️", "mayormente despejado"),
    2: ("⛅", "parcialmente nublado"),
    3: ("☁️", "nublado"),
    45: ("🌫️", "neblina"),
    48: ("🌫️", "neblina con escarcha"),
    51: ("🌦️", "llovizna ligera"),
    53: ("🌦️", "llovizna"),
    55: ("🌧️", "llovizna intensa"),
    61: ("🌦️", "lluvia ligera"),
    63: ("🌧️", "lluvia"),
    65: ("🌧️", "lluvia intensa"),
    66: ("🌧️", "lluvia helada"),
    67: ("🌧️", "lluvia helada intensa"),
    71: ("🌨️", "nieve ligera"),
    73: ("🌨️", "nieve"),
    75: ("❄️", "nieve intensa"),
    80: ("🌦️", "chubascos"),
    81: ("🌧️", "chubascos"),
    82: ("⛈️", "chubascos fuertes"),
    95: ("⛈️", "tormenta"),
    96: ("⛈️", "tormenta con granizo"),
    99: ("⛈️", "tormenta fuerte con granizo"),
}


class WeatherError(Exception):
    """Fallo controlado del clima (red, HTTP o respuesta inesperada)."""


@dataclass
class DayForecast:
    t_min: float
    t_max: float
    precip_prob: int  # probabilidad de precipitación (%)
    code: int

    @property
    def emoji(self) -> str:
        return _WMO.get(self.code, ("🌡️", "—"))[0]

    @property
    def description(self) -> str:
        return _WMO.get(self.code, ("", "tiempo variable"))[1]


@dataclass
class Place:
    name: str
    lat: float
    lon: float


def _get_json(url: str, params: dict) -> dict:
    full = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(full, headers={"user-agent": _USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        logger.warning("event=weather_http_error status=%s", e.code)
        raise WeatherError(f"Open-Meteo HTTP {e.code}") from e
    except (urllib.error.URLError, TimeoutError) as e:
        logger.warning("event=weather_network_error detail=%s", type(e).__name__)
        raise WeatherError("Open-Meteo no disponible (red/timeout)") from e
    except (ValueError, json.JSONDecodeError) as e:
        logger.warning("event=weather_decode_error detail=%s", type(e).__name__)
        raise WeatherError("Respuesta de Open-Meteo ilegible") from e


def geocode(query: str) -> Place | None:
    """Convierte un nombre de lugar en coordenadas. None si no se encuentra."""
    data = _get_json(
        GEOCODING_URL,
        {"name": query, "count": 1, "language": "es", "format": "json"},
    )
    results = data.get("results")
    if not results:
        return None
    top = results[0]
    # Nombre legible: "Valparaíso, Región de Valparaíso" cuando hay admin1.
    name = top.get("name", query)
    admin1 = top.get("admin1")
    label = f"{name}, {admin1}" if admin1 and admin1 != name else name
    return Place(name=label, lat=float(top["latitude"]), lon=float(top["longitude"]))


def get_forecast(lat: float, lon: float, tz: str) -> tuple[DayForecast, DayForecast]:
    """Devuelve (hoy, mañana). Una sola llamada con forecast_days=2."""
    data = _get_json(
        FORECAST_URL,
        {
            "latitude": lat,
            "longitude": lon,
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weathercode",
            "timezone": tz,
            "forecast_days": 2,
        },
    )
    try:
        daily = data["daily"]
        days = [
            DayForecast(
                t_min=daily["temperature_2m_min"][i],
                t_max=daily["temperature_2m_max"][i],
                precip_prob=int(daily["precipitation_probability_max"][i] or 0),
                code=int(daily["weathercode"][i]),
            )
            for i in (0, 1)
        ]
    except (KeyError, IndexError, TypeError, ValueError) as e:
        logger.warning("event=weather_shape_error")
        raise WeatherError("Estructura de Open-Meteo inesperada") from e
    return days[0], days[1]


def format_day(day: DayForecast) -> str:
    """Línea compacta: '⛅ parcialmente nublado · 8°/19° · lluvia 20%'."""
    return (
        f"{day.emoji} {day.description} · "
        f"{round(day.t_min)}°/{round(day.t_max)}° · "
        f"lluvia {day.precip_prob}%"
    )
