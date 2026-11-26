"""Construccion y procesamiento secuencial de notificaciones ya persistidas."""

import logging

import psycopg

import database
from telegram import enviar_mensaje


REGISTRO = logging.getLogger(__name__)


def construir_mensaje(tipo, nombre, apellido):
    if tipo == "ALERTA":
        return (f"⚠️ CareWatch — Alerta de caída\n\n"
                f"Se ha detectado una caída de {nombre} {apellido}.\n\n"
                "Por favor, comunicate con esta persona o verificá su estado lo antes posible.")
    return (f"✅ CareWatch — Recuperación detectada\n\n"
            f"{nombre} {apellido} se ha incorporado después de la caída.\n\n"
            "Se recomienda verificar su estado.")


def procesar(configuracion, usuario_id, episodio_id):
    try:
        while True:
            notificacion = database.reclamar_notificacion(configuracion, usuario_id, episodio_id)
            if notificacion is None:
                return
            texto = construir_mensaje(notificacion["kind"], notificacion["first_name"],
                                       notificacion["last_name"])
            # La reclamacion ya fue confirmada y su conexion cerrada antes de usar la red.
            try:
                usuario_telegram = notificacion["telegram_username"] if notificacion["kind"] == "ALERTA" else None
                resultado = enviar_mensaje(notificacion["telegram_chat_id"], texto, usuario_telegram)
            except Exception:
                # Un fallo inesperado del transporte no prueba que Telegram haya rechazado el mensaje.
                REGISTRO.error("Envio interrumpido en notificacion %s; resultado incierto", notificacion["id"])
                resultado = {"state": "UNKNOWN", "attempts": 1,
                             "last_error": "Fallo inesperado durante el envio; sin reintento automatico"}
            database.finalizar_notificacion(configuracion, usuario_id, episodio_id,
                                            notificacion["id"], resultado)
    except psycopg.Error:
        REGISTRO.error("No se pudo persistir el procesamiento del episodio %s; revisar notificaciones", episodio_id)
