"""Cuenta regresiva local y persistencia ordenada de episodios mediante ClienteAPI."""

from datetime import datetime, timedelta, timezone
import logging
from queue import Full, Queue
from threading import Event, Lock, Thread
import time

from api_client import ErrorAPI


REGISTRO = logging.getLogger(__name__)


class GestorAlertas:
    def __init__(self, configuracion, api=None):
        self.opciones = configuracion["alertas"]
        # Un video nunca puede usar persistencia, aunque reciba una API por error.
        self.api = api if configuracion["entrada"]["modo"] == "camara" else None
        self.simulacion = self.api is None
        self._intervalo_maximo = configuracion["seguimiento"]["intervalo_maximo_muestras_s"]
        self._espera_cierre = configuracion["ejecucion"]["espera_cierre_s"]
        self._origen_monotono = time.monotonic()
        self._origen_fecha = datetime.now(timezone.utc)
        self.episodios = {}
        self._actual = None
        self._candado = Lock()
        self._tareas = Queue(maxsize=self.opciones["capacidad_cola"])
        self._sesion_invalida = Event()
        self._drenado = Event()
        self._drenado.set()
        self._advertencia = ""
        self._cerrado = False
        self._hilo = None
        if not self.simulacion:
            self._hilo = Thread(target=self._trabajar, name="carewatch-api", daemon=True)
            self._hilo.start()

    @property
    def sesion_invalida(self):
        return self._sesion_invalida.is_set()

    def _fecha(self, timestamp):
        return (self._origen_fecha + timedelta(seconds=timestamp - self._origen_monotono)).isoformat()

    def actualizar(self, resultado):
        with self._candado:
            if self._cerrado:
                return self._resumen()
            timestamp = resultado["timestamp"]
            for evento in resultado["eventos"]:
                episodio_id = evento["episodio_id"]
                if episodio_id is None:
                    continue
                if episodio_id not in self.episodios:
                    self.episodios[episodio_id] = {
                        "id": episodio_id, "criterion": evento["criterio"],
                        "started_at": self._fecha(evento["timestamp"]), "confirmed_at": None,
                        "recovered_at": None, "ended_at": None, "floor_seconds": evento["suelo_s"],
                        "local": "IDLE", "objetivo": None, "remoto": None, "incierto": False,
                        "en_cola": False, "version": 0, "alta": None, "mensaje": "", "bloqueado": False,
                    }
                episodio = self.episodios[episodio_id]
                episodio["floor_seconds"] = evento["suelo_s"]
                if evento["tipo"] == "caida_confirmada":
                    self._actual = episodio_id
                    episodio.update(confirmed_at=self._fecha(evento["timestamp"]), local="COUNTDOWN",
                                    restante_s=self.opciones["espera_envio_s"], pausa_s=0.0,
                                    pausada=False, ultimo=evento["timestamp"], mensaje="Caida confirmada")
                elif evento["tipo"] == "recuperacion_confirmada":
                    if episodio["confirmed_at"] is not None:
                        episodio["local"] = "CANCELLED" if episodio["objetivo"] is None else "RECOVERED"
                        episodio["pausada"] = False
                        episodio["recovered_at"] = self._fecha(evento["timestamp"])
                        episodio["ended_at"] = episodio["recovered_at"]
                        self._solicitar(episodio, "RECUPERADO")
                    else:
                        del self.episodios[episodio_id]
                elif evento["tipo"] == "episodio_descartado" and episodio["confirmed_at"] is None:
                    del self.episodios[episodio_id]
            for episodio_id, episodio in self.episodios.items():
                if resultado["episodio_id"] == episodio_id:
                    episodio["floor_seconds"] = resultado["suelo_s"]
                if episodio["local"] != "COUNTDOWN":
                    continue
                transcurrido = timestamp - episodio["ultimo"]
                valido = resultado["seguimiento"] == "VALIDO" and resultado["episodio_id"] == episodio_id
                pausa = 0
                if episodio["pausada"] and valido and transcurrido <= self._intervalo_maximo:
                    pausa = min(transcurrido, self.opciones["espera_envio_s"] - episodio["pausa_s"])
                episodio["pausa_s"] += pausa
                episodio["restante_s"] = max(0, episodio["restante_s"] - transcurrido + pausa)
                episodio["ultimo"] = timestamp
                episodio["pausada"] = (valido and resultado["estado"] == "RECUPERANDOSE"
                                       and episodio["pausa_s"] < self.opciones["espera_envio_s"]
                                       and episodio["restante_s"] > 0)
                if episodio["restante_s"] == 0:
                    episodio.update(local="DISPATCHED", pausada=False)
                    self._solicitar(episodio, "CONFIRMADO")
            return self._resumen()

    def _solicitar(self, episodio, objetivo):
        episodio["objetivo"] = objetivo
        episodio["version"] += 1
        episodio["mensaje"] = "Registrando caida" if objetivo == "CONFIRMADO" else "Registrando cierre del episodio"
        if self.simulacion:
            episodio["mensaje"] = "Simulacion local: sin registro ni alertas"
        elif self.sesion_invalida:
            episodio["mensaje"] = "Sesion expirada: episodio no registrado"
        elif episodio["bloqueado"]:
            episodio["mensaje"] = "No se pudo registrar el episodio; consulta el historial"
        elif not episodio["en_cola"]:
            self._encolar(episodio)

    def _encolar(self, episodio):
        try:
            self._tareas.put_nowait(episodio["id"])
            episodio["en_cola"] = True
            self._drenado.clear()
        except Full:
            episodio["mensaje"] = "No se pudo registrar: cola de operaciones llena"
            self._advertencia = "No se puede garantizar el registro ni las alertas"

    def _datos(self, episodio):
        return {campo: episodio[campo] for campo in
                ("id", "criterion", "started_at", "confirmed_at", "recovered_at", "ended_at", "floor_seconds")} | {
                    "status": episodio["objetivo"]}

    def _trabajar(self):
        while True:
            episodio_id = self._tareas.get()
            if episodio_id is None:
                return
            with self._candado:
                episodio = self.episodios[episodio_id]
                version = episodio["version"]
            if not self.sesion_invalida:
                try:
                    self._sincronizar(episodio_id)
                except ErrorAPI as error:
                    with self._candado:
                        if error.codigo_http == 401:
                            self._sesion_invalida.set()
                            self._advertencia = "Sesion expirada: sin registro ni alertas. Finaliza el monitoreo e inicia sesion"
                        else:
                            episodio["bloqueado"] = not self._transitorio(error)
                            self._advertencia = ("Sin conexion con el servidor. No se puede garantizar el registro ni las alertas"
                                                 if self._transitorio(error) else "No se pudo registrar el episodio; consulta el historial")
                        episodio["mensaje"] = ("No se pudo confirmar el registro"
                                               if episodio["incierto"] else "No se pudo registrar el episodio")
                        REGISTRO.warning("%s", self._advertencia)
            else:
                with self._candado:
                    episodio["mensaje"] = "Sesion expirada: episodio no registrado"
            with self._candado:
                episodio["en_cola"] = False
                # Una recuperación/cierre llegado durante la petición tiene su propia oportunidad acotada.
                remoto = episodio["remoto"]
                if (not self.sesion_invalida and not episodio["bloqueado"] and episodio["version"] != version
                        and (remoto is None or remoto["status"] != episodio["objetivo"])):
                    self._encolar(episodio)
                if self._tareas.empty():
                    self._drenado.set()

    @staticmethod
    def _transitorio(error):
        return error.codigo_http is None or error.codigo_http in (408, 429) or error.codigo_http >= 500

    def _consultar(self, episodio_id):
        for intento in range(self.opciones["intentos_http"]):
            try:
                return self.api.obtener_episodio(episodio_id)
            except ErrorAPI as error:
                if error.codigo_http == 404:
                    return None
                if not self._transitorio(error) or intento + 1 == self.opciones["intentos_http"]:
                    raise
                time.sleep(self.opciones["espera_reintento_http_s"])

    @staticmethod
    def _misma_caida(remoto, datos):
        return (str(remoto["id"]) == datos["id"] and remoto["criterion"] == datos["criterion"]
                and all(datetime.fromisoformat(remoto[campo].replace("Z", "+00:00")) ==
                        datetime.fromisoformat(datos[campo].replace("Z", "+00:00"))
                        for campo in ("started_at", "confirmed_at")))

    def _sincronizar(self, episodio_id):
        intentos = 0
        operacion_anterior = None
        while not self.sesion_invalida:
            with self._candado:
                episodio = self.episodios[episodio_id]
                incierto = episodio["incierto"]
            if incierto:
                remoto = self._consultar(episodio_id)
                with self._candado:
                    if remoto is not None and not self._misma_caida(remoto, self._datos(episodio)):
                        raise ErrorAPI("El identificador corresponde a otra caida", codigo_http=409)
                    episodio.update(remoto=remoto, incierto=False)
            with self._candado:
                datos = self._datos(episodio)
                remoto = episodio["remoto"]
                if remoto is not None and remoto["status"] == datos["status"]:
                    episodio["mensaje"] = ("Caida registrada. Alerta solicitada al servidor"
                                           if datos["status"] == "CONFIRMADO" else
                                           "Recuperacion registrada" if datos["status"] == "RECUPERADO" else
                                           "Episodio finalizado sin recuperacion confirmada")
                    self._advertencia = ""
                    return
                if remoto is not None and remoto["status"] != "CONFIRMADO":
                    raise ErrorAPI("El episodio ya tiene un cierre incompatible", codigo_http=409)
                operacion = ("POST" if remoto is None else "PATCH", datos["status"])
                if operacion != operacion_anterior:
                    intentos = 0
                    operacion_anterior = operacion
                if intentos == self.opciones["intentos_http"]:
                    raise ErrorAPI("Agotados los intentos de registro", resultado_incierto=episodio["incierto"])
                # Repetir un alta CONFIRMADO conserva exactamente el cuerpo original.
                if operacion == ("POST", "CONFIRMADO"):
                    if episodio["alta"] is None:
                        episodio["alta"] = datos.copy()
                    datos = episodio["alta"].copy()
                intentos += 1
            try:
                if operacion[0] == "POST":
                    recibidos = datos.copy()
                    recibidos.pop("id")
                    respuesta = self.api.registrar_episodio(episodio_id, **recibidos)
                else:
                    respuesta = self.api.actualizar_episodio(episodio_id, **{
                        campo: datos[campo] for campo in ("status", "recovered_at", "ended_at", "floor_seconds")})
            except ErrorAPI as error:
                if error.codigo_http == 409 and operacion[0] == "POST" and datos["status"] != "CONFIRMADO":
                    # El POST anterior pudo terminar después del GET que todavía devolvió 404.
                    remoto = self._consultar(episodio_id)
                    if remoto is not None and remoto["status"] == "CONFIRMADO" and self._misma_caida(remoto, datos):
                        with self._candado:
                            episodio.update(remoto=remoto, incierto=False)
                        continue
                with self._candado:
                    episodio["incierto"] = error.resultado_incierto
                    self._advertencia = ("Sin conexion con el servidor. No se puede garantizar el registro ni las alertas"
                                         if self._transitorio(error) else "No se pudo registrar el episodio")
                if not self._transitorio(error):
                    raise
                time.sleep(self.opciones["espera_reintento_http_s"])
            else:
                with self._candado:
                    episodio.update(remoto=respuesta, incierto=False)

    def _resumen(self):
        episodio = self.episodios.get(self._actual)
        resumen = {"simulacion": self.simulacion, "estado": "IDLE", "mensaje": "Monitoreo activo",
                   "restante_s": None, "pausada": False, "pausa_s": 0, "advertencia": self._advertencia}
        if episodio is not None:
            resumen.update(estado=episodio["local"], mensaje=episodio["mensaje"],
                           restante_s=episodio.get("restante_s"), pausada=episodio.get("pausada", False),
                           pausa_s=episodio.get("pausa_s", 0))
        return resumen

    def cerrar(self, eventos=()):
        with self._candado:
            if self._cerrado:
                return
            self._cerrado = True
            for evento in eventos:
                episodio = self.episodios.get(evento["episodio_id"])
                if episodio is not None:
                    episodio["floor_seconds"] = evento["suelo_s"]
            for episodio in self.episodios.values():
                if episodio["confirmed_at"] is None or episodio["objetivo"] == "RECUPERADO":
                    continue
                episodio.update(local="FINALIZED", pausada=False, ended_at=self._fecha(time.monotonic()))
                self._solicitar(episodio, "FINALIZADO")
        if self._hilo is not None:
            if not self._drenado.wait(timeout=self._espera_cierre):
                print("Finalizando operaciones con el servidor; esperando la peticion en curso...")
                while self._hilo.is_alive() and not self._drenado.wait(timeout=self._espera_cierre):
                    pass
                if not self._drenado.is_set():
                    self._advertencia = "Trabajador interrumpido. No se pudo confirmar el registro; consulta el historial"
            if self._hilo.is_alive():
                self._tareas.put(None)
            # No reutilizar esta ClienteAPI con otra sesión mientras el trabajador conserve tareas.
            self._hilo.join()
            if self._advertencia:
                print(self._advertencia)
