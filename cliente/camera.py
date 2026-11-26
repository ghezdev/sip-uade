"""Captura y visualización del fotograma completo con OpenCV."""

import logging
from math import ceil, isfinite
import time

import cv2


REGISTRO = logging.getLogger(__name__)

# Conexiones tecnicas de los 33 landmarks; solo se usan para dibujar.
CONEXIONES_CUERPO = (
    (0, 1), (1, 2), (2, 3), (3, 7), (0, 4), (4, 5), (5, 6), (6, 8), (9, 10),
    (11, 12), (11, 13), (13, 15), (15, 17), (15, 19), (15, 21), (17, 19),
    (12, 14), (14, 16), (16, 18), (16, 20), (16, 22), (18, 20),
    (11, 23), (12, 24), (23, 24), (23, 25), (24, 26), (25, 27), (26, 28),
    (27, 29), (28, 30), (29, 31), (30, 32), (27, 31), (28, 32),
)


def _numero(valor) -> str:
    return "--" if valor is None else f"{valor:.2f}"


def buscar_camaras(indice_maximo):
    disponibles = []
    nivel_log = cv2.getLogLevel()
    cv2.setLogLevel(0)  # Un índice inexistente es normal durante la búsqueda.
    try:
        for indice in range(indice_maximo + 1):
            captura = cv2.VideoCapture()
            try:
                if captura.open(indice):
                    correcto, cuadro = captura.read()
                    if correcto and cuadro is not None and cuadro.size > 0:
                        disponibles.append(indice)
            except cv2.error:
                pass  # Un dispositivo incompatible no interrumpe la búsqueda de los demás.
            finally:
                captura.release()
    finally:
        cv2.setLogLevel(nivel_log)
    return disponibles


class Captura:
    def __init__(self, configuracion: dict):
        entrada = configuracion["entrada"]
        self.es_video = entrada["modo"] == "video"
        self.fuente = entrada["ruta_video"] if self.es_video else entrada["indice_camara"]
        self.procesamiento = configuracion["procesamiento"]
        self.visualizacion = configuracion["visualizacion"]
        self.mostrar_ventana = configuracion["visualizacion"]["mostrar_ventana"]
        self.reproducir_tiempo_real = configuracion["videos"]["reproducir_tiempo_real"]
        self.fps_forzados = configuracion["videos"]["fps_forzados"]
        self.indice = 0
        self.ultimo_timestamp = None
        self._usar_fps = self.fps_forzados > 0
        self._inicio_reproduccion = None
        self._ventana_creada = False
        self._lineas_panel = []
        self._color_panel = self.visualizacion["color_texto_bgr"]
        self._titulo = "CareWatch"
        self._caida_visible_hasta = 0
        self._ultimo_evento_caida = None
        self._colores = {
            "NORMAL": self.visualizacion["color_normal_bgr"],
            "CAYENDO": self.visualizacion["color_cayendo_bgr"],
            "EN_SUELO": self.visualizacion["color_en_suelo_bgr"],
            "RECUPERANDOSE": self.visualizacion["color_recuperandose_bgr"],
        }
        if self.es_video and not self.fuente.is_file():
            raise ValueError(f"No existe el archivo de video: {self.fuente}")
        self._captura = cv2.VideoCapture()
        try:
            origen = str(self.fuente) if self.es_video else self.fuente
            if not self._captura.open(origen):
                raise RuntimeError(f"No se pudo abrir la fuente: {self.fuente}")
            if not self.es_video:
                camara = configuracion["camara"]
                ajustes = (
                    (cv2.CAP_PROP_FRAME_WIDTH, "ancho_px"),
                    (cv2.CAP_PROP_FRAME_HEIGHT, "alto_px"),
                    (cv2.CAP_PROP_FPS, "fps_solicitados"),
                )
                for propiedad, nombre in ajustes:
                    if camara[nombre] > 0 and not self._captura.set(propiedad, camara[nombre]):
                        REGISTRO.warning("La cámara no aceptó [camara] %s", nombre)
            fps = self.fps_forzados if self.es_video and self._usar_fps else self._captura.get(cv2.CAP_PROP_FPS)
            self.fps = fps if isfinite(fps) and fps > 0 else None
            cantidad = self._captura.get(cv2.CAP_PROP_FRAME_COUNT)
            self.total_fotogramas = int(cantidad) if isfinite(cantidad) and cantidad > 0 else None
            if self.mostrar_ventana:
                cv2.namedWindow(self._titulo, cv2.WINDOW_NORMAL | cv2.WINDOW_FREERATIO)
                self._ventana_creada = True
        except (cv2.error, RuntimeError, KeyboardInterrupt):
            self.cerrar()
            raise

    def leer(self):
        try:
            correcto, fotograma = self._captura.read()
            if not correcto or fotograma is None or fotograma.size == 0:
                if not self.es_video:
                    raise RuntimeError("No se pudo leer la cámara; puede haberse desconectado")
                if self.indice == 0:
                    raise RuntimeError("El video no tiene fotogramas decodificables")
                if self.total_fotogramas is not None and self.indice < self.total_fotogramas:
                    raise RuntimeError("Falló la lectura antes del final informado del video")
                return None, None
            timestamp = self._tiempo_video() if self.es_video else time.monotonic()
            if (not isfinite(timestamp) or timestamp < 0 or
                    (self.ultimo_timestamp is not None and timestamp <= self.ultimo_timestamp)):
                raise RuntimeError("La fuente no produjo timestamps válidos y estrictamente crecientes")
            if self.procesamiento["redimensionar"]:
                alto, ancho = fotograma.shape[:2]
                escala = min(1, self.procesamiento["ancho_maximo_px"] / ancho,
                             self.procesamiento["alto_maximo_px"] / alto)
                if escala < 1:
                    dimensiones = (max(1, round(ancho * escala)), max(1, round(alto * escala)))
                    fotograma = cv2.resize(fotograma, dimensiones, interpolation=cv2.INTER_AREA)
            self.ultimo_timestamp = timestamp
            self.indice += 1
            return fotograma, timestamp
        except cv2.error as error:
            raise RuntimeError(f"Error de OpenCV al leer la fuente: {error}") from None

    def _tiempo_video(self) -> float:
        if not self._usar_fps:
            posicion_s = self._captura.get(cv2.CAP_PROP_POS_MSEC) / 1000
            if (isfinite(posicion_s) and posicion_s >= 0 and
                    (self.ultimo_timestamp is None or posicion_s > self.ultimo_timestamp)):
                return posicion_s
            self._usar_fps = True
            REGISTRO.warning("Timestamps del video no utilizables; aproximando con posición y FPS. "
                             "Esta aproximación no garantiza los tiempos de videos con FPS variables")
        if self.fps is None:
            raise RuntimeError("Video sin tiempos ni FPS utilizables; indicá sus FPS reales en [videos] fps_forzados")
        # La lectura secuencial permite usar el índice como posición del fotograma.
        timestamp = self.indice / self.fps
        if self.ultimo_timestamp is not None and timestamp <= self.ultimo_timestamp:
            raise RuntimeError("Los FPS no permiten continuar la línea temporal; configurá [videos] fps_forzados desde el inicio")
        return timestamp

    def dibujar(self, fotograma, medicion: dict, resultado: dict):
        opciones = self.visualizacion
        for evento in resultado["eventos"]:
            if evento["tipo"] == "caida_iniciada" and evento["id"] != self._ultimo_evento_caida:
                self._ultimo_evento_caida = evento["id"]
                self._caida_visible_hasta = time.monotonic() + opciones["indicador_caida_s"]
        puntos = medicion["puntos_visibles"]
        if opciones["mostrar_esqueleto"]:
            for inicio, fin in CONEXIONES_CUERPO:
                if inicio in puntos and fin in puntos:
                    cv2.line(fotograma, puntos[inicio], puntos[fin],
                             opciones["color_esqueleto_bgr"], opciones["grosor_esqueleto_px"])
            for punto in puntos.values():
                cv2.circle(fotograma, punto, opciones["radio_puntos_px"], opciones["color_puntos_bgr"], -1)
        caja = medicion["bounding_box"] if resultado["seguimiento"] == "VALIDO" else None
        color_estado = self._colores[resultado["estado"]]
        if opciones["mostrar_bounding_box"] and caja is not None:
            izquierda, arriba, derecha, abajo = caja
            cv2.rectangle(fotograma, (izquierda, arriba), (derecha, abajo),
                          color_estado, opciones["grosor_bounding_box_px"])
        self._lineas_panel = self._lineas_informacion(medicion, resultado)
        self._color_panel = color_estado if resultado["seguimiento"] == "VALIDO" else opciones["color_texto_bgr"]

    def _dibujar_panel(self, fotograma):
        opciones = self.visualizacion
        lineas = self._lineas_panel
        if not lineas:
            return
        fuente = cv2.FONT_HERSHEY_SIMPLEX
        escala = opciones["escala_texto"]
        grosor = opciones["grosor_texto_px"]
        separacion = opciones["separacion_lineas_px"]
        margen = opciones["margen_texto_px"]
        alto, ancho = fotograma.shape[:2]
        tamanos = [cv2.getTextSize(linea, fuente, escala, grosor) for linea in lineas]
        (_, alto_texto), base = cv2.getTextSize("Ag", fuente, escala, grosor)
        ancho_texto = max(tamano[0][0] for tamano in tamanos)
        alto_panel = len(lineas) * (alto_texto + base) + (len(lineas) - 1) * separacion
        # Solo se reduce si el panel no cabe; la resolucion de la fuente no interviene.
        ajuste = min(1, max(1, ancho - 2 * margen) / ancho_texto,
                     max(1, alto - 2 * margen) / alto_panel)
        if ajuste < 1:
            escala *= ajuste
            grosor = max(1, round(grosor * ajuste))
            separacion = round(separacion * ajuste)
            tamanos = [cv2.getTextSize(linea, fuente, escala, grosor) for linea in lineas]
            (_, alto_texto), base = cv2.getTextSize("Ag", fuente, escala, grosor)
        paso = alto_texto + base + separacion
        ancho_fondo = min(ancho - 1, 2 * margen + max(tamano[0][0] for tamano in tamanos))
        alto_fondo = min(alto - 1, 2 * margen + (len(lineas) - 1) * paso + alto_texto + base)
        fondo = fotograma.copy()
        cv2.rectangle(fondo, (0, 0), (ancho_fondo, alto_fondo), opciones["color_fondo_bgr"], -1)
        opacidad = opciones["opacidad_fondo"]
        cv2.addWeighted(fondo, opacidad, fotograma, 1 - opacidad, 0, dst=fotograma)
        for indice, linea in enumerate(lineas):
            color = opciones["color_texto_bgr"]
            if indice == 0 and opciones["mostrar_estado"]:
                color = self._color_panel
            posicion = (margen, margen + alto_texto + indice * paso)
            cv2.putText(fotograma, linea, posicion, fuente, escala, color, grosor, cv2.LINE_AA)

    def _lineas_informacion(self, medicion, resultado):
        opciones = self.visualizacion
        lineas = []
        if opciones["mostrar_estado"]:
            cuerpo = resultado["cuerpo"]
            lineas.append(f"Estado: {resultado['estado']} | Seguimiento: {resultado['seguimiento']}")
            criterio = "--" if resultado["criterio"] is None else resultado["criterio"].replace("_", " ")
            confirmacion = " | CAIDA CONFIRMADA" if resultado["confirmada"] else ""
            lineas.append(f"Criterio: {criterio}{confirmacion}")
            diagnostico = f"Postura: {cuerpo['clasificacion']} | Fuente: {cuerpo['fuente_postura']}"
            if time.monotonic() < self._caida_visible_hasta:
                diagnostico += " | Evento reciente: CAYENDO"
            lineas.append(diagnostico)
            motivo_intento = cuerpo["motivo_intento"] if resultado["episodio_id"] is not None else "Sin episodio activo"
            lineas.append(f"Intento: {motivo_intento}")
            pierna = cuerpo["pierna"] or "--"
            lineas.append(f"De pie ({cuerpo['fuente_pie']}, {pierna}): {cuerpo['motivo_pie']}")
        if opciones["mostrar_metricas"]:
            if resultado["seguimiento"] != "VALIDO" or not medicion["valida"]:
                lineas.append("2D: sin medicion valida")
            else:
                hombros_x, hombros_y = medicion["centro_hombros"]
                caderas_x, caderas_y = medicion["centro_caderas"]
                metricas = resultado["metricas"]
                lineas.extend((
                    f"2D Torso: {_numero(medicion['longitud_torso'])} | Inclinacion: {_numero(medicion['inclinacion_grados'])} grados",
                    f"2D Aspecto: {_numero(medicion['aspecto'])} | Visibilidad: {_numero(medicion['visibilidad'])}",
                    f"2D Hombros: ({hombros_x:.2f}, {hombros_y:.2f}) | Caderas: ({caderas_x:.2f}, {caderas_y:.2f})",
                    f"2D Velocidad: {_numero(metricas['velocidad_torsos_s'])} torsos/s | Descenso: {_numero(metricas['descenso_torsos'])} torsos",
                    f"Giro {metricas['fuente_giro']}: {_numero(metricas['cambio_angulo_grados'])} grados | Descenso 2D: {_numero(metricas['descenso_corporal_torsos'])}",
                    f"Candidato horizontal: {resultado['candidato_horizontal_s']:.1f} s",
                ))
            mediciones_3d = medicion["mediciones_3d"]
            torso = mediciones_3d["torso"]
            lineas.append("3D (grados): inclinaciones a Y de camara, sin calibrar")
            estado_torso = "valido" if torso["valida"] else torso["diagnostico"]
            lineas.append(f"3D Torso: {_numero(torso['inclinacion_grados'])} | {estado_torso}")
            for lado in ("izquierda", "derecha"):
                pierna = mediciones_3d[lado]
                estado_pierna = "valida" if pierna["valida"] else pierna["diagnostico"]
                lineas.extend((
                    f"3D Pierna {lado}: {estado_pierna}",
                    f"   Muslo: {_numero(pierna['inclinacion_muslo_grados'])} | Inferior: {_numero(pierna['inclinacion_pierna_inferior_grados'])}",
                    f"   Cadera: {_numero(pierna['angulo_cadera_grados'])} | Rodilla: {_numero(pierna['angulo_rodilla_grados'])}",
                ))
        if opciones["mostrar_temporizadores"] and resultado["episodio_id"] is not None:
            if resultado["caida_restante_s"] is not None:
                lineas.append(f"Plazo para observar postura en suelo: {resultado['caida_restante_s']:.1f} s")
            else:
                lineas.append(f"Suelo: {resultado['suelo_s']:.1f} s | Intermedia sin pausa: {resultado['intermedia_s']:.1f} s")
                if resultado["confirmacion_restante_s"] is not None:
                    lineas.append(f"Confirmacion: {resultado['confirmacion_s']:.1f} s acumulados | Restan: {resultado['confirmacion_restante_s']:.1f} s")
                lineas.append(f"Pausa de intentos disponible: {resultado['pausa_intentos_restante_s']:.1f} s")
            if resultado["estado"] == "RECUPERANDOSE" or resultado["recuperacion_restante_s"] is not None:
                if resultado["recuperacion_restante_s"] is None:
                    lineas.append("Recuperacion: falta evidencia de postura de pie")
                else:
                    lineas.append(f"Recuperacion estable: {resultado['recuperacion_s']:.1f} s | "
                                  f"Faltan: {resultado['recuperacion_restante_s']:.1f} s")
            if resultado["transicion_objetivo"] is not None:
                lineas.append(f"Transicion a {resultado['transicion_objetivo']}: {resultado['transicion_restante_s']:.2f} s")
        alerta = resultado.get("alerta")
        if alerta is not None:
            modo = "SIMULACION sin red" if alerta["simulacion"] else "SERVIDOR"
            etiquetas = {
                "IDLE": "Monitoreo activo", "COUNTDOWN": "Caida confirmada",
                "CANCELLED": "Recuperacion detectada. Alerta cancelada",
                "RECOVERED": "Recuperacion detectada", "FINALIZED": "Monitoreo finalizado",
                "DISPATCHED": "Cuenta regresiva vencida",
            }
            if opciones["mostrar_estado"]:
                lineas.append(f"Alerta ({modo}): {etiquetas[alerta['estado']]}")
                if alerta["mensaje"] != "Monitoreo activo":
                    lineas.append(alerta["mensaje"])
            if alerta["advertencia"]:
                lineas.extend(alerta["advertencia"].split(". "))
            if opciones["mostrar_temporizadores"] and alerta["estado"] == "COUNTDOWN":
                pausa = " (PAUSADA)" if alerta["pausada"] else ""
                envio = "Alerta simulada" if alerta["simulacion"] else "Alerta al servidor"
                lineas.append(f"{envio} en: {alerta['restante_s']:.1f} s{pausa} | Pausa acumulada: {alerta['pausa_s']:.1f} s")
        return lineas

    def mostrar(self, fotograma, timestamp: float) -> bool:
        espera_s = 0
        if self.es_video and self.reproducir_tiempo_real:
            if self._inicio_reproduccion is None:
                self._inicio_reproduccion = time.monotonic() - timestamp
            espera_s = max(0, self._inicio_reproduccion + timestamp - time.monotonic())
        if not self.mostrar_ventana:
            if espera_s > 0:
                time.sleep(espera_s)
            return True
        try:
            if not self._continuar(max(1, ceil(espera_s * 1000))):
                return False
            _, _, ancho_ventana, alto_ventana = cv2.getWindowImageRect(self._titulo)
            if ancho_ventana <= 0 or alto_ventana <= 0:
                return True
            alto, ancho = fotograma.shape[:2]
            escala = min(ancho_ventana / ancho, alto_ventana / alto)
            dimensiones = (max(1, round(ancho * escala)), max(1, round(alto * escala)))
            interpolacion = cv2.INTER_AREA if escala < 1 else cv2.INTER_LINEAR
            imagen = cv2.resize(fotograma, dimensiones, interpolation=interpolacion)
            arriba = (alto_ventana - dimensiones[1]) // 2
            izquierda = (ancho_ventana - dimensiones[0]) // 2
            imagen = cv2.copyMakeBorder(imagen, arriba, alto_ventana - dimensiones[1] - arriba,
                                       izquierda, ancho_ventana - dimensiones[0] - izquierda,
                                       cv2.BORDER_CONSTANT, value=(0, 0, 0))
            # El texto se dibuja en pixeles de visualizacion para que no crezca con la ventana.
            self._dibujar_panel(imagen)
            cv2.imshow(self._titulo, imagen)
            return self._continuar(1)
        except cv2.error as error:
            raise RuntimeError(f"No se pudo mostrar la imagen con OpenCV: {error}") from None

    def _continuar(self, espera_ms: int) -> bool:
        tecla = cv2.waitKey(espera_ms) & 0xFF
        if tecla in (ord("q"), ord("Q"), 27):
            return False
        try:
            return cv2.getWindowProperty(self._titulo, cv2.WND_PROP_VISIBLE) >= 1
        except cv2.error:
            # Al cerrar la ventana, algunos backends dejan de reconocerla.
            return False

    def cerrar(self):
        self._captura.release()
        if self._ventana_creada:
            cv2.destroyAllWindows()
            self._ventana_creada = False
