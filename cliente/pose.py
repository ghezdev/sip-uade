"""MediaPipe y mediciones corporales, sin decisiones de caída ni dibujo."""

from math import acos, atan2, degrees, hypot, isfinite

import cv2
import mediapipe as mp


HOMBRO_IZQUIERDO, HOMBRO_DERECHO = 11, 12
CADERA_IZQUIERDA, CADERA_DERECHA = 23, 24
RODILLA_IZQUIERDA, RODILLA_DERECHA = 25, 26
TOBILLO_IZQUIERDO, TOBILLO_DERECHO = 27, 28
CANTIDAD_PUNTOS = 33


def _punto_valido(punto) -> bool:
    return (all(isinstance(valor, (int, float)) and isfinite(valor)
                for valor in (punto.x, punto.y, punto.visibility))
            and 0 <= punto.x <= 1 and 0 <= punto.y <= 1 and 0 <= punto.visibility <= 1)


def _medir(puntos, timestamp, ancho, alto, configuracion, margen) -> dict:
    medicion = {
        "timestamp": timestamp, "persona_presente": bool(puntos), "valida": False,
        "diagnostico": "Sin persona detectada", "puntos": puntos, "puntos_visibles": {},
        "centro_hombros": None, "centro_caderas": None, "longitud_torso": None,
        "inclinacion_grados": None, "aspecto": None, "visibilidad": None,
        "bounding_box": None,
    }
    if not puntos:
        return medicion
    if ancho <= 0 or alto <= 0 or len(puntos) != CANTIDAD_PUNTOS:
        medicion["diagnostico"] = "Dimensiones o cantidad de puntos invalidas"
        return medicion
    visibles = {
        indice: (int(punto.x * (ancho - 1)), int(punto.y * (alto - 1)))
        for indice, punto in enumerate(puntos)
        if _punto_valido(punto) and punto.visibility >= configuracion["visibilidad_minima"]
    }
    medicion["puntos_visibles"] = visibles
    principales = [puntos[indice] for indice in
                   (HOMBRO_IZQUIERDO, HOMBRO_DERECHO, CADERA_IZQUIERDA, CADERA_DERECHA)]
    if not all(_punto_valido(punto) for punto in principales):
        medicion["diagnostico"] = "Hombros/caderas fuera de imagen o con valores invalidos"
        return medicion
    medicion["visibilidad"] = min(punto.visibility for punto in principales)
    if medicion["visibilidad"] < configuracion["visibilidad_minima"]:
        medicion["diagnostico"] = "Baja visibilidad en hombros/caderas"
        return medicion
    if len(visibles) < configuracion["puntos_validos_minimos"]:
        medicion["diagnostico"] = "Puntos visibles insuficientes"
        return medicion
    # Ambos ejes usan el alto de la imagen como unidad, igual que en el original.
    escala = ancho / alto
    hombro_izquierdo, hombro_derecho, cadera_izquierda, cadera_derecha = principales
    hombros_x = (hombro_izquierdo.x + hombro_derecho.x) * escala / 2
    hombros_y = (hombro_izquierdo.y + hombro_derecho.y) / 2
    caderas_x = (cadera_izquierda.x + cadera_derecha.x) * escala / 2
    caderas_y = (cadera_izquierda.y + cadera_derecha.y) / 2
    torso = hypot(hombros_x - caderas_x, hombros_y - caderas_y)
    minimo_x = min(puntos[indice].x for indice in visibles)
    maximo_x = max(puntos[indice].x for indice in visibles)
    minimo_y = min(puntos[indice].y for indice in visibles)
    maximo_y = max(puntos[indice].y for indice in visibles)
    alto_cuerpo = maximo_y - minimo_y
    ancho_cuerpo = (maximo_x - minimo_x) * escala
    if torso <= 0 or alto_cuerpo <= 0 or ancho_cuerpo <= 0:
        medicion["diagnostico"] = "Geometria corporal degenerada"
        return medicion
    medicion["valida"] = True
    medicion["diagnostico"] = "Medicion valida"
    medicion["centro_hombros"] = (hombros_x, hombros_y)
    medicion["centro_caderas"] = (caderas_x, caderas_y)
    medicion["longitud_torso"] = torso
    medicion["inclinacion_grados"] = degrees(atan2(abs(hombros_x - caderas_x), abs(hombros_y - caderas_y)))
    medicion["aspecto"] = ancho_cuerpo / alto_cuerpo
    izquierda = max(0, int(minimo_x * (ancho - 1)) - margen)
    derecha = min(ancho - 1, int(maximo_x * (ancho - 1)) + margen)
    arriba = max(0, int(minimo_y * (alto - 1)) - margen)
    abajo = min(alto - 1, int(maximo_y * (alto - 1)) + margen)
    if izquierda < derecha and arriba < abajo:
        medicion["bounding_box"] = (izquierda, arriba, derecha, abajo)
    return medicion


def _vector_unitario_3d(origen, destino):
    if origen is None or destino is None:
        return None
    vector = tuple(fin - inicio for inicio, fin in zip(origen, destino))
    longitud = hypot(*vector)
    if not isfinite(longitud) or longitud == 0:
        return None
    return tuple(componente / longitud for componente in vector)


def _inclinacion_3d(origen, destino):
    vector = _vector_unitario_3d(origen, destino)
    if vector is None:
        return None
    x, y, z = vector
    # Angulo agudo respecto del eje Y de la camara, sin calibracion de gravedad.
    return degrees(atan2(hypot(x, z), abs(y)))


def _angulo_articulacion_3d(anterior, articulacion, siguiente):
    primero = _vector_unitario_3d(articulacion, anterior)
    segundo = _vector_unitario_3d(articulacion, siguiente)
    if primero is None or segundo is None:
        return None
    coseno = sum(a * b for a, b in zip(primero, segundo))
    # El redondeo de los vectores unitarios puede superar levemente [-1, 1].
    return degrees(acos(max(-1, min(1, coseno))))


def _medir_3d(puntos, visibilidad_minima) -> dict:
    diagnostico = "Sin puntos 3D" if not puntos else "Cantidad de puntos 3D invalida"
    mediciones = {"torso": {"inclinacion_grados": None, "valida": False, "diagnostico": diagnostico}}
    for lado in ("izquierda", "derecha"):
        mediciones[lado] = {
            "inclinacion_muslo_grados": None, "inclinacion_pierna_inferior_grados": None,
            "angulo_cadera_grados": None, "angulo_rodilla_grados": None,
            "valida": False, "diagnostico": diagnostico,
        }
    if len(puntos) != CANTIDAD_PUNTOS:
        return mediciones
    visibles = {}
    for indice, punto in enumerate(puntos):
        coordenadas = (punto.x, punto.y, punto.z)
        if (all(isinstance(valor, (int, float)) and isfinite(valor) for valor in coordenadas)
                and isinstance(punto.visibility, (int, float)) and isfinite(punto.visibility)
                and visibilidad_minima <= punto.visibility <= 1):
            visibles[indice] = coordenadas
    torso = mediciones["torso"]
    principales = (HOMBRO_IZQUIERDO, HOMBRO_DERECHO, CADERA_IZQUIERDA, CADERA_DERECHA)
    if all(indice in visibles for indice in principales):
        hombros = tuple((a + b) / 2 for a, b in zip(visibles[HOMBRO_IZQUIERDO], visibles[HOMBRO_DERECHO]))
        caderas = tuple((a + b) / 2 for a, b in zip(visibles[CADERA_IZQUIERDA], visibles[CADERA_DERECHA]))
        torso["inclinacion_grados"] = _inclinacion_3d(caderas, hombros)
        torso["valida"] = torso["inclinacion_grados"] is not None
        torso["diagnostico"] = "Medicion valida" if torso["valida"] else "Torso degenerado"
    else:
        torso["diagnostico"] = "Hombros/caderas no visibles o invalidos"
    lados = (
        ("izquierda", HOMBRO_IZQUIERDO, CADERA_IZQUIERDA, RODILLA_IZQUIERDA, TOBILLO_IZQUIERDO),
        ("derecha", HOMBRO_DERECHO, CADERA_DERECHA, RODILLA_DERECHA, TOBILLO_DERECHO),
    )
    for lado, indice_hombro, indice_cadera, indice_rodilla, indice_tobillo in lados:
        hombro = visibles.get(indice_hombro)
        cadera = visibles.get(indice_cadera)
        rodilla = visibles.get(indice_rodilla)
        tobillo = visibles.get(indice_tobillo)
        pierna = mediciones[lado]
        pierna["inclinacion_muslo_grados"] = _inclinacion_3d(cadera, rodilla)
        pierna["inclinacion_pierna_inferior_grados"] = _inclinacion_3d(rodilla, tobillo)
        pierna["angulo_cadera_grados"] = _angulo_articulacion_3d(hombro, cadera, rodilla)
        pierna["angulo_rodilla_grados"] = _angulo_articulacion_3d(cadera, rodilla, tobillo)
        valores = (pierna["inclinacion_muslo_grados"], pierna["inclinacion_pierna_inferior_grados"],
                   pierna["angulo_cadera_grados"], pierna["angulo_rodilla_grados"])
        pierna["valida"] = all(valor is not None for valor in valores)
        if pierna["valida"]:
            pierna["diagnostico"] = "Mediciones validas"
        elif any(punto is None for punto in (hombro, cadera, rodilla, tobillo)):
            pierna["diagnostico"] = "Puntos no visibles o invalidos"
        else:
            pierna["diagnostico"] = "Segmentos degenerados"
    return mediciones


class EstimadorPostura:
    def __init__(self, configuracion: dict):
        self.configuracion = configuracion["mediapipe"]
        self.margen = configuracion["visualizacion"]["margen_bounding_box_px"]
        ruta = self.configuracion["ruta_modelo"]
        if not ruta.is_file():
            raise ValueError(f"No existe el modelo local de MediaPipe: {ruta}")
        opciones = mp.tasks.vision.PoseLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(ruta)),
            running_mode=mp.tasks.vision.RunningMode.VIDEO,
            num_poses=1,
            min_pose_detection_confidence=self.configuracion["confianza_deteccion"],
            min_pose_presence_confidence=self.configuracion["confianza_presencia"],
            min_tracking_confidence=self.configuracion["confianza_seguimiento"],
        )
        self._modelo = mp.tasks.vision.PoseLandmarker.create_from_options(opciones)
        self._ultimos_ms = -1
        self._ultimo_timestamp = None

    def procesar(self, fotograma, timestamp: float) -> dict:
        if self._modelo is None:
            raise RuntimeError("El modelo de postura esta cerrado")
        if (not isfinite(timestamp) or timestamp < 0 or
                (self._ultimo_timestamp is not None and timestamp <= self._ultimo_timestamp)):
            raise ValueError("MediaPipe requiere timestamps finitos, no negativos y estrictamente crecientes")
        rgb = cv2.cvtColor(fotograma, cv2.COLOR_BGR2RGB)
        imagen = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        milisegundos = max(int(timestamp * 1000), self._ultimos_ms + 1)
        resultado = self._modelo.detect_for_video(imagen, milisegundos)
        self._ultimos_ms = milisegundos
        self._ultimo_timestamp = timestamp
        puntos = tuple(resultado.pose_landmarks[0]) if resultado.pose_landmarks else ()
        puntos_3d = tuple(resultado.pose_world_landmarks[0]) if resultado.pose_world_landmarks else ()
        alto, ancho = fotograma.shape[:2]
        medicion = _medir(puntos, timestamp, ancho, alto, self.configuracion, self.margen)
        medicion["mediciones_3d"] = _medir_3d(puntos_3d, self.configuracion["visibilidad_minima"])
        return medicion

    def cerrar(self):
        if self._modelo is not None:
            self._modelo.close()
            self._modelo = None
