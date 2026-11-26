# CareWatch

CareWatch es un sistema de detección de caídas mediante cámara, orientado al cuidado de adultos mayores. Su objetivo es brindar mayor seguridad y autonomía a las personas, notificando automáticamente a sus contactos de emergencia a través de Telegram.

Proyecto desarrollado para la materia Seminario de Integración Profesional de Ingeniería Informática en UADE.

## Requisitos

- Python
- Docker Desktop
- Cámara web

## Instalación

1. Copiar `servidor/.env.example` a `servidor/.env` y completar
   `POSTGRES_USER`, `POSTGRES_PASSWORD` y `JWT_SECRET` con valores propios.
   El secreto JWT debe contener al menos 32 bytes aleatorios; se puede generar
   localmente con `python -B -c "import secrets; print(secrets.token_hex(32))"`.
   Para enviar alertas, configurar también `TELEGRAM_BOT_TOKEN` con el token del bot.
   No compartir ni publicar los archivos `.env`.
2. Abrir Docker Desktop y ejecutar `servidor/setup.bat`.
3. Ejecutar `cliente/setup.bat`. Para el servidor local, el ejemplo del cliente
   utiliza `API_URL=http://localhost:8000`.
4. Descargar el modelo MediaPipe Pose Landmarker Lite en
   `cliente/models/pose_landmarker_lite.task`. Desde la raíz del repositorio,
   en PowerShell:

   ```powershell
   New-Item -ItemType Directory -Force cliente/models
   Invoke-WebRequest -Uri "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task" -OutFile cliente/models/pose_landmarker_lite.task
   ```

El modelo y los videos de prueba no se incluyen en Git. Los BAT usan rutas relativas
y no sobrescriben un `.env` existente. El cliente utiliza `.venv/` en la raíz;
el servidor funciona mediante Docker Compose. Más información del modelo en la
[documentación oficial de MediaPipe](https://developers.google.com/edge/mediapipe/solutions/vision/pose_landmarker#models).

## Ejecución

1. Abrir Docker Desktop.
2. Ejecutar `servidor/start.bat`.
3. Ejecutar `cliente/start.bat`.
