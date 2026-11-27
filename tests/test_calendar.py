"""Tests de Google Calendar: anticipación del aviso y lectura de la credencial.

Sin red real: se genera una llave RSA de juguete para firmar.
"""

import base64
import json
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.services import google_calendar
from app.services.google_calendar import CalendarError, reminder_time

# --- Aviso previo ---


def test_avisa_con_los_dias_de_anticipacion_pedidos():
    start = datetime.now(UTC) + timedelta(days=10)
    assert reminder_time(start, lead_days=2) == start - timedelta(days=2)


def test_sin_aviso_si_el_evento_cae_dentro_de_la_ventana():
    # Cita en 1 día con anticipación de 2: el aviso caería en el pasado.
    start = datetime.now(UTC) + timedelta(days=1)
    assert reminder_time(start, lead_days=2) is None


def test_sin_aviso_en_el_borde_exacto():
    start = datetime.now(UTC) + timedelta(days=2)
    assert reminder_time(start, lead_days=2) is None


def test_lead_cero_avisa_a_la_hora_del_evento():
    start = datetime.now(UTC) + timedelta(days=5)
    assert reminder_time(start, lead_days=0) == start


# --- Credencial de la cuenta de servicio ---


@pytest.fixture
def llave_falsa() -> dict:
    """Un JSON de cuenta de servicio con forma real y una llave RSA generada."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    return {
        "type": "service_account",
        "client_email": "brujula@proyecto.iam.gserviceaccount.com",
        "private_key": pem,
        "private_key_id": "abc123",
        "token_uri": google_calendar.TOKEN_URL,
    }


def _configurar(monkeypatch, valor: str) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "google_service_account_json", valor)
    monkeypatch.setattr(settings, "google_calendar_id", "yo@gmail.com")


def test_acepta_la_llave_como_json_plano(monkeypatch, llave_falsa):
    _configurar(monkeypatch, json.dumps(llave_falsa))
    assert google_calendar._service_account_info()["client_email"] == llave_falsa["client_email"]


def test_acepta_la_llave_en_base64(monkeypatch, llave_falsa):
    codificada = base64.b64encode(json.dumps(llave_falsa).encode()).decode()
    _configurar(monkeypatch, codificada)
    assert google_calendar._service_account_info()["client_email"] == llave_falsa["client_email"]


def test_llave_corrupta_lanza_error_controlado(monkeypatch):
    _configurar(monkeypatch, "esto no es json ni base64 válido {{{")
    with pytest.raises(CalendarError):
        google_calendar._service_account_info()


def test_la_llave_sirve_para_firmar(monkeypatch, llave_falsa):
    """Si google-auth no puede firmar con este JSON, el bot nunca obtendría token."""
    from google.auth import crypt, jwt

    _configurar(monkeypatch, json.dumps(llave_falsa))
    info = google_calendar._service_account_info()
    firmado = jwt.encode(crypt.RSASigner.from_service_account_info(info), {"iss": "x"})
    assert firmado.count(b".") == 2  # header.payload.firma


def test_sin_configurar_no_esta_activo(monkeypatch):
    _configurar(monkeypatch, "")
    assert google_calendar.is_configured() is False
