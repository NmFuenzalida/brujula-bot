"""Cliente mínimo de Google Calendar. Solo crea eventos.

Autentica con una cuenta de servicio: una identidad robot de Google Cloud cuya
credencial no caduca nunca. El dueño comparte su calendario personal con el
correo de la cuenta de servicio y el bot escribe ahí.

Se eligió esto sobre OAuth de usuario porque publicar una app OAuth exige
página principal, política de privacidad y dominio verificado; sin publicar,
Google caduca el refresh token cada 7 días. La cuenta de servicio no pasa por
la pantalla de consentimiento y no tiene ninguno de esos requisitos.

ponytail: una sola cuenta, la del dueño. Multiusuario exige OAuth Web con
/conectar_calendar y token por usuario (el plan está en TASKS.md).
"""

import base64
import json
import logging
import time
import urllib.parse
from datetime import UTC, datetime, timedelta

logger = logging.getLogger(__name__)

TOKEN_URL = "https://oauth2.googleapis.com/token"
CALENDAR_URL = "https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events"
SCOPE = "https://www.googleapis.com/auth/calendar.events"
JWT_GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"

# Access token cacheado en memoria: dura 1 hora y se pide uno nuevo al vencer.
_token: str | None = None
_token_expires_at: datetime = datetime.min.replace(tzinfo=UTC)


class CalendarError(Exception):
    """Fallo controlado de Google Calendar. El caller decide qué responder."""


def is_configured() -> bool:
    from app.config import settings

    return bool(settings.google_service_account_json and settings.google_calendar_id)


def _service_account_info() -> dict:
    """La llave JSON de la cuenta de servicio, acepte texto plano o base64.

    Pegar JSON multilínea en un panel de variables de entorno se corrompe con
    facilidad; base64 lo evita. Se aceptan ambos para no obligar a un formato.
    """
    from app.config import settings

    raw = settings.google_service_account_json.strip()
    if not raw.startswith("{"):
        try:
            # ValueError cubre binascii.Error y el texto no-ASCII, que b64decode
            # rechaza con un ValueError pelado.
            raw = base64.b64decode(raw).decode()
        except (ValueError, UnicodeDecodeError) as e:
            raise CalendarError("GOOGLE_SERVICE_ACCOUNT_JSON ilegible") from e
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise CalendarError("GOOGLE_SERVICE_ACCOUNT_JSON no es JSON válido") from e


def _access_token() -> str:
    """Access token válido, firmando un JWT nuevo cuando el anterior vence."""
    global _token, _token_expires_at

    import httpx
    from google.auth import crypt, jwt

    if _token and datetime.now(UTC) < _token_expires_at:
        return _token

    if not is_configured():
        raise CalendarError("Google Calendar no está configurado")

    info = _service_account_info()
    now = int(time.time())
    assertion = jwt.encode(
        crypt.RSASigner.from_service_account_info(info),
        {
            "iss": info["client_email"],
            "scope": SCOPE,
            "aud": TOKEN_URL,
            # iat 60 s atrás y exp a 50 min: Google exige menos de 60 minutos y
            # rechaza tokens nacidos en el futuro. El margen absorbe la deriva
            # normal del reloj; un desfase grande igual falla, y debe hacerlo.
            "iat": now - 60,
            "exp": now + 3000,
        },
    # decode(): jwt.encode devuelve bytes y Google responde un
    # "invalid_request" opaco si el assertion viaja como bytes.
    ).decode()

    try:
        response = httpx.post(
            TOKEN_URL,
            data={"grant_type": JWT_GRANT, "assertion": assertion},
            timeout=15,
        )
    except httpx.HTTPError as e:
        logger.warning("event=gcal_token_network_error detail=%s", type(e).__name__)
        raise CalendarError("Google no disponible (red/timeout)") from e

    if response.status_code != 200:
        # 400 invalid_grant suele ser el reloj desfasado o una llave revocada.
        # Google explica el motivo en el cuerpo y sin eso el error es indepurable.
        detalle = " ".join(response.text[:200].split())
        logger.warning(
            "event=gcal_token_http_error status=%s detail=%s", response.status_code, detalle
        )
        raise CalendarError(f"Google OAuth HTTP {response.status_code}: {detalle}")

    payload = response.json()
    _token = payload["access_token"]
    # 60 s de margen para no usar un token que vence en pleno request.
    _token_expires_at = datetime.now(UTC) + timedelta(seconds=int(payload["expires_in"]) - 60)
    return _token


def create_event(summary: str, start: datetime, user_tz: str, duration_minutes: int) -> str:
    """Crea el evento y devuelve su enlace. Lanza CalendarError ante cualquier fallo."""
    import httpx

    from app.config import settings

    end = start + timedelta(minutes=duration_minutes)
    url = CALENDAR_URL.format(calendar_id=urllib.parse.quote(settings.google_calendar_id))
    body = {
        "summary": summary,
        "start": {"dateTime": start.isoformat(), "timeZone": user_tz},
        "end": {"dateTime": end.isoformat(), "timeZone": user_tz},
    }

    try:
        response = httpx.post(
            url,
            headers={"authorization": f"Bearer {_access_token()}"},
            json=body,
            timeout=15,
        )
    except httpx.HTTPError as e:
        logger.warning("event=gcal_create_network_error detail=%s", type(e).__name__)
        raise CalendarError("Google no disponible (red/timeout)") from e

    if response.status_code not in (200, 201):
        # 404 = el calendario no está compartido con la cuenta de servicio.
        logger.warning("event=gcal_create_http_error status=%s", response.status_code)
        raise CalendarError(f"Google Calendar HTTP {response.status_code}")

    return response.json().get("htmlLink", "")


def reminder_time(start: datetime, lead_days: int) -> datetime | None:
    """Cuándo avisar por Telegram: `lead_days` antes del evento.

    Devuelve None si ese momento ya pasó (evento demasiado próximo): en ese caso
    no se crea recordatorio porque el usuario acaba de agendarlo.
    """
    remind_at = start - timedelta(days=lead_days)
    return remind_at if remind_at > datetime.now(UTC) else None
