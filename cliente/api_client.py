"""Peticiones síncronas a CareWatch; sesión únicamente en memoria, sin reintentos."""

import requests

from config import cargar_configuracion_api


NO_ENVIADO = object()  # Omitir conserva el usuario; None lo elimina.


class ErrorAPI(Exception):
    def __init__(self, mensaje, *, codigo_http=None, detalle=None, resultado_incierto=False):
        super().__init__(mensaje)
        self.codigo_http = codigo_http
        self.detalle = detalle
        self.resultado_incierto = resultado_incierto


class ClienteAPI:
    def __init__(self):
        configuracion = cargar_configuracion_api()
        self.url = configuracion["url"]
        self.timeout_s = configuracion["timeout_s"]
        self._token = None

    def _peticion(self, metodo, ruta, datos=None, *, autenticar=True, estados=(200,), tipo=dict):
        if autenticar and not self._token:
            raise ErrorAPI("Necesitás iniciar sesión para realizar esta operación.")
        cabeceras = {"Accept": "application/json", "Connection": "close"}
        if autenticar:
            cabeceras["Authorization"] = f"Bearer {self._token}"
        modifica = metodo != "GET"
        try:
            # requests.request crea y cierra su sesión; no conservar conexiones ni seguir redirecciones.
            with requests.request(metodo, self.url + ruta, json=datos, headers=cabeceras,
                                  timeout=self.timeout_s, allow_redirects=False) as respuesta:
                codigo = respuesta.status_code
                if autenticar and codigo == 401:
                    self._token = None
                if codigo == 204 and codigo in estados:
                    return None
                if codigo == 401:
                    mensaje = ("La sesión fue rechazada o venció; volvé a iniciar sesión." if autenticar
                               else "El correo o la contraseña son incorrectos, o la cuenta no está habilitada.")
                else:
                    mensaje = f"El servidor rechazó la operación (HTTP {codigo})."
                try:
                    contenido = respuesta.json()
                except requests.exceptions.JSONDecodeError:
                    if codigo in estados:
                        mensaje = "El servidor devolvió una respuesta sin JSON válido."
                    raise ErrorAPI(mensaje, codigo_http=codigo,
                                   resultado_incierto=modifica and (200 <= codigo < 400 or codigo >= 500)) from None
                if codigo not in estados:
                    detalle = contenido.get("detail") if isinstance(contenido, dict) else None
                    raise ErrorAPI(mensaje, codigo_http=codigo, detalle=detalle,
                                   resultado_incierto=modifica and (200 <= codigo < 400 or codigo >= 500))
                if not isinstance(contenido, tipo):
                    raise ErrorAPI("El servidor devolvió un formato de respuesta inesperado.",
                                   codigo_http=codigo, resultado_incierto=modifica)
                return contenido
        except requests.Timeout:
            raise ErrorAPI("Se agotó el tiempo de espera del servidor.",
                           resultado_incierto=modifica) from None
        except requests.ConnectionError:
            raise ErrorAPI("No se pudo completar la conexión con el servidor.",
                           resultado_incierto=modifica) from None
        except requests.RequestException:
            # No incluir excepciones de requests: pueden contener URL, cuerpo o credenciales.
            raise ErrorAPI("No se pudo completar la petición HTTP.",
                           resultado_incierto=modifica) from None

    def comprobar_conexion(self):
        resultado = self._peticion("GET", "/health", autenticar=False)
        if resultado.get("status") != "ok" or resultado.get("database") != "ok":
            raise ErrorAPI("El servidor no informó un estado saludable.", codigo_http=200)
        return resultado

    def registrarse(self, first_name, last_name, email, password, *, telegram_username=None):
        return self._peticion("POST", "/auth/register", {
            "first_name": first_name, "last_name": last_name, "email": email, "password": password,
            "telegram_username": telegram_username,
        }, autenticar=False, estados=(201,))

    def iniciar_sesion(self, email, password):
        resultado = self._peticion("POST", "/auth/login", {"email": email, "password": password},
                                   autenticar=False)
        token = resultado.get("access_token")
        if not isinstance(token, str) or not token.strip() or resultado.get("token_type") != "bearer":
            raise ErrorAPI("El servidor no devolvió una sesión válida.", codigo_http=200)
        # Reemplazar la sesión solo después de validar el resultado; no devolver ni imprimir el JWT.
        self._token = token

    def cerrar_sesion(self):
        self._token = None

    def obtener_perfil(self):
        return self._peticion("GET", "/users/me")

    def actualizar_perfil(self, *, first_name=None, last_name=None, email=None, telegram_username=NO_ENVIADO):
        datos = {k: v for k, v in {"first_name": first_name, "last_name": last_name, "email": email}.items()
                 if v is not None}
        if telegram_username is not NO_ENVIADO:
            datos["telegram_username"] = telegram_username
        return self._peticion("PATCH", "/users/me", datos)

    def cambiar_contrasena(self, current_password, new_password):
        return self._peticion("PATCH", "/users/me/password", {
            "current_password": current_password, "new_password": new_password,
        }, estados=(204,))

    def listar_contactos(self):
        return self._peticion("GET", "/contacts", tipo=list)

    def agregar_contacto(self, name, telegram_chat_id):
        return self._peticion("POST", "/contacts", {"name": name, "telegram_chat_id": telegram_chat_id},
                              estados=(201,))

    def actualizar_contacto(self, contacto_id, *, name=None, telegram_chat_id=None):
        datos = {k: v for k, v in {"name": name, "telegram_chat_id": telegram_chat_id}.items() if v is not None}
        return self._peticion("PATCH", f"/contacts/{contacto_id}", datos)

    def eliminar_contacto(self, contacto_id):
        return self._peticion("DELETE", f"/contacts/{contacto_id}", estados=(204,))

    def registrar_episodio(self, episodio_id, criterion, status, started_at, confirmed_at, floor_seconds,
                           *, recovered_at=None, ended_at=None):
        return self._peticion("POST", "/episodes", {
            "id": str(episodio_id), "criterion": criterion, "status": status,
            "started_at": started_at, "confirmed_at": confirmed_at, "floor_seconds": floor_seconds,
            "recovered_at": recovered_at, "ended_at": ended_at,
        }, estados=(200, 201))

    def actualizar_episodio(self, episodio_id, *, status=None, recovered_at=None, ended_at=None, floor_seconds=None):
        datos = {k: v for k, v in {"status": status, "recovered_at": recovered_at,
                                  "ended_at": ended_at, "floor_seconds": floor_seconds}.items() if v is not None}
        return self._peticion("PATCH", f"/episodes/{episodio_id}", datos)

    def listar_episodios(self):
        return self._peticion("GET", "/episodes", tipo=list)

    def obtener_episodio(self, episodio_id):
        return self._peticion("GET", f"/episodes/{episodio_id}")

    def listar_notificaciones(self, episodio_id):
        return self._peticion("GET", f"/episodes/{episodio_id}/notifications", tipo=list)
