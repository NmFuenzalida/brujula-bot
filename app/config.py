from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    telegram_bot_token: str
    database_url: str
    default_timezone: str = "America/Santiago"
    app_env: str = "development"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-20b"
    # Modelos de razonamiento (gpt-oss) requieren low|medium|high. Vacio = no se envia.
    groq_reasoning_effort: str = "low"
    groq_whisper_model: str = "whisper-large-v3-turbo"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash-lite"
    # Minutos que vive una aclaración pendiente antes de expirar
    pending_action_ttl_minutes: int = 15
    # Rate limit por usuario: mensajes que disparan LLM/Whisper por minuto
    max_messages_per_minute: int = 8
    # Whitelist: IDs de Telegram separados por coma ("111,222"). Vacío = bot abierto.
    allowed_user_ids: str = ""
    # Horas sin acción tras una notificación para registrar reminder_missed
    reminder_missed_after_hours: int = 2
    # Insistencia: si el usuario ignora un recordatorio (no toca ningún botón),
    # se reenvía cada `reminder_renotify_minutes` hasta `reminder_max_renotifications`
    # veces más, luego se detiene (la tarea sigue en /pendientes).
    reminder_renotify_minutes: int = 30
    reminder_max_renotifications: int = 3
    # Safety reconciliation for the scheduler. Reminders run at their exact time;
    # this hourly query only restores jobs lost after a process restart.
    reminder_reconciliation_minutes: int = 60
    # Horario flexible: hora que se usa cuando el usuario no da una exacta
    # ("hoy", "mañana", "durante el día", "más tarde", "cuando puedas").
    # Nunca se aplica en silencio: la confirmación dice qué hora quedó.
    flexible_reminder_hour: int = 18
    # Botones de "posponer" del recordatorio, en minutos. Además se agrega "Mañana".
    # Desde .env se pasa como JSON: POSTPONE_OPTIONS_MINUTES=[15,60,180]
    postpone_options_minutes: list[int] = [15, 60, 180]
    # Resúmenes diarios: clima de hoy + tareas (mañana) y clima de mañana (noche).
    morning_briefing_hour: int = 7
    night_briefing_hour: int = 21
    # Duración máxima aceptada de un audio (segundos)
    voice_max_duration_seconds: int = 120
    # Límites de referencia del free tier para /uso (ajustables si Groq los cambia)
    groq_daily_request_limit: int = 1000
    groq_daily_token_limit: int = 100_000
    whisper_daily_request_limit: int = 2000
    neon_storage_limit_mb: int = 500
    neon_compute_limit_cu_hours: int = 100
    neon_api_key: str = ""
    neon_project_id: str = ""
    # Google Calendar. Vacío = la función queda apagada y el bot lo dice.
    # Llave JSON de la cuenta de servicio (texto plano o base64).
    google_service_account_json: str = ""
    # Calendario donde escribir: tu correo de Gmail, compartido con la cuenta
    # de servicio con permiso "Hacer cambios en los eventos".
    google_calendar_id: str = ""
    # Días de anticipación del aviso por Telegram antes del evento.
    google_calendar_lead_days: int = 2
    # Duración asumida de una cita cuando el usuario no la indica.
    google_event_duration_minutes: int = 60

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


# Instancia única importable desde cualquier módulo
settings = Settings()
