"""Configuración central de CareWatch; se carga explícitamente al iniciar."""

import configparser
from math import isfinite
import os
from pathlib import Path
from urllib.parse import urlsplit


CARPETA_PROYECTO = Path(__file__).resolve().parent


def _cargar_entorno() -> dict:
    nombres = ("API_URL",)
    entorno = {nombre: os.environ[nombre] for nombre in nombres if nombre in os.environ}
    ruta = CARPETA_PROYECTO / ".env"
    try:
        lineas = ruta.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return entorno
    except (OSError, UnicodeError):
        raise ValueError("No se pudo leer .env como UTF-8") from None
    for numero, linea in enumerate(lineas, start=1):
        linea = linea.strip()
        if not linea or linea.startswith("#"):
            continue
        nombre, separador, valor = linea.partition("=")
        nombre = nombre.strip()
        if nombre not in nombres:
            continue
        valor = valor.strip()
        if not separador:
            raise ValueError(f"Formato inválido en .env, línea {numero}: falta =")
        if valor.startswith(("'", '"')):
            if len(valor) < 2 or valor[-1] != valor[0]:
                raise ValueError(f"Comillas sin cerrar en .env, línea {numero}")
            valor = valor[1:-1]
        entorno.setdefault(nombre, valor)
    return entorno


def _leer_properties():
    archivo = configparser.ConfigParser(interpolation=None)
    try:
        with (CARPETA_PROYECTO / "config.properties").open(encoding="utf-8-sig") as entrada:
            archivo.read_file(entrada)
    except (OSError, UnicodeError, configparser.Error):
        raise ValueError("No se pudo leer config.properties; revisá su ruta, codificación y sintaxis") from None
    if archivo.defaults():
        raise ValueError("No usar [DEFAULT]: cada parámetro debe estar en su sección")
    return archivo


def cargar_configuracion_api() -> dict:
    url = _cargar_entorno().get("API_URL", "").strip().rstrip("/")
    try:
        partes = urlsplit(url)
        if (partes.scheme not in ("http", "https") or not partes.hostname
                or partes.port == 0
                or partes.username is not None or partes.password is not None
                or partes.query or partes.fragment or any(c.isspace() for c in url)):
            raise ValueError
    except ValueError:
        raise ValueError("API_URL debe ser una URL HTTP/HTTPS sin credenciales, consulta ni fragmento") from None
    try:
        timeout = _leer_properties().getfloat("api", "timeout_s")
    except (configparser.Error, ValueError):
        raise ValueError("[api] timeout_s debe ser un número finito positivo") from None
    if not isfinite(timeout) or timeout <= 0:
        raise ValueError("[api] timeout_s debe ser un número finito positivo")
    return {"url": url, "timeout_s": timeout}


def cargar_configuracion(*, camara: int | None = None, video: str | None = None) -> dict:
    """Los argumentos explícitos de fuente prevalecen sobre config.properties."""
    archivo = _leer_properties()

    def texto(seccion, nombre):
        try:
            return archivo.get(seccion, nombre).strip()
        except (configparser.NoSectionError, configparser.NoOptionError):
            raise ValueError(f"Falta el parámetro obligatorio [{seccion}] {nombre}") from None

    def decimal(seccion, nombre, *, permitir_cero=False):
        valor = texto(seccion, nombre)
        try:
            numero = float(valor)
        except ValueError:
            raise ValueError(f"[{seccion}] {nombre} debe ser un número") from None
        if not isfinite(numero) or numero < 0 or (numero == 0 and not permitir_cero):
            limite = "no negativo" if permitir_cero else "positivo"
            raise ValueError(f"[{seccion}] {nombre} debe ser finito y {limite}")
        return numero

    def entero(seccion, nombre, *, permitir_cero=False):
        valor = texto(seccion, nombre)
        try:
            numero = int(valor)
        except ValueError:
            raise ValueError(f"[{seccion}] {nombre} debe ser un entero") from None
        if numero < 0 or (numero == 0 and not permitir_cero):
            limite = "no negativo" if permitir_cero else "positivo"
            raise ValueError(f"[{seccion}] {nombre} debe ser un entero {limite}")
        return numero

    def booleano(seccion, nombre):
        texto(seccion, nombre)
        try:
            return archivo.getboolean(seccion, nombre)
        except ValueError:
            raise ValueError(f"[{seccion}] {nombre} debe ser true o false") from None

    def color(nombre):
        valor = texto("visualizacion", nombre)
        try:
            componentes = tuple(int(parte.strip()) for parte in valor.split(","))
        except ValueError:
            raise ValueError(f"[visualizacion] {nombre} debe contener tres enteros BGR") from None
        if len(componentes) != 3 or any(valor < 0 or valor > 255 for valor in componentes):
            raise ValueError(f"[visualizacion] {nombre} requiere tres componentes BGR entre 0 y 255")
        return componentes

    configuracion = {
        "entrada": {
            "modo": texto("entrada", "modo"),
            "indice_camara": entero("entrada", "indice_camara", permitir_cero=True),
            "ruta_video": texto("entrada", "ruta_video"),
        },
        "camara": {
            "ancho_px": entero("camara", "ancho_px", permitir_cero=True),
            "alto_px": entero("camara", "alto_px", permitir_cero=True),
            "fps_solicitados": decimal("camara", "fps_solicitados", permitir_cero=True),
            "indice_maximo_busqueda": entero("camara", "indice_maximo_busqueda", permitir_cero=True),
        },
        "procesamiento": {
            "redimensionar": booleano("procesamiento", "redimensionar"),
            "ancho_maximo_px": entero("procesamiento", "ancho_maximo_px"),
            "alto_maximo_px": entero("procesamiento", "alto_maximo_px"),
        },
        "mediapipe": {
            "ruta_modelo": texto("mediapipe", "ruta_modelo"),
            "confianza_deteccion": decimal("mediapipe", "confianza_deteccion"),
            "confianza_presencia": decimal("mediapipe", "confianza_presencia"),
            "confianza_seguimiento": decimal("mediapipe", "confianza_seguimiento"),
            "visibilidad_minima": decimal("mediapipe", "visibilidad_minima"),
            "puntos_validos_minimos": entero("mediapipe", "puntos_validos_minimos"),
        },
        "deteccion": {
            "velocidad_caida_torsos_s": decimal("deteccion", "velocidad_caida_torsos_s"),
            "descenso_minimo_torsos": decimal("deteccion", "descenso_minimo_torsos"),
            "aspecto_acostado": decimal("deteccion", "aspecto_acostado"),
            "aspecto_vertical": decimal("deteccion", "aspecto_vertical"),
            "ventana_velocidad_s": decimal("deteccion", "ventana_velocidad_s"),
            "tiempo_maximo_caida_s": decimal("deteccion", "tiempo_maximo_caida_s"),
            "confirmacion_suelo_s": decimal("deteccion", "confirmacion_suelo_s"),
            "ventana_postura_s": decimal("deteccion", "ventana_postura_s"),
            "permanencia_cambio_postura_s": decimal("deteccion", "permanencia_cambio_postura_s"),
            "descenso_postura_torsos": decimal("deteccion", "descenso_postura_torsos"),
            "cambio_angulo_grados": decimal("deteccion", "cambio_angulo_grados"),
            "rotacion_suficiente_grados": decimal("deteccion", "rotacion_suficiente_grados"),
            "cambio_aspecto": decimal("deteccion", "cambio_aspecto"),
            "angulo_acostado_grados": decimal("deteccion", "angulo_acostado_grados"),
            "postura_persistente_s": decimal("deteccion", "postura_persistente_s"),
        },
        "recuperacion": {
            "estabilidad_s": decimal("recuperacion", "estabilidad_s"),
            "tolerancia_cadera_torsos": decimal("recuperacion", "tolerancia_cadera_torsos"),
            "angulo_vertical_grados": decimal("recuperacion", "angulo_vertical_grados"),
            "inclinacion_muslo_maxima_grados": decimal("recuperacion", "inclinacion_muslo_maxima_grados"),
            "inclinacion_pierna_inferior_maxima_grados": decimal("recuperacion", "inclinacion_pierna_inferior_maxima_grados"),
            "angulo_cadera_minimo_grados": decimal("recuperacion", "angulo_cadera_minimo_grados"),
            "angulo_rodilla_minimo_grados": decimal("recuperacion", "angulo_rodilla_minimo_grados"),
            "pausa_intentos_maxima_s": decimal("recuperacion", "pausa_intentos_maxima_s"),
        },
        "seguimiento": {
            "perdida_maxima_s": decimal("seguimiento", "perdida_maxima_s"),
            "intervalo_maximo_muestras_s": decimal("seguimiento", "intervalo_maximo_muestras_s"),
            "transicion_postura_s": decimal("seguimiento", "transicion_postura_s"),
        },
        "alertas": {
            "espera_envio_s": decimal("alertas", "espera_envio_s"),
            "capacidad_cola": entero("alertas", "capacidad_cola"),
            "intentos_http": entero("alertas", "intentos_http"),
            "espera_reintento_http_s": decimal("alertas", "espera_reintento_http_s"),
        },
        "visualizacion": {
            "mostrar_ventana": booleano("visualizacion", "mostrar_ventana"),
            "mostrar_bounding_box": booleano("visualizacion", "mostrar_bounding_box"),
            "mostrar_esqueleto": booleano("visualizacion", "mostrar_esqueleto"),
            "mostrar_metricas": booleano("visualizacion", "mostrar_metricas"),
            "mostrar_estado": booleano("visualizacion", "mostrar_estado"),
            "mostrar_temporizadores": booleano("visualizacion", "mostrar_temporizadores"),
            "margen_bounding_box_px": entero("visualizacion", "margen_bounding_box_px", permitir_cero=True),
            "grosor_bounding_box_px": entero("visualizacion", "grosor_bounding_box_px"),
            "color_normal_bgr": color("color_normal_bgr"),
            "color_cayendo_bgr": color("color_cayendo_bgr"),
            "color_en_suelo_bgr": color("color_en_suelo_bgr"),
            "color_recuperandose_bgr": color("color_recuperandose_bgr"),
            "grosor_esqueleto_px": entero("visualizacion", "grosor_esqueleto_px"),
            "radio_puntos_px": entero("visualizacion", "radio_puntos_px"),
            "color_esqueleto_bgr": color("color_esqueleto_bgr"),
            "color_puntos_bgr": color("color_puntos_bgr"),
            "escala_texto": decimal("visualizacion", "escala_texto"),
            "grosor_texto_px": entero("visualizacion", "grosor_texto_px"),
            "color_texto_bgr": color("color_texto_bgr"),
            "margen_texto_px": entero("visualizacion", "margen_texto_px", permitir_cero=True),
            "separacion_lineas_px": entero("visualizacion", "separacion_lineas_px", permitir_cero=True),
            "color_fondo_bgr": color("color_fondo_bgr"),
            "opacidad_fondo": decimal("visualizacion", "opacidad_fondo"),
            "indicador_caida_s": decimal("visualizacion", "indicador_caida_s"),
        },
        "videos": {
            "reproducir_tiempo_real": booleano("videos", "reproducir_tiempo_real"),
            "fps_forzados": decimal("videos", "fps_forzados", permitir_cero=True),
        },
        "ejecucion": {"espera_cierre_s": decimal("ejecucion", "espera_cierre_s")},
        "diagnostico": {"intervalo_log_fotogramas": entero("diagnostico", "intervalo_log_fotogramas")},
    }
    fuente = configuracion["entrada"]
    if camara is not None and video is not None:
        raise ValueError("Elegí cámara o video, no ambos")
    if camara is not None:
        if isinstance(camara, bool) or not isinstance(camara, int) or camara < 0:
            raise ValueError("El índice de cámara debe ser un entero no negativo")
        fuente["modo"], fuente["indice_camara"] = "camara", camara
    if video is not None:
        fuente["modo"], fuente["ruta_video"] = "video", str(video).strip()
    if fuente["modo"] not in ("camara", "video"):
        raise ValueError("[entrada] modo debe ser camara o video")
    if fuente["modo"] == "video" and not fuente["ruta_video"]:
        raise ValueError("[entrada] ruta_video es obligatoria en modo video")
    if fuente["ruta_video"]:
        fuente["ruta_video"] = (CARPETA_PROYECTO / fuente["ruta_video"]).resolve()
    else:
        fuente["ruta_video"] = None
    postura = configuracion["mediapipe"]
    if not postura["ruta_modelo"]:
        raise ValueError("[mediapipe] ruta_modelo no puede estar vacía")
    postura["ruta_modelo"] = (CARPETA_PROYECTO / postura["ruta_modelo"]).resolve()
    for nombre in ("confianza_deteccion", "confianza_presencia", "confianza_seguimiento", "visibilidad_minima"):
        if postura[nombre] > 1:
            raise ValueError(f"[mediapipe] {nombre} debe ser mayor que 0 y menor o igual a 1")
    if not 4 <= postura["puntos_validos_minimos"] <= 33:
        raise ValueError("[mediapipe] puntos_validos_minimos debe estar entre 4 y 33")
    camara_config = configuracion["camara"]
    if (camara_config["ancho_px"] == 0) != (camara_config["alto_px"] == 0):
        raise ValueError("[camara] ancho_px y alto_px deben ser ambos cero o ambos positivos")
    deteccion = configuracion["deteccion"]
    recuperacion = configuracion["recuperacion"]
    seguimiento = configuracion["seguimiento"]
    if deteccion["aspecto_vertical"] >= deteccion["aspecto_acostado"]:
        raise ValueError("[deteccion] aspecto_vertical debe ser menor que aspecto_acostado")
    if seguimiento["intervalo_maximo_muestras_s"] > seguimiento["perdida_maxima_s"]:
        raise ValueError("[seguimiento] intervalo_maximo_muestras_s no puede superar perdida_maxima_s")
    if not recuperacion["angulo_vertical_grados"] < deteccion["angulo_acostado_grados"] <= 90:
        raise ValueError("Se requiere [recuperacion] angulo_vertical_grados < [deteccion] angulo_acostado_grados <= 90")
    if not deteccion["cambio_angulo_grados"] <= deteccion["rotacion_suficiente_grados"] <= 90:
        raise ValueError("[deteccion] debe cumplir cambio_angulo_grados <= rotacion_suficiente_grados <= 90")
    if deteccion["ventana_postura_s"] < deteccion["ventana_velocidad_s"]:
        raise ValueError("[deteccion] ventana_postura_s no puede ser menor que ventana_velocidad_s")
    if deteccion["permanencia_cambio_postura_s"] > deteccion["postura_persistente_s"]:
        raise ValueError("[deteccion] permanencia_cambio_postura_s no puede superar postura_persistente_s")
    for nombre in ("inclinacion_muslo_maxima_grados", "inclinacion_pierna_inferior_maxima_grados"):
        if recuperacion[nombre] > 90:
            raise ValueError(f"[recuperacion] {nombre} no puede superar 90 grados")
    for nombre in ("angulo_cadera_minimo_grados", "angulo_rodilla_minimo_grados"):
        if recuperacion[nombre] > 180:
            raise ValueError(f"[recuperacion] {nombre} no puede superar 180 grados")
    if seguimiento["transicion_postura_s"] >= recuperacion["estabilidad_s"]:
        raise ValueError("[seguimiento] transicion_postura_s debe ser menor que [recuperacion] estabilidad_s")
    if configuracion["alertas"]["intentos_http"] > 3:
        raise ValueError("[alertas] intentos_http no puede superar 3")
    if configuracion["visualizacion"]["opacidad_fondo"] >= 1:
        raise ValueError("[visualizacion] opacidad_fondo debe ser mayor que 0 y menor que 1")
    return configuracion
