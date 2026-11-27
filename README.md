# Brújula Bot

**Un asistente personal en Telegram para recordar tareas, consultar pendientes y llevar un registro de gastos.** Puedo escribir «recuérdame llevar el libro a la biblioteca el sábado» o mandar un audio. Si falta la hora, Brújula me la pregunta, conserva el día y me escribe cuando llega el momento.

Lo construí para usarlo en mi día a día y sigo afinando las conversaciones y los recordatorios. Está escrito en Python, funciona como un proceso en Railway y guarda los datos en PostgreSQL.

<img src="media/brujula-bot-telegram.png" width="420" alt="Captura real de Brújula Bot en Telegram. El bot confirma un recordatorio para las 12:00 y vuelve a mostrarlo en el resumen de la mañana junto al pronóstico.">

*Captura de uso real en Telegram. Un recordatorio creado de madrugada aparece en el resumen de las 07:00 junto al pronóstico.*

## Qué hace en la práctica

| Le digo | Qué pasa |
| --- | --- |
| «Recuérdame llevar el libro a la biblioteca el sábado» | Pregunta la hora. Con «11:00» conserva el sábado, guarda la tarea y programa el aviso. |
| «Recuérdame regar las plantas todos los lunes a las 9» | Envía un aviso con botones para completar, posponer o cancelar. Al completar una tarea recurrente, programa la siguiente ocurrencia. |
| «Gasté 8 lucas en almuerzo» | Registra $8.000 CLP con su descripción. «¿Cuánto he gastado?» muestra el resumen semanal. |
| «¿Qué tengo mañana?» | Consulta las tareas guardadas en mi zona horaria. |
| «Agenda una reunión el jueves a las 10» | Crea un evento en el calendario configurado y programa un aviso previo por Telegram. |

Con una ciudad configurada mediante `/ciudad`, el resumen de la mañana combina el clima con las tareas del día. También hay comandos directos como `/hoy`, `/pendientes`, `/gasto` y `/gastos_semana`.

## Cómo aplica conceptos de un agente

Brújula tiene autonomía acotada. El modelo interpreta el mensaje y propone una intención. Python valida los campos, elige la herramienta correspondiente y ejecuta una acción del conjunto que implementa el bot.

| Concepto | Implementación |
| --- | --- |
| **Entrada multimodal** | Telegram recibe texto y notas de voz. Whisper transcribe el audio y el texto sigue el mismo flujo. [Handlers](app/bot/handlers.py) · [Cliente de Groq](app/services/llm_client.py) |
| **Intención estructurada** | El modelo propone un objeto JSON con la intención y campos como tarea, expresión de tiempo o monto. Pydantic valida el contrato y un parser de reglas resuelve fechas. Si falla Groq, el parser puede rescatar recordatorios simples. [Parser LLM](app/services/parser_llm.py) · [Esquema](app/schemas/parsed_intent.py) · [Reglas](app/services/parser_service.py) |
| **Memoria de corto plazo** | Una aclaración pendiente conserva por usuario la tarea, la fecha parcial y la recurrencia durante 15 minutos por defecto. Así, «11:00» completa la solicitud que quedó pendiente. [Estado conversacional](app/services/pending_store.py) |
| **Herramientas y persistencia** | El backend crea o consulta tareas y gastos en PostgreSQL, o crea un evento en Google Calendar si está configurado. El clima se consulta en Open-Meteo. [Orquestación](app/services/task_service.py) · [Calendario](app/services/google_calendar.py) · [Clima](app/services/weather_service.py) |
| **Acción diferida y control del usuario** | El scheduler programa avisos y resúmenes, reconstruye los pendientes al arrancar y envía avisos con botones para completar, posponer o cancelar. [Scheduler](app/scheduler/jobs.py) · [Botones](app/bot/keyboards.py) |
| **Observabilidad** | Un registro de eventos conserva metadatos de uso para medir, por ejemplo, cuántos avisos se completan, se posponen o se ignoran. [Registro de eventos](app/services/event_log.py) |

## Ejecutar una instancia propia

Requiere Python 3.11 o superior. El ejemplo usa PostgreSQL local con Docker. También puedes usar una base PostgreSQL propia y configurar su `DATABASE_URL`.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
cp .env.example .env
docker compose up -d db
```

En PowerShell, activa el entorno con `.\.venv\Scripts\Activate.ps1` y copia la plantilla con `Copy-Item .env.example .env`.

En `.env`, agrega el token de un bot creado con BotFather y tu ID de Telegram en `ALLOWED_USER_IDS`. La plantilla ya incluye la conexión de desarrollo para Docker. Con `GROQ_API_KEY` se habilitan el parser LLM y la transcripción de audio. Para Calendar se configura una cuenta de servicio con acceso a un calendario propio. [Plantilla de entorno](.env.example) · [Crear un bot en Telegram](https://core.telegram.org/bots#how-do-i-create-a-bot)

Cuando PostgreSQL esté listo:

```bash
python -m alembic upgrade head
python -m app.main
```

Abre el chat de tu bot y envía `/start`. Prueba «Recuérdame comprar café en 2 minutos» para recorrer el flujo básico. Para desplegarlo, el [Dockerfile](Dockerfile) arranca el mismo proceso de polling. En Railway se configura una instancia con sus propias variables y se aplican las migraciones a su base antes de arrancarla. [Dockerfiles en Railway](https://docs.railway.com/builds/dockerfiles)

Las pruebas se pueden ejecutar con configuración ficticia y sin conectarse al bot. En las pruebas, el LLM y Telegram se simulan donde corresponde, y los modelos usan SQLite en memoria por defecto.

```bash
TELEGRAM_BOT_TOKEN=test DATABASE_URL=sqlite:///:memory: python -m pytest
```

En PowerShell, define `$env:TELEGRAM_BOT_TOKEN = 'test'` y `$env:DATABASE_URL = 'sqlite:///:memory:'` antes de ejecutar `python -m pytest`.

## Datos y estado del proyecto

Los recordatorios y gastos se guardan en PostgreSQL. Con Groq habilitado, el texto que requiere interpretación y las notas de voz que requieren transcripción se envían a ese proveedor. El registro de eventos conserva metadatos de las interacciones. Configura tus propias credenciales con la [plantilla de variables](.env.example). [Transcripción en Groq](https://console.groq.com/docs/speech-to-text)

El siguiente paso que más me interesa es pulir cómo pide aclaraciones cuando un mensaje es ambiguo. También queda por hacer que esas conversaciones pendientes sobrevivan a un reinicio y que cada usuario pueda conectar su propio calendario. Hoy el contexto de una aclaración vive en memoria y Calendar utiliza un único calendario configurado por instancia.
