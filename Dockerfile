FROM python:3.11-slim

WORKDIR /app

# System dependencies for PostgreSQL/psycopg.
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .

RUN pip install --no-cache-dir -e .

COPY . .

CMD ["python", "-m", "app.main"]
