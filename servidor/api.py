"""API local de cuentas, contactos, episodios y consulta de notificaciones."""

from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

import jwt
import psycopg
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import (AfterValidator, AwareDatetime, BaseModel, BeforeValidator, ConfigDict,
                      EmailStr, Field, SecretStr, ValidationError, model_validator)

import auth
import database
import notificaciones
from telegram import PATRON_USUARIO_TELEGRAM


def normalizar_nombre(valor):
    return " ".join(valor.split()) if isinstance(valor, str) else valor


def normalizar_email(valor):
    return valor.strip().lower() if isinstance(valor, str) else valor


def normalizar_usuario_telegram(valor):
    return valor.strip().removeprefix("@") if isinstance(valor, str) else valor


def validar_chat_id(valor):
    if valor == 0:
        raise ValueError("El Telegram Chat ID debe ser distinto de cero")
    return valor


Nombre = Annotated[str, BeforeValidator(normalizar_nombre), Field(min_length=1, max_length=100)]
Email = Annotated[EmailStr, BeforeValidator(normalizar_email), Field(max_length=254)]
Contrasena = Annotated[SecretStr, Field(min_length=4, max_length=64)]
ChatId = Annotated[int, Field(strict=True, ge=-(2**63), le=2**63 - 1), AfterValidator(validar_chat_id)]
UsuarioTelegram = Annotated[str, BeforeValidator(normalizar_usuario_telegram),
                            Field(pattern="^" + PATRON_USUARIO_TELEGRAM + "$", min_length=5, max_length=32)]


class Registro(BaseModel):
    model_config = ConfigDict(extra="forbid")
    first_name: Nombre
    last_name: Nombre
    email: Email
    password: Contrasena
    telegram_username: UsuarioTelegram | None = None


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: Email
    password: SecretStr = Field(min_length=1, max_length=64)


class ActualizacionParcial(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validar_campos(self):
        cambios = self.model_dump(exclude_unset=True)
        if not cambios or any(valor is None and campo != "telegram_username" for campo, valor in cambios.items()):
            raise ValueError("Enviar al menos un campo y no utilizar valores nulos")
        return self


class ActualizacionUsuario(ActualizacionParcial):
    first_name: Nombre | None = None
    last_name: Nombre | None = None
    email: Email | None = None
    telegram_username: UsuarioTelegram | None = None


class CambioContrasena(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: SecretStr = Field(min_length=1, max_length=64)
    new_password: Contrasena


class NuevoContacto(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Nombre
    telegram_chat_id: ChatId


class ActualizacionContacto(ActualizacionParcial):
    name: Nombre | None = None
    telegram_chat_id: ChatId | None = None


class Contacto(BaseModel):
    id: UUID
    name: str
    telegram_chat_id: int


class Usuario(BaseModel):
    id: UUID
    first_name: str
    last_name: str
    email: str
    active: bool
    created_at: datetime
    telegram_username: str | None


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


def validar_fecha(valor):
    if not isinstance(valor, (str, datetime)):
        raise ValueError("Usar una fecha ISO 8601 con zona horaria")
    return valor


Fecha = Annotated[AwareDatetime, BeforeValidator(validar_fecha)]
EstadoEpisodio = Literal["CONFIRMADO", "RECUPERADO", "FINALIZADO"]
SegundosSuelo = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]


class Episodio(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    criterion: Literal["descenso_rapido", "cambio_postura", "postura_persistente"]
    status: EstadoEpisodio
    started_at: Fecha
    confirmed_at: Fecha
    recovered_at: Fecha | None = None
    ended_at: Fecha | None = None
    floor_seconds: SegundosSuelo

    @model_validator(mode="after")
    def validar_fechas(self):
        if self.confirmed_at < self.started_at:
            raise ValueError("La confirmacion no puede ser anterior al inicio")
        if self.status == "CONFIRMADO":
            if self.recovered_at is not None or self.ended_at is not None:
                raise ValueError("Un episodio confirmado no tiene recuperacion ni finalizacion")
        elif self.status == "RECUPERADO":
            if (self.recovered_at is None or self.ended_at != self.recovered_at
                    or self.recovered_at < self.confirmed_at):
                raise ValueError("Recuperacion posterior o igual a confirmacion y finalizacion coincidente requeridas")
        elif (self.recovered_at is not None or self.ended_at is None
              or self.ended_at < self.confirmed_at):
            raise ValueError("Finalizacion posterior o igual a confirmacion, sin recuperacion, requerida")
        return self


class ActualizacionEpisodio(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: EstadoEpisodio | None = None
    recovered_at: Fecha | None = None
    ended_at: Fecha | None = None
    floor_seconds: SegundosSuelo | None = None

    @model_validator(mode="after")
    def validar_campos(self):
        cambios = self.model_dump(exclude_unset=True)
        if not cambios or any(nombre in cambios and cambios[nombre] is None
                              for nombre in ("status", "floor_seconds")):
            raise ValueError("Enviar campos modificables; status y floor_seconds no admiten nulos")
        return self


class Notificacion(BaseModel):
    id: UUID
    episode_id: UUID
    contact_id: UUID
    telegram_chat_id: int
    kind: Literal["ALERTA", "RECUPERACION"]
    state: Literal["PENDING", "SENDING", "RETRY", "SENT", "FAILED", "UNKNOWN", "CANCELLED"]
    attempts: int
    created_at: datetime
    last_error: str | None


@asynccontextmanager
async def iniciar_aplicacion(app):
    app.state.configuracion_db = database.leer_configuracion()
    app.state.configuracion_jwt = auth.leer_configuracion()
    instancia = database.reservar_instancia(app.state.configuracion_db)
    try:
        try:
            with database.conectar(app.state.configuracion_db) as conexion:
                database.inicializar(conexion)
                database.recuperar_interrumpidas(conexion)
        except (psycopg.Error, OSError):
            raise RuntimeError("No se pudo inicializar PostgreSQL; revisar el servicio y schema.sql") from None
        yield
    finally:
        instancia.close()


app = FastAPI(title="CareWatch", version="6D.3", lifespan=iniciar_aplicacion, redoc_url=None)
bearer = HTTPBearer(auto_error=False)


@app.exception_handler(psycopg.Error)
def error_base_datos(request: Request, error: psycopg.Error):
    return JSONResponse(status_code=503, content={"detail": "PostgreSQL no disponible; intentar nuevamente"})


@app.exception_handler(RequestValidationError)
def error_validacion(request: Request, error: RequestValidationError):
    # El error estandar incluye input; no devolver contrasenas ni el cuerpo recibido.
    detalles = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in error.errors()]
    return JSONResponse(status_code=422, content={"detail": detalles})


def obtener_usuario(request: Request,
                    credenciales: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    no_autorizado = HTTPException(status_code=401, detail="Credenciales invalidas",
                                 headers={"WWW-Authenticate": "Bearer"})
    if credenciales is None:
        raise no_autorizado
    try:
        usuario_id = auth.validar_token(credenciales.credentials, request.app.state.configuracion_jwt)
    except jwt.InvalidTokenError:
        raise no_autorizado from None
    usuario = database.buscar_usuario_por_id(request.app.state.configuracion_db, usuario_id)
    if usuario is None or not usuario["active"]:
        raise no_autorizado
    return usuario


@app.get("/health")
def health(request: Request):
    database.comprobar_disponibilidad(request.app.state.configuracion_db)
    return {"status": "ok", "database": "ok"}


@app.post("/auth/register", status_code=201, response_model=Usuario)
def registrar(datos: Registro, request: Request):
    password_hash = auth.generar_hash(datos.password.get_secret_value())
    try:
        return database.registrar_usuario(request.app.state.configuracion_db, datos.first_name,
                                          datos.last_name, str(datos.email), password_hash, datos.telegram_username)
    except psycopg.errors.UniqueViolation as error:
        if error.diag.constraint_name == "users_email_key":
            raise HTTPException(status_code=409, detail="El email ya esta registrado") from None
        raise


@app.post("/auth/login", response_model=Token)
def login(datos: Login, request: Request):
    usuario = database.buscar_usuario_por_email(request.app.state.configuracion_db, str(datos.email))
    password_hash = usuario["password_hash"] if usuario else auth.HASH_FICTICIO
    password_valida = auth.verificar_password(datos.password.get_secret_value(), password_hash)
    if not password_valida or usuario is None or not usuario["active"]:
        raise HTTPException(status_code=401, detail="Credenciales invalidas",
                            headers={"WWW-Authenticate": "Bearer"})
    configuracion = request.app.state.configuracion_jwt
    return {"access_token": auth.generar_token(usuario["id"], configuracion),
            "token_type": "bearer", "expires_in": configuracion["duracion_s"]}


@app.get("/users/me", response_model=Usuario)
def mi_cuenta(usuario: Annotated[dict, Depends(obtener_usuario)]):
    return usuario


@app.patch("/users/me", response_model=Usuario)
def actualizar_mi_cuenta(datos: ActualizacionUsuario, request: Request,
                         usuario: Annotated[dict, Depends(obtener_usuario)]):
    try:
        actualizado = database.actualizar_usuario(request.app.state.configuracion_db, usuario["id"],
                                                  datos.model_dump(exclude_unset=True))
    except psycopg.errors.UniqueViolation as error:
        if error.diag.constraint_name == "users_email_key":
            raise HTTPException(status_code=409, detail="El email ya esta registrado") from None
        raise
    if actualizado is None:
        raise HTTPException(status_code=401, detail="Credenciales invalidas")
    return actualizado


@app.patch("/users/me/password", status_code=204, response_class=Response)
def cambiar_contrasena(datos: CambioContrasena, request: Request,
                       usuario: Annotated[dict, Depends(obtener_usuario)]):
    configuracion = request.app.state.configuracion_db
    hash_actual = database.buscar_hash_usuario(configuracion, usuario["id"])
    if hash_actual is None:
        raise HTTPException(status_code=401, detail="Credenciales invalidas")
    if not auth.verificar_password(datos.current_password.get_secret_value(), hash_actual):
        raise HTTPException(status_code=400, detail="La contrasena actual es incorrecta")
    hash_nuevo = auth.generar_hash(datos.new_password.get_secret_value())
    if not database.actualizar_contrasena(configuracion, usuario["id"], hash_actual, hash_nuevo):
        raise HTTPException(status_code=409, detail="La cuenta cambio; volver a intentar")
    return Response(status_code=204)


@app.get("/contacts", response_model=list[Contacto])
def listar_contactos(request: Request, usuario: Annotated[dict, Depends(obtener_usuario)]):
    return database.listar_contactos(request.app.state.configuracion_db, usuario["id"])


@app.post("/contacts", status_code=201, response_model=Contacto)
def agregar_contacto(datos: NuevoContacto, request: Request,
                     usuario: Annotated[dict, Depends(obtener_usuario)]):
    contacto = database.agregar_contacto(request.app.state.configuracion_db, usuario["id"],
                                         datos.name, datos.telegram_chat_id)
    if contacto is None:
        raise HTTPException(status_code=409, detail="El Chat ID ya esta registrado")
    return contacto


@app.patch("/contacts/{id}", response_model=Contacto)
def modificar_contacto(id: UUID, datos: ActualizacionContacto, request: Request,
                       usuario: Annotated[dict, Depends(obtener_usuario)]):
    try:
        contacto = database.actualizar_contacto(request.app.state.configuracion_db, usuario["id"],
                                                id, datos.model_dump(exclude_unset=True))
    except psycopg.errors.UniqueViolation as error:
        if error.diag.constraint_name == "trusted_contacts_user_id_telegram_chat_id_key":
            raise HTTPException(status_code=409, detail="El Chat ID ya esta registrado") from None
        raise
    if contacto is None:
        raise HTTPException(status_code=404, detail="Contacto no encontrado")
    return contacto


@app.delete("/contacts/{id}", status_code=204, response_class=Response)
def eliminar_contacto(id: UUID, request: Request,
                      usuario: Annotated[dict, Depends(obtener_usuario)]):
    if not database.eliminar_contacto(request.app.state.configuracion_db, usuario["id"], id):
        raise HTTPException(status_code=404, detail="Contacto no encontrado")
    return Response(status_code=204)


@app.post("/episodes", status_code=201, response_model=Episodio)
def registrar_episodio(datos: Episodio, request: Request, response: Response, tareas: BackgroundTasks,
                       usuario: Annotated[dict, Depends(obtener_usuario)]):
    nuevos = datos.model_dump()
    with database.conectar(request.app.state.configuracion_db) as conexion:
        creado = database.insertar_episodio(conexion, usuario["id"], nuevos)
        if creado is not None:
            if datos.status == "CONFIRMADO":
                database.preparar_alertas(conexion, usuario["id"], datos.id)
                tareas.add_task(notificaciones.procesar, request.app.state.configuracion_db,
                                usuario["id"], datos.id)
            return creado
        existente = database.buscar_episodio(conexion, usuario["id"], datos.id, bloquear=True)
        if existente is None:
            raise HTTPException(status_code=404, detail="Episodio no encontrado")
        iguales = existente == nuevos
        # Sin historial de peticiones, solo admitir un alta confirmada compatible y atrasada.
        atrasado = (datos.status == "CONFIRMADO" and existente["status"] in ("RECUPERADO", "FINALIZADO")
                    and all(existente[c] == nuevos[c] for c in ("id", "criterion", "started_at", "confirmed_at"))
                    and datos.floor_seconds <= existente["floor_seconds"])
        if not iguales and not atrasado:
            raise HTTPException(status_code=409, detail="El UUID ya tiene datos incompatibles")
        response.status_code = 200
        return existente


@app.patch("/episodes/{id}", response_model=Episodio)
def modificar_episodio(id: UUID, datos: ActualizacionEpisodio, request: Request, tareas: BackgroundTasks,
                       usuario: Annotated[dict, Depends(obtener_usuario)]):
    with database.conectar(request.app.state.configuracion_db) as conexion:
        anterior = database.buscar_episodio(conexion, usuario["id"], id, bloquear=True)
        if anterior is None:
            raise HTTPException(status_code=404, detail="Episodio no encontrado")
        combinado = anterior | datos.model_dump(exclude_unset=True)
        if combinado == anterior:
            return anterior
        if anterior["status"] != "CONFIRMADO":
            raise HTTPException(status_code=409, detail="El episodio ya tiene un estado terminal")
        try:
            validado = Episodio.model_validate(combinado)
        except ValidationError as error:
            raise RequestValidationError(error.errors()) from None
        if validado.floor_seconds < anterior["floor_seconds"]:
            raise HTTPException(status_code=409, detail="El tiempo en suelo no puede disminuir")
        actualizado = database.actualizar_episodio(conexion, usuario["id"], id, validado.model_dump())
        if validado.status == "RECUPERADO":
            database.preparar_recuperaciones(conexion, usuario["id"], id)
            tareas.add_task(notificaciones.procesar, request.app.state.configuracion_db, usuario["id"], id)
        return actualizado


@app.get("/episodes", response_model=list[Episodio])
def listar_episodios(request: Request, usuario: Annotated[dict, Depends(obtener_usuario)]):
    with database.conectar(request.app.state.configuracion_db) as conexion:
        return database.listar_episodios(conexion, usuario["id"])


@app.get("/episodes/{id}", response_model=Episodio)
def consultar_episodio(id: UUID, request: Request,
                       usuario: Annotated[dict, Depends(obtener_usuario)]):
    with database.conectar(request.app.state.configuracion_db) as conexion:
        episodio = database.buscar_episodio(conexion, usuario["id"], id)
    if episodio is None:
        raise HTTPException(status_code=404, detail="Episodio no encontrado")
    return episodio


@app.get("/episodes/{id}/notifications", response_model=list[Notificacion])
def consultar_notificaciones(id: UUID, request: Request,
                             usuario: Annotated[dict, Depends(obtener_usuario)]):
    with database.conectar(request.app.state.configuracion_db) as conexion:
        if database.buscar_episodio(conexion, usuario["id"], id) is None:
            raise HTTPException(status_code=404, detail="Episodio no encontrado")
        return database.listar_notificaciones(conexion, usuario["id"], id)
 
