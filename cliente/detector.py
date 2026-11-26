"""Detección temporal de caídas a partir de mediciones, sin cámara ni servicios."""

from collections import deque
from math import isfinite
from uuid import uuid4


def _finito(valor) -> bool:
    return not isinstance(valor, bool) and isinstance(valor, (int, float)) and isfinite(valor)


class DetectorCaidas:
    def __init__(self, configuracion: dict):
        self.deteccion = configuracion["deteccion"]
        self.recuperacion = configuracion["recuperacion"]
        self.seguimiento = configuracion["seguimiento"]
        self.visibilidad_minima = configuracion["mediapipe"]["visibilidad_minima"]
        self.estado = "NORMAL"
        self._ultimo_timestamp = None
        self._ultima_valida = None
        self._seguido = False
        self._historial = deque()
        self._ultima_3d = None
        self._cuerpo = {}
        self._limpiar_episodio()

    def actualizar(self, medicion: dict) -> dict:
        timestamp = medicion.get("timestamp")
        if not _finito(timestamp) or timestamp < 0:
            raise ValueError("El timestamp del detector debe ser finito y no negativo")
        if self._ultimo_timestamp is not None and timestamp <= self._ultimo_timestamp:
            raise ValueError("Cada timestamp del detector debe ser mayor que el anterior")
        self._ultimo_timestamp = timestamp
        eventos = []
        metricas = {"velocidad_torsos_s": None, "descenso_torsos": None,
                    "cambio_angulo_grados": None, "descenso_corporal_torsos": None, "fuente_giro": "--"}
        desde_valida = None if self._ultima_valida is None else timestamp - self._ultima_valida
        motivo = self._motivo_invalido(medicion)
        if self._seguido and desde_valida >= self.seguimiento["perdida_maxima_s"]:
            self._seguido = False
            self._emitir(eventos, "persona_perdida", timestamp)
            self._interrumpir_continuidad()
        if motivo is not None:
            self._interrumpir_continuidad()
            self._cuerpo = {"postura": "INDETERMINADA", "clasificacion": "SIN_MEDICION_VALIDA",
                            "fuente_postura": "--", "fuente_pie": "--", "pierna": None,
                            "motivo_intento": motivo, "motivo_pie": motivo,
                            "de_pie": False, "intermedia_observable": False}
            seguimiento = "INVALIDO" if medicion.get("persona_presente") else "AUSENTE"
            if not self._seguido and self._ultima_valida is not None:
                seguimiento = "PERDIDO"
            self._resolver_caida(timestamp, eventos)
            return self._resultado(timestamp, seguimiento, eventos, metricas, motivo)
        if desde_valida is not None and desde_valida > self.seguimiento["intervalo_maximo_muestras_s"]:
            self._interrumpir_continuidad()
        if not self._seguido:
            self._seguido = True
            self._emitir(eventos, "persona_detectada", timestamp)
        self._ultima_valida = timestamp
        # El historial conserva solo números, no imágenes ni landmarks de MediaPipe.
        muestra = {
            "timestamp": timestamp, "cadera_y": medicion["centro_caderas"][1],
            "hombros_y": None if medicion.get("centro_hombros") is None else medicion["centro_hombros"][1],
            "torso": medicion["longitud_torso"], "aspecto": medicion["aspecto"],
            "angulo": medicion.get("inclinacion_grados"),
        }
        torso_3d = medicion.get("mediciones_3d", {}).get("torso", {})
        angulo_3d = torso_3d.get("inclinacion_grados")
        muestra["angulo_3d"] = (angulo_3d if torso_3d.get("valida") is True
                                and _finito(angulo_3d) and 0 <= angulo_3d <= 90 else None)
        muestra["postura"], muestra["fuente"] = self._clasificar(muestra)
        self._cuerpo = self._evaluar_cuerpo(medicion, muestra)
        muestra["postura"] = self._cuerpo["postura"]
        horizontal = self._cuerpo["compatible_suelo"]
        if not horizontal:
            self._horizontal_desde = None
        elif self._horizontal_desde is None:
            self._horizontal_desde = timestamp
        velocidad, descenso, referencia = self._observar(muestra)
        giro, descenso_corporal, cambio_postura, fuente_giro = self._evidencia_postura(muestra, referencia)
        metricas.update(velocidad_torsos_s=velocidad, descenso_torsos=descenso,
                        cambio_angulo_grados=giro, descenso_corporal_torsos=descenso_corporal, fuente_giro=fuente_giro)
        if self._episodio_id is None:
            self._monitorizar(muestra, horizontal, velocidad, descenso, referencia, cambio_postura, eventos)
        self._resolver_caida(timestamp, eventos)
        if self.estado in ("EN_SUELO", "RECUPERANDOSE"):
            self._avanzar_episodio(muestra, eventos)
        return self._resultado(timestamp, "VALIDO", eventos, metricas, "Medicion valida")

    def _resolver_caida(self, timestamp, eventos):
        if self.estado != "CAYENDO":
            return
        limite_caida = self._inicio_caida + self.deteccion["tiempo_maximo_caida_s"]
        permanencia = self.deteccion["permanencia_cambio_postura_s"]
        candidato_en_plazo = self._horizontal_desde is not None and self._horizontal_desde <= limite_caida
        # Solo se completa un candidato ya iniciado; no se renueva el plazo de caida.
        if candidato_en_plazo and timestamp - self._horizontal_desde >= permanencia:
            self._entrar_suelo(timestamp, eventos, timestamp - self._horizontal_desde)
        elif (timestamp > limite_caida
              and (not candidato_en_plazo or timestamp > limite_caida + permanencia)):
            self._emitir(eventos, "episodio_descartado", timestamp, "vencimiento")
            self._limpiar_episodio()
            self.estado = "NORMAL"

    def _clasificar(self, muestra):
        angulo = muestra["angulo_3d"]
        if angulo is not None:
            self._ultima_3d = muestra["timestamp"]
            fuente = "3D"
            horizontal = angulo >= self.deteccion["angulo_acostado_grados"]
            vertical = angulo <= self.recuperacion["angulo_vertical_grados"]
        else:
            if (self._ultima_3d is not None
                    and muestra["timestamp"] - self._ultima_3d <= self.seguimiento["transicion_postura_s"]):
                return "INDETERMINADA", "ESPERA_3D"
            fuente = "2D"
            angulo = muestra["angulo"]
            if angulo is None:
                horizontal = muestra["aspecto"] >= self.deteccion["aspecto_acostado"]
                vertical = muestra["aspecto"] <= self.deteccion["aspecto_vertical"]
            else:
                horizontal = (angulo >= self.deteccion["angulo_acostado_grados"]
                              and muestra["aspecto"] >= self.deteccion["aspecto_vertical"])
                vertical = angulo <= self.recuperacion["angulo_vertical_grados"]
        if horizontal:
            return "HORIZONTAL", fuente
        return ("VERTICAL" if vertical else "INTERMEDIA"), fuente

    def _evaluar_cuerpo(self, medicion, muestra):
        postura = muestra["postura"]
        piernas = medicion.get("mediciones_3d", {})
        apoyos = []
        problemas = []
        flexion = False
        alguna_valida = False
        pierna_acostada = False
        for lado in ("izquierda", "derecha"):
            pierna = piernas.get(lado, {})
            valores = [pierna.get(nombre) for nombre in ("inclinacion_muslo_grados", "inclinacion_pierna_inferior_grados",
                                                        "angulo_cadera_grados", "angulo_rodilla_grados")]
            if (pierna.get("valida") is not True or not all(_finito(valor) for valor in valores)
                    or not all(0 <= valor <= 90 for valor in valores[:2])
                    or not all(0 <= valor <= 180 for valor in valores[2:])):
                continue
            alguna_valida = True
            muslo, inferior, cadera, rodilla = valores
            extendida = (cadera >= self.recuperacion["angulo_cadera_minimo_grados"]
                         and rodilla >= self.recuperacion["angulo_rodilla_minimo_grados"])
            if (extendida or (muslo >= self.deteccion["angulo_acostado_grados"]
                             and (inferior >= self.deteccion["angulo_acostado_grados"]
                                  or cadera >= self.recuperacion["angulo_cadera_minimo_grados"]))):
                pierna_acostada = True
            faltas = []
            if muslo > self.recuperacion["inclinacion_muslo_maxima_grados"]:
                faltas.append(f"muslo>{self.recuperacion['inclinacion_muslo_maxima_grados']:g}")
            if inferior > self.recuperacion["inclinacion_pierna_inferior_maxima_grados"]:
                faltas.append(f"inferior>{self.recuperacion['inclinacion_pierna_inferior_maxima_grados']:g}")
            if cadera < self.recuperacion["angulo_cadera_minimo_grados"]:
                faltas.append(f"cadera<{self.recuperacion['angulo_cadera_minimo_grados']:g}")
                flexion = True
            if rodilla < self.recuperacion["angulo_rodilla_minimo_grados"]:
                faltas.append(f"rodilla<{self.recuperacion['angulo_rodilla_minimo_grados']:g}")
                flexion = True
            if faltas:
                problemas.append(f"{lado}: {', '.join(faltas)}")
            else:
                apoyos.append(lado)
        cuerpo = {"postura": postura, "fuente_postura": muestra["fuente"], "fuente_pie": "--",
                  "clasificacion": postura, "pierna": None, "de_pie": False,
                  "compatible_suelo": False, "intento": False,
                  "motivo_intento": "Sin evidencia de incorporacion", "motivo_pie": "Torso no vertical",
                  "intermedia_observable": postura == "INTERMEDIA" or (postura == "VERTICAL" and flexion)}
        if postura == "HORIZONTAL":
            # Una flexion del torso sobre piernas de apoyo no demuestra estar acostado.
            cuerpo["compatible_suelo"] = (pierna_acostada if alguna_valida else
                                            muestra["aspecto"] >= self.deteccion["aspecto_acostado"])
            cuerpo["clasificacion"] = "ACOSTADA" if cuerpo["compatible_suelo"] else "TORSO_INCLINADO"
            cuerpo["motivo_intento"] = "Torso horizontal; sin evidencia de incorporacion"
            if cuerpo["compatible_suelo"]:
                return cuerpo
            postura = "INTERMEDIA"
            cuerpo["postura"] = postura
            cuerpo["intermedia_observable"] = True
        if postura == "INDETERMINADA":
            cuerpo["motivo_pie"] = "Perdida breve de torso 3D; esperando evidencia actual"
            cuerpo["motivo_intento"] = cuerpo["motivo_pie"]
            return cuerpo
        if flexion and cuerpo["clasificacion"] != "TORSO_INCLINADO":
            cuerpo["clasificacion"] = "SENTADA_O_INCORPORANDOSE"
        if postura == "VERTICAL" and muestra["fuente"] == "3D" and apoyos:
            cuerpo.update(de_pie=True, clasificacion="DE_PIE", fuente_pie="3D", pierna=apoyos[0],
                          motivo_pie="Torso vertical y una pierna compatible con estar de pie")
        elif (postura == "VERTICAL" and self._referencia is not None
              and (not alguna_valida or (muestra["fuente"] == "2D" and apoyos))):
            altura = (muestra["cadera_y"] - self._referencia["cadera_y"]) / self._referencia["torso"]
            if (muestra["aspecto"] <= self.deteccion["aspecto_vertical"]
                    and altura <= self.recuperacion["tolerancia_cadera_torsos"]):
                cuerpo.update(de_pie=True, clasificacion="VERTICAL_CON_RESPALDO_2D", fuente_pie="2D",
                              motivo_pie="Aspecto vertical y altura de cadera compatible con la referencia")
            else:
                cuerpo["motivo_pie"] = "Respaldo 2D: aspecto o altura de cadera incompatibles"
        elif postura == "VERTICAL":
            cuerpo["motivo_pie"] = problemas[0] if problemas else "Falta pierna 3D completa o referencia 2D"
        anterior = next((anterior for anterior in reversed(self._historial)
                         if anterior["timestamp"] <= muestra["timestamp"] - self.deteccion["ventana_velocidad_s"]), None)
        if anterior is not None:
            ascenso_caderas = (anterior["cadera_y"] - muestra["cadera_y"]) / anterior["torso"]
            referencia = self._postura_suelo
            enderezamiento = False
            ascenso_hombros = None
            if referencia is not None:
                clave = "angulo_3d" if muestra["angulo_3d"] is not None and referencia["angulo_3d"] is not None else "angulo"
                enderezamiento = (referencia[clave] is not None and muestra[clave] is not None
                                  and referencia[clave] - muestra[clave] >= self.deteccion["cambio_angulo_grados"])
                if referencia["hombros_y"] is not None and muestra["hombros_y"] is not None:
                    ascenso_hombros = (referencia["hombros_y"] - muestra["hombros_y"]) / referencia["torso"]
            incorporacion = (enderezamiento and ascenso_hombros is not None
                             and ascenso_hombros >= self.deteccion["descenso_postura_torsos"])
            extension = referencia is not None and ascenso_caderas >= self.deteccion["descenso_postura_torsos"]
            descendiendo = ascenso_caderas < -self.recuperacion["tolerancia_cadera_torsos"]
            cuerpo["intento"] = not descendiendo and (incorporacion or extension)
            if cuerpo["intento"]:
                cuerpo["motivo_intento"] = ("Torso enderezado y hombros elevados respecto del suelo" if incorporacion
                                             else "Ascenso de caderas compatible con incorporacion")
                if flexion:
                    cuerpo["motivo_intento"] += "; articulaciones flexionadas, sin confirmar postura de pie"
            elif descendiendo:
                cuerpo["motivo_intento"] = "Caderas en descenso; no demuestra incorporacion"
        if cuerpo["de_pie"]:
            cuerpo["intento"] = True
            cuerpo["motivo_intento"] = "Evidencia corporal de postura de pie"
        return cuerpo

    def _observar(self, muestra):
        timestamp = muestra["timestamp"]
        # Se conserva una muestra anterior al borde de la ventana, igual que en el original.
        while (len(self._historial) > 1
               and self._historial[1]["timestamp"] <= timestamp - self.deteccion["ventana_postura_s"]):
            self._historial.popleft()
        referencia_movimiento = None
        for anterior in self._historial:
            if anterior["timestamp"] <= timestamp - self.deteccion["ventana_velocidad_s"]:
                referencia_movimiento = anterior
        referencia = next((anterior for anterior in self._historial if anterior["postura"] in ("VERTICAL", "INTERMEDIA")), None)
        if muestra["angulo_3d"] is not None:
            referencia_3d = next((anterior for anterior in self._historial
                                  if anterior["postura"] in ("VERTICAL", "INTERMEDIA")
                                  and anterior["angulo_3d"] is not None), None)
            if referencia_3d is not None:
                referencia = referencia_3d
        self._historial.append(muestra)
        if referencia_movimiento is None:
            return None, None, referencia
        descenso = (muestra["cadera_y"] - referencia_movimiento["cadera_y"]) / referencia_movimiento["torso"]
        velocidad = descenso / (timestamp - referencia_movimiento["timestamp"])
        return velocidad, descenso, referencia

    def _evidencia_postura(self, muestra, referencia):
        if referencia is None:
            return None, None, False, "--"
        descenso = (muestra["cadera_y"] - referencia["cadera_y"]) / referencia["torso"]
        if muestra["hombros_y"] is not None and referencia["hombros_y"] is not None:
            descenso = max(descenso, (muestra["hombros_y"] - referencia["hombros_y"]) / referencia["torso"])
        if muestra["angulo_3d"] is not None and referencia["angulo_3d"] is not None:
            clave, fuente = "angulo_3d", "3D"
        else:
            clave, fuente = "angulo", "2D"
        if muestra[clave] is not None and referencia[clave] is not None:
            giro = muestra[clave] - referencia[clave]
            cambio = giro >= self.deteccion["cambio_angulo_grados"]
            rotacion = giro >= self.deteccion["rotacion_suficiente_grados"]
        else:
            giro = None
            cambio = muestra["aspecto"] - referencia["aspecto"] >= self.deteccion["cambio_aspecto"]
            rotacion = False
        candidato = cambio and (descenso >= self.deteccion["descenso_postura_torsos"] or rotacion)
        return giro, descenso, candidato, fuente

    def _monitorizar(self, muestra, horizontal, velocidad, descenso, referencia, cambio_postura, eventos):
        timestamp = muestra["timestamp"]
        self.estado = "NORMAL"
        if not (horizontal and cambio_postura):
            self._postura_desde = None
        elif self._postura_desde is None:
            self._postura_desde = timestamp
        if (referencia is not None and velocidad is not None
                and velocidad >= self.deteccion["velocidad_caida_torsos_s"]
                and descenso >= self.deteccion["descenso_minimo_torsos"]):
            self._iniciar_episodio("descenso_rapido", referencia)
            self.estado = "CAYENDO"
            self._inicio_caida = timestamp
            self._emitir(eventos, "caida_iniciada", timestamp)
        elif (self._postura_desde is not None
              and timestamp - self._postura_desde >= self.deteccion["permanencia_cambio_postura_s"]):
            self._iniciar_episodio("cambio_postura", referencia)
            self._emitir(eventos, "caida_sospechada", timestamp)
            self._entrar_suelo(timestamp, eventos, timestamp - self._horizontal_desde)
        elif (self._horizontal_desde is not None
              and timestamp - self._horizontal_desde >= self.deteccion["postura_persistente_s"]):
            self._iniciar_episodio("postura_persistente", referencia)
            self._emitir(eventos, "caida_sospechada", timestamp)
            self._entrar_suelo(timestamp, eventos, timestamp - self._horizontal_desde)

    def _iniciar_episodio(self, criterio, referencia):
        self._episodio_id = str(uuid4())
        self._criterio = criterio
        self._referencia = referencia

    def _entrar_suelo(self, timestamp, eventos, observado_s=0):
        self.estado = "EN_SUELO"
        self._suelo_s += observado_s
        self._episodio_anterior = timestamp
        self._actividad_anterior = "SUELO"
        self._emitir(eventos, "persona_en_suelo", timestamp)

    def _estabilizar_estado(self, objetivo, timestamp, eventos):
        if objetivo is None or objetivo == self.estado:
            self._transicion_objetivo = None
            self._transicion_desde = None
        elif objetivo != self._transicion_objetivo:
            self._transicion_objetivo = objetivo
            self._transicion_desde = timestamp
        elif timestamp - self._transicion_desde >= self.seguimiento["transicion_postura_s"]:
            self.estado = objetivo
            tipo = "recuperacion_iniciada" if objetivo == "RECUPERANDOSE" else "recuperacion_fallida"
            self._emitir(eventos, tipo, timestamp)
            self._transicion_objetivo = None
            self._transicion_desde = None

    def _avanzar_episodio(self, muestra, eventos):
        timestamp = muestra["timestamp"]
        transcurrido = 0 if self._episodio_anterior is None else timestamp - self._episodio_anterior
        postura = muestra["postura"]
        if postura == "HORIZONTAL":
            actividad, objetivo = "SUELO", "EN_SUELO"
            referencia = self._postura_suelo
            if referencia is None or self._actividad_anterior != "SUELO":
                self._postura_suelo = muestra
            else:
                # La referencia no sigue al torso mientras empieza a enderezarse.
                clave = "angulo_3d" if muestra["angulo_3d"] is not None and referencia["angulo_3d"] is not None else "angulo"
                if muestra[clave] is not None and (referencia[clave] is None or muestra[clave] >= referencia[clave]):
                    self._postura_suelo = muestra
            self._recuperacion_desde = None
            self._ultimo_pie_firme = None
            if self._actividad_anterior == "SUELO":
                self._suelo_s += transcurrido
        elif postura in ("VERTICAL", "INTERMEDIA"):
            objetivo = "RECUPERANDOSE" if self._cuerpo["intento"] else "EN_SUELO"
            if self._cuerpo["de_pie"]:
                actividad = "DE_PIE"
                self._ultimo_pie_firme = timestamp
                if self._recuperacion_desde is None:
                    self._recuperacion_desde = timestamp
            elif (postura == "VERTICAL" and muestra["fuente"] == "3D" and self._ultimo_pie_firme is not None
                  and timestamp - self._ultimo_pie_firme <= self.seguimiento["transicion_postura_s"]):
                # Cambiar de apoyo no reinicia la estabilidad; solo se confirma con evidencia actual.
                actividad, objetivo = "MARCHA", "RECUPERANDOSE"
                self._cuerpo["motivo_pie"] = "Cambio breve de apoyo; esperando una pierna compatible"
            else:
                actividad = "INTENTO"
                self._recuperacion_desde = None
                self._ultimo_pie_firme = None
                if self._actividad_anterior == "INTENTO":
                    pausa = min(transcurrido, max(0, self.recuperacion["pausa_intentos_maxima_s"] - self._pausa_intentos_s))
                    self._pausa_intentos_s += pausa
                    if self._cuerpo["intermedia_observable"] and self._intermedia_anterior:
                        self._intermedia_s += transcurrido - pausa
        else:
            actividad, objetivo = None, None
            self._recuperacion_desde = None
            self._ultimo_pie_firme = None
        self._estabilizar_estado(objetivo, timestamp, eventos)
        self._actividad_anterior = actividad
        self._intermedia_anterior = self._cuerpo["intermedia_observable"]
        self._episodio_anterior = timestamp
        if not self._confirmada and self._suelo_s + self._intermedia_s >= self.deteccion["confirmacion_suelo_s"]:
            self._confirmada = True
            self._emitir(eventos, "caida_confirmada", timestamp)
        if (self._cuerpo["de_pie"] and self._recuperacion_desde is not None and self.estado == "RECUPERANDOSE"
                and timestamp - self._recuperacion_desde >= self.recuperacion["estabilidad_s"]):
            self._emitir(eventos, "recuperacion_confirmada", timestamp)
            self._limpiar_episodio()
            self.estado = "NORMAL"

    def _motivo_invalido(self, medicion):
        if not isinstance(medicion.get("persona_presente"), bool):
            return "persona_presente debe ser un booleano"
        if not medicion["persona_presente"]:
            return "Sin persona detectada"
        if medicion.get("valida") is not True:
            return medicion.get("diagnostico") or "Medicion corporal invalida"
        visibilidad = medicion.get("visibilidad")
        if not _finito(visibilidad) or not 0 <= visibilidad <= 1:
            return "Visibilidad invalida"
        if visibilidad < self.visibilidad_minima:
            return "Baja visibilidad"
        caderas = medicion.get("centro_caderas")
        if not isinstance(caderas, (tuple, list)) or len(caderas) != 2 or not all(_finito(v) for v in caderas):
            return "Centro de caderas invalido"
        for nombre in ("longitud_torso", "aspecto"):
            if not _finito(medicion.get(nombre)) or medicion[nombre] <= 0:
                return f"{nombre} debe ser finito y positivo"
        hombros = medicion.get("centro_hombros")
        if hombros is not None and (not isinstance(hombros, (tuple, list)) or len(hombros) != 2
                                   or not all(_finito(v) for v in hombros)):
            return "Centro de hombros invalido"
        angulo = medicion.get("inclinacion_grados")
        if angulo is not None and (not _finito(angulo) or not 0 <= angulo <= 90):
            return "Inclinacion fuera del intervalo de 0 a 90 grados"
        return None

    def _interrumpir_continuidad(self):
        self._historial.clear()
        self._horizontal_desde = None
        self._postura_desde = None
        self._episodio_anterior = None
        self._actividad_anterior = None
        self._intermedia_anterior = False
        self._recuperacion_desde = None
        self._ultimo_pie_firme = None
        self._transicion_objetivo = None
        self._transicion_desde = None
        self._ultima_3d = None
        self._postura_suelo = None

    def _limpiar_episodio(self):
        self._episodio_id = None
        self._criterio = None
        self._referencia = None
        self._postura_suelo = None
        self._inicio_caida = None
        self._confirmada = False
        self._suelo_s = 0.0
        self._intermedia_s = 0.0
        self._pausa_intentos_s = 0.0
        self._episodio_anterior = None
        self._actividad_anterior = None
        self._intermedia_anterior = False
        self._recuperacion_desde = None
        self._ultimo_pie_firme = None
        self._transicion_objetivo = None
        self._transicion_desde = None
        self._horizontal_desde = None
        self._postura_desde = None

    def _emitir(self, eventos, tipo, timestamp, motivo=None):
        eventos.append({"id": str(uuid4()), "tipo": tipo, "timestamp": timestamp,
                        "episodio_id": self._episodio_id, "criterio": self._criterio,
                        "suelo_s": self._suelo_s, "intermedia_s": self._intermedia_s,
                        "confirmacion_s": self._suelo_s + self._intermedia_s, "motivo": motivo})

    def _resultado(self, timestamp, seguimiento, eventos, metricas, diagnostico):
        recuperacion_s = 0 if self._recuperacion_desde is None else timestamp - self._recuperacion_desde
        confirmacion_restante = None
        if self._episodio_id is not None and self.estado in ("EN_SUELO", "RECUPERANDOSE") and not self._confirmada:
            confirmacion_restante = max(0, self.deteccion["confirmacion_suelo_s"] - self._suelo_s - self._intermedia_s)
        return {
            "timestamp": timestamp, "estado": self.estado, "seguimiento": seguimiento,
            "episodio_id": self._episodio_id, "criterio": self._criterio,
            "confirmada": self._confirmada, "eventos": tuple(eventos), "diagnostico": diagnostico,
            "suelo_s": self._suelo_s, "confirmacion_restante_s": confirmacion_restante,
            "intermedia_s": self._intermedia_s, "confirmacion_s": self._suelo_s + self._intermedia_s,
            "pausa_intentos_restante_s": max(0, self.recuperacion["pausa_intentos_maxima_s"] - self._pausa_intentos_s),
            "cuerpo": self._cuerpo.copy(),
            "transicion_objetivo": self._transicion_objetivo,
            "transicion_restante_s": (None if self._transicion_desde is None else
                                       max(0, self.seguimiento["transicion_postura_s"] - (timestamp - self._transicion_desde))),
            "recuperacion_s": recuperacion_s,
            "recuperacion_restante_s": (None if self._recuperacion_desde is None
                                        else max(0, self.recuperacion["estabilidad_s"] - recuperacion_s)),
            "caida_restante_s": (None if self.estado != "CAYENDO"
                                 else max(0, self.deteccion["tiempo_maximo_caida_s"] - (timestamp - self._inicio_caida))),
            "candidato_horizontal_s": (0 if self._horizontal_desde is None or self.estado not in ("NORMAL", "CAYENDO")
                                       else timestamp - self._horizontal_desde),
            "segundos_desde_valida": None if self._ultima_valida is None else timestamp - self._ultima_valida,
            "metricas": metricas,
        }

    def finalizar(self) -> tuple:
        eventos = []
        if self._episodio_id is not None:
            self._emitir(eventos, "episodio_finalizado", self._ultimo_timestamp, "fin_ejecucion")
        self._limpiar_episodio()
        self._interrumpir_continuidad()
        self._seguido = False
        self.estado = "NORMAL"
        return tuple(eventos)
