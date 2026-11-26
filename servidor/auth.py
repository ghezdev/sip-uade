"""Argon2id y JWT; sin consultas SQL ni respuestas HTTP."""

import secrets
from datetime import datetime, timezone
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from argon2.profiles import RFC_9106_LOW_MEMORY

from database import leer_entorno


hasheador = PasswordHasher.from_parameters(RFC_9106_LOW_MEMORY)
# Verificar tambien cuando el email no existe, sin almacenar una clave de usuario.
HASH_FICTICIO = hasheador.hash(secrets.token_urlsafe(32))


def leer_configuracion():
    valores = leer_entorno(("JWT_SECRET", "JWT_EXPIRATION_MINUTES"))
    secreto = valores["JWT_SECRET"]
    if len(secreto.encode("utf-8")) < 32:
        raise ValueError("JWT_SECRET debe contener al menos 32 bytes aleatorios")
    try:
        minutos = int(valores["JWT_EXPIRATION_MINUTES"])
    except ValueError:
        raise ValueError("JWT_EXPIRATION_MINUTES debe ser un entero positivo") from None
    if minutos <= 0:
        raise ValueError("JWT_EXPIRATION_MINUTES debe ser un entero positivo")
    return {"secreto": secreto, "duracion_s": minutos * 60}


def generar_hash(password):
    return hasheador.hash(password)


def verificar_password(password, password_hash):
    try:
        return hasheador.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def generar_token(usuario_id, configuracion):
    ahora = int(datetime.now(timezone.utc).timestamp())
    contenido = {"sub": str(usuario_id), "iat": ahora,
                 "exp": ahora + configuracion["duracion_s"]}
    return jwt.encode(contenido, configuracion["secreto"], algorithm="HS256")


def validar_token(token, configuracion):
    contenido = jwt.decode(token, configuracion["secreto"], algorithms=["HS256"],
                           options={"require": ["sub", "iat", "exp"]})
    if (type(contenido["iat"]) is not int or type(contenido["exp"]) is not int
            or contenido["exp"] <= contenido["iat"]):
        raise jwt.InvalidTokenError("Fechas del token invalidas")
    try:
        return UUID(contenido["sub"])
    except ValueError:
        raise jwt.InvalidTokenError("Identidad del token invalida") from None
