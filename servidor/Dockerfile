FROM python:3.12.16-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

COPY requirements.txt .
RUN python -B -m pip install --no-cache-dir -r requirements.txt
COPY api.py auth.py database.py telegram.py notificaciones.py schema.sql ./

USER 10001:10001
EXPOSE 8000
CMD ["python", "-B", "-m", "uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-proxy-headers"]
