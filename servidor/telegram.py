"""Envio HTTPS de texto a Telegram, sin SQL ni decisiones de alerta."""

from http.client import HTTPException, HTTPSConnection
import json
from math import isfinite
import re
import time

from database import leer_entorno


INTENTOS_MAXIMOS = 3
MAX_RESPUESTA_BYTES = 1024 * 1024
PATRON_USUARIO_TELEGRAM = r"[A-Za-z0-9_]{5,32}"


def _configuracion():
    valores = leer_entorno(("TELEGRAM_BOT_TOKEN", "TELEGRAM_TIMEOUT_S",
                           "TELEGRAM_OPERATION_TIMEOUT_S", "TELEGRAM_RETRY_WAIT_S"))
    token = valores["TELEGRAM_BOT_TOKEN"].strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("TELEGRAM_BOT_TOKEN tiene un formato invalido")
    tiempos = []
    for nombre in ("TELEGRAM_TIMEOUT_S", "TELEGRAM_OPERATION_TIMEOUT_S", "TELEGRAM_RETRY_WAIT_S"):
        try:
            valor = float(valores[nombre])
        except ValueError:
            raise ValueError(f"{nombre} debe ser un numero positivo y finito") from None
        if not isfinite(valor) or valor <= 0:
            raise ValueError(f"{nombre} debe ser un numero positivo y finito")
        tiempos.append(valor)
    return token, *tiempos


def construir_solicitud(chat_id, texto, telegram_username=None):
    solicitud = {"chat_id": chat_id, "text": texto}
    if telegram_username is not None:
        if not isinstance(telegram_username, str) or re.fullmatch(PATRON_USUARIO_TELEGRAM, telegram_username) is None:
            raise ValueError("Usuario de Telegram invalido: usar de 5 a 32 letras ASCII, digitos o guion bajo, sin @")
        solicitud["reply_markup"] = {"inline_keyboard": [[{
            "text": "Contactar por Telegram", "url": f"https://t.me/{telegram_username}",
        }]]}
    return solicitud


def _solicitar(token, solicitud, timeout_s, limite):
    conexion = HTTPSConnection("api.telegram.org", timeout=min(timeout_s, limite - time.monotonic()))
    try:
        conexion.connect()
        restante = limite - time.monotonic()
        if restante <= 0:
            raise TimeoutError
        conexion.sock.settimeout(min(timeout_s, restante))
        conexion.request("POST", f"/bot{token}/sendMessage",
                         body=json.dumps(solicitud).encode("utf-8"),
                         headers={"Content-Type": "application/json"})
        restante = limite - time.monotonic()
        if restante <= 0:
            raise TimeoutError
        conexion.sock.settimeout(min(timeout_s, restante))
        with conexion.getresponse() as respuesta:
            cuerpo = bytearray()
            while True:
                if time.monotonic() >= limite:
                    raise TimeoutError
                bloque = respuesta.read1(65536)
                if not bloque:
                    break
                cuerpo.extend(bloque)
                if len(cuerpo) > MAX_RESPUESTA_BYTES:
                    raise ValueError("Respuesta demasiado grande")
            try:
                datos = json.loads(cuerpo)
            except (ValueError, UnicodeError):
                datos = None
            return respuesta.status, datos
    finally:
        conexion.close()


def enviar_mensaje(chat_id, texto, telegram_username=None):
    if type(chat_id) is not int or chat_id == 0 or not -(2**63) <= chat_id <= 2**63 - 1:
        return {"state": "FAILED", "attempts": 0, "last_error": "Chat ID invalido: usar un entero BIGINT distinto de cero"}
    if not isinstance(texto, str) or not texto.strip() or len(texto) > 4096:
        return {"state": "FAILED", "attempts": 0, "last_error": "El texto debe tener entre 1 y 4096 caracteres"}
    try:
        solicitud = construir_solicitud(chat_id, texto, telegram_username)
        token, timeout_s, duracion_s, espera_s = _configuracion()
    except (OSError, UnicodeError):
        return {"state": "FAILED", "attempts": 0, "last_error": "No se pudo leer la configuracion de Telegram"}
    except ValueError as error:
        return {"state": "FAILED", "attempts": 0, "last_error": str(error)}

    limite = time.monotonic() + duracion_s
    for intento in range(1, INTENTOS_MAXIMOS + 1):
        if time.monotonic() >= limite:
            return {"state": "FAILED", "attempts": intento - 1, "last_error": "Presupuesto de tiempo agotado tras rechazos de Telegram"}
        try:
            codigo, datos = _solicitar(token, solicitud, timeout_s, limite)
        except TimeoutError:
            return {"state": "UNKNOWN", "attempts": intento, "last_error": "Timeout: aceptacion incierta, sin reintento automatico"}
        except (OSError, HTTPException):
            # No mostrar la excepcion: puede contener el token o la ruta de la solicitud.
            return {"state": "UNKNOWN", "attempts": intento, "last_error": "Error de conexion: aceptacion incierta, sin reintento automatico"}
        except ValueError:
            return {"state": "UNKNOWN", "attempts": intento, "last_error": "Respuesta inesperada: sin confirmacion fiable ni reintento automatico"}

        if (codigo == 200 and isinstance(datos, dict) and datos.get("ok") is True
                and isinstance(datos.get("result"), dict)
                and type(datos["result"].get("message_id")) is int):
            return {"state": "SENT", "attempts": intento, "last_error": None}
        if isinstance(datos, dict) and datos.get("ok") is True:
            return {"state": "UNKNOWN", "attempts": intento, "last_error": "Respuesta contradictoria o incompleta, sin reintento automatico"}
        rechazo = isinstance(datos, dict) and datos.get("ok") is False
        if rechazo and type(datos.get("error_code")) is int:
            codigo = datos["error_code"]
        if codigo == 429:
            parametros = datos.get("parameters", {}) if isinstance(datos, dict) else {}
            espera = parametros.get("retry_after") if isinstance(parametros, dict) else None
            if type(espera) not in (int, float) or not isfinite(espera) or espera < 0:
                espera = espera_s
            if intento == INTENTOS_MAXIMOS:
                return {"state": "FAILED", "attempts": intento, "last_error": "Limite de Telegram: agotados tres intentos totales"}
            if espera >= limite - time.monotonic():
                return {"state": "FAILED", "attempts": intento, "last_error": "retry_after excede el presupuesto; no se anticipa el reintento"}
            time.sleep(espera)
            continue
        if codigo >= 500 or (not rechazo and codigo not in (400, 401, 403, 404)):
            return {"state": "UNKNOWN", "attempts": intento, "last_error": "Respuesta inesperada: aceptacion incierta, sin reintento automatico"}

        descripcion = datos.get("description", "") if isinstance(datos, dict) else ""
        descripcion = descripcion.lower() if isinstance(descripcion, str) else ""
        if codigo in (401, 404):
            error = "Token invalido o no autorizado por Telegram"
        elif "blocked" in descripcion:
            error = "El destinatario bloqueo al bot"
        elif "can't initiate conversation" in descripcion:
            error = "El destinatario debe iniciar una conversacion con el bot"
        elif "chat not found" in descripcion:
            error = "Chat no encontrado: revisar Chat ID y acceso del bot; puede faltar iniciar la conversacion"
        elif codigo == 403:
            error = "Telegram denego acceso al chat; revisar permisos del bot"
        else:
            error = f"Telegram rechazo el mensaje (codigo {codigo})"
        return {"state": "FAILED", "attempts": intento, "last_error": error}
