FROM python:3.11-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Installation des dépendances système légères pour PDF et images
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/
RUN pip install --no-cache-dir --timeout=120 --retries=10 -r requirements.txt \
    && pip install --no-cache-dir fastapi uvicorn minio psycopg2-binary sqlalchemy
    
COPY . /app/

EXPOSE 8000

CMD ["uvicorn", "docker.app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]

