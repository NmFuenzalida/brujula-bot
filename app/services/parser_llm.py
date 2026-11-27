"""Extracción de intención vía Groq, validada contra el contrato ParsedIntent.

El LLM solo INTERPRETA y propone JSON. El backend valida y resuelve la fecha.
Una única llamada Groq por mensaje para minimizar tokens.
"""

import json
import logging

from pydantic import ValidationError

from app.schemas.parsed_intent import ParsedIntent
from app.services.llm_client import LLMError, call_groq

logger = logging.getLogger(__name__)

# Prompt compacto: instrucciones mínimas, salida JSON estricta.
SYSTEM_PROMPT = (
    "Eres el parser de un asistente personal en español chileno. "
    "Clasifica el mensaje y devuelve SOLO JSON con estas claves: "
    'intent (uno de: "create_reminder", "create_calendar_event", "create_expense", '
    '"list_tasks", "query_expenses", "cancel", "chitchat", "unknown"), '
    "task (string con la tarea del recordatorio, o null), "
    "datetime_text (la expresión temporal tal cual la escribió el usuario, o null), "
    'recurrence ("daily", "weekly" o "monthly" SOLO si el usuario dice explícitamente '
    "'todos los/las...' o 'cada...' (todos los lunes, cada semana, todos los meses). "
    "'el lunes' o 'el 5' sin esas palabras es UNA sola vez: recurrence=null), "
    "needs_clarification (bool), "
    "missing_fields (lista; usa [\"scheduled_at\"] si falta la hora), "
    "clarification_question (pregunta breve por el dato faltante, o null), "
    'scope (solo para list_tasks: "today", "tomorrow" o "all"; o null), '
    "amount (monto del gasto en pesos chilenos como ENTERO, o null), "
    "category (categoría del gasto: comida, transporte, salud, hogar, ocio, servicios, otros; o null), "
    "description (qué se compró, o null). "
    "Reglas recordatorio: si pide recordar algo sin hora resoluble, intent=create_reminder, "
    "needs_clarification=true. "
    "Una frase corta y accionable en imperativo o infinitivo también es create_reminder "
    "aunque NO diga 'recuérdame' ('pasar medicamento a las 10', 'descargar emulador de PS2 "
    "o FIFA a las 10', 'comprar pan mañana'): en task deja la acción completa y en "
    "datetime_text la expresión temporal. Si esa frase accionable no trae ninguna "
    "referencia temporal ('descargar emulador de PS2 o FIFA'), sigue siendo "
    "create_reminder con datetime_text=null y needs_clarification=true. "
    "Las expresiones vagas de tiempo ('hoy', 'mañana', 'durante el día', 'más tarde', "
    "'cuando puedas') van TAL CUAL en datetime_text: el backend las resuelve. "
    "Si es recurrente, en datetime_text deja solo la primera "
    "ocurrencia (ej: 'todos los meses el 5 a las 10' -> datetime_text='el 5 a las 10', "
    "recurrence='monthly'; 'todos los lunes a las 9' -> datetime_text='el lunes a las 9', "
    "recurrence='weekly'). "
    "Reglas calendario: si pide AGENDAR algo en el calendario o menciona una cita, "
    "reunión, hora médica, consulta o entrevista, intent=create_calendar_event y en "
    "task deja el título del evento (ej: 'agenda la cita del dentista el jueves a las 10' "
    "-> task='cita del dentista', datetime_text='el jueves a las 10'). Si solo dice "
    "'recuérdame' algo cotidiano sin cita, es create_reminder. Un evento de calendario "
    "nunca es recurrente: recurrence=null. "
    "Reglas gasto: si dice que gastó/pagó/compró dinero, intent=create_expense. "
    "Convierte montos chilenos a entero: 'una luca'=1000, 'X lucas'=X*1000, 'X mil'=X*1000, "
    "'8 palos'=8000000. Infiere category según la descripción. "
    "Reglas consulta: si pregunta qué tareas/recordatorios/pendientes tiene "
    "(qué tengo hoy, qué viene mañana, mis pendientes), intent=list_tasks con scope. "
    "Si pregunta cuánto ha gastado o pide resumen de gastos, intent=query_expenses. "
    "Si dice cancelar/olvídalo/déjalo/no importa, intent=cancel. "
    "Si es saludo o charla breve (hola, gracias, cómo estás), intent=chitchat. "
    "NUNCA conviertas en tarea una pregunta informativa ('¿cómo descargo un emulador?', "
    "'¿qué es X?', '¿qué hora es?') ni un pedido que no puedo hacer (traducir, buscar en "
    "internet, poner música, escribir un correo): eso es unknown. "
    "Si pide algo que no calza con lo anterior, intent=unknown. No inventes horas ni montos."
)


def parse_message(text: str) -> ParsedIntent:
    """Devuelve un ParsedIntent validado. Lanza LLMError si Groq falla."""
    raw = call_groq(SYSTEM_PROMPT, text)
    logger.info("event=llm_raw_response provider=groq len=%d", len(raw or ""))
    try:
        data = json.loads(raw)
        intent = ParsedIntent.model_validate(data)
    except (json.JSONDecodeError, ValidationError) as e:
        logger.warning("event=llm_contract_invalid detail=%s", type(e).__name__)
        raise LLMError("JSON del LLM no cumple el contrato", status=None) from e
    return intent
