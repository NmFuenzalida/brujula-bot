"""Tests del parser LLM y el contrato, con Groq mockeado (sin red real)."""

import json

import pytest

from app.schemas.parsed_intent import ParsedIntent
from app.services import parser_llm
from app.services.llm_client import LLMError


def _mock_groq(monkeypatch, payload: dict):
    monkeypatch.setattr(parser_llm, "call_groq", lambda *a, **k: json.dumps(payload))


def test_contrato_valido_crea_intent(monkeypatch):
    _mock_groq(
        monkeypatch,
        {
            "intent": "create_reminder",
            "task": "comprar pan",
            "datetime_text": "mañana a las 18:00",
            "needs_clarification": False,
            "missing_fields": [],
            "clarification_question": None,
        },
    )
    result = parser_llm.parse_message("recuérdame comprar pan mañana a las 18")
    assert isinstance(result, ParsedIntent)
    assert result.intent == "create_reminder"
    assert result.task == "comprar pan"


def test_falta_hora_necesita_aclaracion(monkeypatch):
    _mock_groq(
        monkeypatch,
        {
            "intent": "create_reminder",
            "task": "comprar pan",
            "datetime_text": None,
            "needs_clarification": True,
            "missing_fields": ["scheduled_at"],
            "clarification_question": "¿A qué hora?",
        },
    )
    result = parser_llm.parse_message("recuérdame comprar pan después de almorzar")
    assert result.needs_clarification is True
    assert result.datetime_text is None


def test_json_invalido_lanza_llmerror(monkeypatch):
    monkeypatch.setattr(parser_llm, "call_groq", lambda *a, **k: "no soy json")
    with pytest.raises(LLMError):
        parser_llm.parse_message("hola")


def test_intent_fuera_de_contrato_lanza_llmerror(monkeypatch):
    _mock_groq(monkeypatch, {"intent": "borrar_todo", "task": "x"})
    with pytest.raises(LLMError):
        parser_llm.parse_message("borra todo")


def test_errores_http_propagan_llmerror(monkeypatch):
    for status in (401, 404, 429, 500):
        def boom(*a, _s=status, **k):
            raise LLMError(f"Groq HTTP {_s}", status=_s)

        monkeypatch.setattr(parser_llm, "call_groq", boom)
        with pytest.raises(LLMError) as exc:
            parser_llm.parse_message("hola")
        assert exc.value.status == status
