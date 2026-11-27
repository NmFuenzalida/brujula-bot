"""Contrato estructurado que el LLM debe devolver. El LLM propone; el backend valida."""

from typing import Literal

from pydantic import BaseModel, Field

# Intenciones permitidas. El backend rechaza cualquier otra.
# chitchat = saludo/charla amable; unknown = no encaja en ninguna función -> mostrar menú.
Intent = Literal[
    "create_reminder",
    "create_calendar_event",
    "create_expense",
    "list_tasks",
    "query_expenses",
    "cancel",
    "chitchat",
    "unknown",
]

class ParsedIntent(BaseModel):
    """Salida validada del parser. Nunca se confía en el LLM sin pasar por aquí."""

    intent: Intent
    # --- Recordatorios ---
    task: str | None = None
    # Texto temporal crudo ("mañana a las 18", "después de almorzar"). Lo resuelve el backend.
    datetime_text: str | None = None
    # "todos los meses" -> monthly, "todos los lunes" -> weekly, "todos los días" -> daily.
    # Validación blanda (como category): un valor inválido se descarta en el backend
    # en vez de rechazar el mensaje completo.
    recurrence: str | None = None
    needs_clarification: bool = False
    missing_fields: list[str] = Field(default_factory=list)
    clarification_question: str | None = None
    # --- Consultas (list_tasks): "today", "tomorrow" o "all" ---
    scope: str | None = None
    # --- Gastos ---
    amount: int | None = None  # monto en CLP, ya resuelto a entero (8 lucas -> 8000)
    category: str | None = None  # comida, transporte, etc. (inferido por el LLM)
    description: str | None = None  # qué se compró ("sushi")
