"""Menú autenticado y coordinación de captura, detector y registro de episodios."""

import argparse
import logging

import cv2

from camera import Captura
from alerts import GestorAlertas
from config import cargar_configuracion
from detector import DetectorCaidas
from pose import EstimadorPostura
from menu import menu_inicial


def _registrar_eventos(eventos):
    for evento in eventos:
        logging.info("evento=%s t=%.3f episodio=%s criterio=%s suelo=%.2fs intermedia=%.2fs confirmacion=%.2fs motivo=%s",
                     evento["tipo"], evento["timestamp"], evento["episodio_id"],
                     evento["criterio"], evento["suelo_s"], evento["intermedia_s"], evento["confirmacion_s"], evento["motivo"])


def ejecutar_monitoreo(configuracion, api=None):
    captura = None
    postura = None
    detector = None
    alertas = None
    ultimo_estado = None
    error_ejecucion = None
    try:
        detector = DetectorCaidas(configuracion)
        captura = Captura(configuracion)
        postura = EstimadorPostura(configuracion)
        alertas = GestorAlertas(configuracion, api)
        logging.info("Fuente: %s | Q o Esc para salir; Ctrl+C si no hay ventana", captura.fuente)
        while True:
            fotograma, timestamp = captura.leer()
            if fotograma is None:
                logging.info("Fin del video: %d fotogramas procesados", captura.indice)
                break
            medicion = postura.procesar(fotograma, timestamp)
            resultado = detector.actualizar(medicion)
            resultado["alerta"] = alertas.actualizar(resultado)
            _registrar_eventos(resultado["eventos"])
            estado = (resultado["estado"], resultado["seguimiento"], resultado["episodio_id"], resultado["confirmada"])
            if estado != ultimo_estado:
                logging.info("estado=%s seguimiento=%s confirmado=%s suelo=%.2fs detalle=%s cuerpo=%s fuente=%s pie=%s",
                             resultado["estado"], resultado["seguimiento"], resultado["confirmada"],
                             resultado["suelo_s"], resultado["diagnostico"], resultado["cuerpo"]["clasificacion"],
                             resultado["cuerpo"]["fuente_postura"], resultado["cuerpo"]["motivo_pie"])
                ultimo_estado = estado
            captura.dibujar(fotograma, medicion, resultado)
            if not captura.mostrar(fotograma, timestamp):
                logging.info("Cierre solicitado por el usuario")
                break
            if captura.indice % configuracion["diagnostico"]["intervalo_log_fotogramas"] == 0:
                logging.info("Fotogramas: %d | timestamp: %.3f s", captura.indice, timestamp)
                logging.info("Postura: %s | torso=%s | inclinacion=%s | aspecto=%s | visibilidad=%s",
                             medicion["diagnostico"], medicion["longitud_torso"],
                             medicion["inclinacion_grados"], medicion["aspecto"], medicion["visibilidad"])
    except KeyboardInterrupt:
        logging.info("Monitoreo finalizado por el usuario")
    except (ValueError, OSError, RuntimeError, cv2.error) as error:
        error_ejecucion = error
    finally:
        eventos = detector.finalizar() if detector is not None else ()
        _registrar_eventos(eventos)
        try:
            if captura is not None:
                captura.cerrar()
        finally:
            try:
                if postura is not None:
                    postura.cerrar()
            finally:
                if alertas is not None:
                    alertas.cerrar(eventos)
    if alertas is not None and alertas.sesion_invalida:
        return False
    if error_ejecucion is not None:
        raise error_ejecucion
    return True


def monitorear_camara(api, indice):
    configuracion = cargar_configuracion(camara=indice)
    return ejecutar_monitoreo(configuracion, api)


def main() -> int:
    argumentos = argparse.ArgumentParser(description="CareWatch: menú autenticado o detector en simulación")
    fuente = argumentos.add_mutually_exclusive_group()
    fuente.add_argument("--camera", type=int, help="Probar una cámara en simulación, sin sesión ni registros")
    fuente.add_argument("--video", help="Probar un video en simulación, relativo a cliente/ o absoluto")
    argumentos.add_argument("--directo", action="store_true", help="Simular con la fuente de config.properties")
    opciones = argumentos.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if not opciones.directo and opciones.camera is None and opciones.video is None:
        return menu_inicial(monitorear_camara)
    try:
        configuracion = cargar_configuracion(camara=opciones.camera, video=opciones.video)
        ejecutar_monitoreo(configuracion)
        return 0
    except (ValueError, OSError, RuntimeError, cv2.error) as error:
        logging.error("%s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
