"""Conexion, inicializacion transaccional y SQL del servidor."""

import os
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row


CARPETA_SERVIDOR = Path(__file__).resolve().parent
BLOQUEO_INSTANCIA = 0x4341524557415443  # Identificador tecnico de CareWatch.


def leer_entorno(nombres):
    valores = {nombre: os.environ[nombre] for nombre in nombres if nombre in os.environ}
    ruta = CARPETA_SERVIDOR / ".env"
    if ruta.is_file():
        for numero, linea in enumerate(ruta.read_text(encoding="utf-8-sig").splitlines(), start=1):
            linea = linea.strip()
            if not linea or linea.startswith("#"):
                continue
            nombre, separador, valor = linea.partition("=")
            nombre, valor = nombre.strip(), valor.strip()
            if nombre not in nombres:
                continue
            if not separador or (valor.startswith(("'", '"')) and (len(valor) < 2 or valor[-1] != valor[0])):
                raise ValueError(f"Revisar servidor/.env, linea {numero}")
            if valor.startswith(("'", '"')):
                valor = valor[1:-1]
            valores.setdefault(nombre, valor)
    for nombre in nombres:
        if not valores.get(nombre, "").strip():
            raise ValueError(f"Falta {nombre}: completar servidor/.env o el entorno del servidor")
    return valores


def leer_configuracion():
    valores = leer_entorno(("POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB", "POSTGRES_USER",
                           "POSTGRES_PASSWORD", "POSTGRES_CONNECT_TIMEOUT_S",
                           "POSTGRES_STATEMENT_TIMEOUT_MS", "POSTGRES_LOCK_TIMEOUT_MS"))

    def entero(nombre):
        try:
            valor = int(valores[nombre])
        except ValueError:
            raise ValueError(f"{nombre} debe ser un entero positivo") from None
        if valor <= 0:
            raise ValueError(f"{nombre} debe ser un entero positivo")
        return valor

    puerto = entero("POSTGRES_PORT")
    if puerto > 65535:
        raise ValueError("POSTGRES_PORT debe estar entre 1 y 65535")
    sentencia_ms = entero("POSTGRES_STATEMENT_TIMEOUT_MS")
    bloqueo_ms = entero("POSTGRES_LOCK_TIMEOUT_MS")
    return {
        "host": valores["POSTGRES_HOST"].strip(), "port": puerto,
        "dbname": valores["POSTGRES_DB"].strip(), "user": valores["POSTGRES_USER"].strip(),
        "password": valores["POSTGRES_PASSWORD"], "connect_timeout": entero("POSTGRES_CONNECT_TIMEOUT_S"),
        "options": f"-c statement_timeout={sentencia_ms} -c lock_timeout={bloqueo_ms}",
    }


def conectar(configuracion):
    # Cada llamada entrega una conexion propia; el llamador la cierra con 'with'.
    return psycopg.connect(**configuracion)


def inicializar(conexion):
    esquema = (CARPETA_SERVIDOR / "schema.sql").read_text(encoding="utf-8-sig")
    with conexion.transaction():
        conexion.execute(esquema, prepare=False)


def registrar_usuario(configuracion, nombre, apellido, email, password_hash, telegram_username=None):
    with conectar(configuracion) as conexion:
        with conexion.cursor(row_factory=dict_row) as cursor:
            return cursor.execute("""
                INSERT INTO public.users (first_name, last_name, email, password_hash, telegram_username)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, first_name, last_name, email, active, created_at, telegram_username
            """, (nombre, apellido, email, password_hash, telegram_username)).fetchone()


def buscar_usuario_por_email(configuracion, email):
    with conectar(configuracion) as conexion:
        with conexion.cursor(row_factory=dict_row) as cursor:
            return cursor.execute("""
                SELECT id, password_hash, active FROM public.users WHERE email = %s
            """, (email,)).fetchone()


def buscar_usuario_por_id(configuracion, usuario_id):
    with conectar(configuracion) as conexion:
        with conexion.cursor(row_factory=dict_row) as cursor:
            return cursor.execute("""
                SELECT id, first_name, last_name, email, active, created_at, telegram_username
                FROM public.users WHERE id = %s
            """, (usuario_id,)).fetchone()


def comprobar_disponibilidad(configuracion):
    with conectar(configuracion) as conexion:
        conexion.execute("SELECT 1").fetchone()


def actualizar_usuario(configuracion, usuario_id, cambios):
    campos = [nombre for nombre in ("first_name", "last_name", "email", "telegram_username") if nombre in cambios]
    asignaciones = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(nombre)) for nombre in campos)
    consulta = sql.SQL("""
        UPDATE public.users SET {}, updated_at = CURRENT_TIMESTAMP WHERE id = %s AND active
        RETURNING id, first_name, last_name, email, active, created_at, telegram_username
    """).format(asignaciones)
    with conectar(configuracion) as conexion:
        with conexion.cursor(row_factory=dict_row) as cursor:
            return cursor.execute(consulta, [cambios[nombre] for nombre in campos] + [usuario_id]).fetchone()


def buscar_hash_usuario(configuracion, usuario_id):
    with conectar(configuracion) as conexion:
        fila = conexion.execute("SELECT password_hash FROM public.users WHERE id = %s AND active",
                                (usuario_id,)).fetchone()
        return fila[0] if fila else None


def actualizar_contrasena(configuracion, usuario_id, hash_actual, hash_nuevo):
    with conectar(configuracion) as conexion:
        # Evitar sobrescribir un cambio de clave simultaneo ya confirmado.
        return conexion.execute("""
            UPDATE public.users SET password_hash = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = %s AND active AND password_hash = %s RETURNING id
        """, (hash_nuevo, usuario_id, hash_actual)).fetchone() is not None


def listar_contactos(configuracion, usuario_id):
    with conectar(configuracion) as conexion:
        with conexion.cursor(row_factory=dict_row) as cursor:
            return cursor.execute("""
                SELECT id, name, telegram_chat_id FROM public.trusted_contacts
                WHERE user_id = %s AND active ORDER BY name, id
            """, (usuario_id,)).fetchall()


def agregar_contacto(configuracion, usuario_id, nombre, chat_id):
    with conectar(configuracion) as conexion:
        with conexion.cursor(row_factory=dict_row) as cursor:
            # UNIQUE serializa altas y recuperaciones del mismo chat, sin duplicar filas.
            return cursor.execute("""
                INSERT INTO public.trusted_contacts AS contacto (user_id, name, telegram_chat_id)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id, telegram_chat_id) DO UPDATE
                SET name = EXCLUDED.name, active = TRUE
                WHERE NOT contacto.active
                RETURNING id, name, telegram_chat_id
            """, (usuario_id, nombre, chat_id)).fetchone()


def actualizar_contacto(configuracion, usuario_id, contacto_id, cambios):
    campos = [nombre for nombre in ("name", "telegram_chat_id") if nombre in cambios]
    asignaciones = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(nombre)) for nombre in campos)
    consulta = sql.SQL("""
        UPDATE public.trusted_contacts SET {}
        WHERE user_id = %s AND id = %s AND active
        RETURNING id, name, telegram_chat_id
    """).format(asignaciones)
    with conectar(configuracion) as conexion:
        with conexion.cursor(row_factory=dict_row) as cursor:
            return cursor.execute(consulta, [cambios[nombre] for nombre in campos]
                                  + [usuario_id, contacto_id]).fetchone()


def eliminar_contacto(configuracion, usuario_id, contacto_id):
    with conectar(configuracion) as conexion:
        return conexion.execute("""
            UPDATE public.trusted_contacts SET active = FALSE
            WHERE user_id = %s AND id = %s AND active RETURNING id
        """, (usuario_id, contacto_id)).fetchone() is not None


def insertar_episodio(conexion, usuario_id, datos):
    with conexion.cursor(row_factory=dict_row) as cursor:
        return cursor.execute("""
            INSERT INTO public.fall_episodes
                (id, user_id, criterion, status, started_at, confirmed_at, recovered_at, ended_at, floor_seconds)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO NOTHING
            RETURNING id, criterion, status, started_at, confirmed_at, recovered_at, ended_at, floor_seconds
        """, (datos["id"], usuario_id, datos["criterion"], datos["status"], datos["started_at"],
              datos["confirmed_at"], datos["recovered_at"], datos["ended_at"], datos["floor_seconds"])).fetchone()


def buscar_episodio(conexion, usuario_id, episodio_id, bloquear=False):
    consulta = """
        SELECT id, criterion, status, started_at, confirmed_at, recovered_at, ended_at, floor_seconds
        FROM public.fall_episodes WHERE user_id = %s AND id = %s
    """
    if bloquear:
        consulta += " FOR UPDATE"
    with conexion.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(consulta, (usuario_id, episodio_id)).fetchone()


def actualizar_episodio(conexion, usuario_id, episodio_id, datos):
    with conexion.cursor(row_factory=dict_row) as cursor:
        return cursor.execute("""
            UPDATE public.fall_episodes SET status = %s, recovered_at = %s, ended_at = %s, floor_seconds = %s
            WHERE user_id = %s AND id = %s AND status = 'CONFIRMADO'
            RETURNING id, criterion, status, started_at, confirmed_at, recovered_at, ended_at, floor_seconds
        """, (datos["status"], datos["recovered_at"], datos["ended_at"], datos["floor_seconds"],
              usuario_id, episodio_id)).fetchone()


def listar_episodios(conexion, usuario_id):
    with conexion.cursor(row_factory=dict_row) as cursor:
        return cursor.execute("""
            SELECT id, criterion, status, started_at, confirmed_at, recovered_at, ended_at, floor_seconds
            FROM public.fall_episodes WHERE user_id = %s ORDER BY started_at DESC, id DESC
        """, (usuario_id,)).fetchall()


def reservar_instancia(configuracion):
    conexion = conectar(configuracion)
    conexion.autocommit = True
    try:
        if not conexion.execute("SELECT pg_try_advisory_lock(%s)", (BLOQUEO_INSTANCIA,)).fetchone()[0]:
            raise RuntimeError("Ya existe otra instancia de CareWatch; no se recuperaron notificaciones")
    except (psycopg.Error, RuntimeError):
        conexion.close()
        raise
    return conexion


def recuperar_interrumpidas(conexion):
    conexion.execute("""
        UPDATE public.notifications SET state = 'UNKNOWN',
            last_error = 'Interrupcion del servidor: resultado incierto, sin reenvio automatico'
        WHERE state IN ('SENDING', 'RETRY')
    """)
    conexion.execute("""
        UPDATE public.notifications SET state = 'CANCELLED',
            last_error = 'Interrupcion del servidor: pendiente cancelada para evitar envio tardio'
        WHERE state = 'PENDING'
    """)


def preparar_alertas(conexion, usuario_id, episodio_id):
    return conexion.execute("""
        INSERT INTO public.notifications (episode_id, contact_id, telegram_chat_id, kind)
        SELECT e.id, c.id, c.telegram_chat_id, 'ALERTA'
        FROM public.fall_episodes e JOIN public.trusted_contacts c ON c.user_id = e.user_id
        WHERE e.id = %s AND e.user_id = %s AND e.status = 'CONFIRMADO' AND c.active
        ON CONFLICT (episode_id, telegram_chat_id, kind) DO NOTHING
    """, (episodio_id, usuario_id)).rowcount


def preparar_recuperaciones(conexion, usuario_id, episodio_id):
    conexion.execute("""
        UPDATE public.notifications n SET state = 'CANCELLED', last_error = 'Recuperacion antes del envio'
        FROM public.fall_episodes e WHERE n.episode_id = e.id AND e.id = %s AND e.user_id = %s
          AND e.status = 'RECUPERADO' AND n.kind = 'ALERTA' AND n.state = 'PENDING'
    """, (episodio_id, usuario_id))
    return conexion.execute("""
        INSERT INTO public.notifications (episode_id, contact_id, telegram_chat_id, kind)
        SELECT e.id, n.contact_id, n.telegram_chat_id, 'RECUPERACION'
        FROM public.fall_episodes e JOIN public.notifications n ON n.episode_id = e.id
        JOIN public.trusted_contacts c ON c.id = n.contact_id AND c.user_id = e.user_id
        WHERE e.id = %s AND e.user_id = %s AND e.status = 'RECUPERADO'
          AND n.kind = 'ALERTA' AND n.state = 'SENT'
        ON CONFLICT (episode_id, telegram_chat_id, kind) DO NOTHING
    """, (episodio_id, usuario_id)).rowcount


def reclamar_notificacion(configuracion, usuario_id, episodio_id):
    with conectar(configuracion) as conexion:
        # Todos los caminos bloquean primero el episodio y despues las notificaciones.
        if buscar_episodio(conexion, usuario_id, episodio_id, bloquear=True) is None:
            return None
        with conexion.cursor(row_factory=dict_row) as cursor:
            return cursor.execute("""
                UPDATE public.notifications n SET state = 'SENDING'
                FROM public.fall_episodes e, public.users u, public.trusted_contacts c
                WHERE n.id = (
                    SELECT id FROM public.notifications WHERE episode_id = %s AND state = 'PENDING'
                    ORDER BY created_at, id LIMIT 1
                ) AND n.state = 'PENDING' AND n.episode_id = e.id AND e.user_id = %s
                  AND u.id = e.user_id AND c.id = n.contact_id AND c.user_id = e.user_id
                  AND (n.kind = 'RECUPERACION' OR (n.kind = 'ALERTA' AND e.status <> 'RECUPERADO'))
                RETURNING n.id, n.episode_id, n.telegram_chat_id, n.kind,
                          u.first_name, u.last_name, u.telegram_username
            """, (episodio_id, usuario_id)).fetchone()


def finalizar_notificacion(configuracion, usuario_id, episodio_id, notificacion_id, resultado):
    with conectar(configuracion) as conexion:
        episodio = buscar_episodio(conexion, usuario_id, episodio_id, bloquear=True)
        if episodio is None:
            return
        fila = conexion.execute("""
            UPDATE public.notifications SET state = %s, attempts = %s, last_error = %s
            WHERE id = %s AND episode_id = %s AND state = 'SENDING' RETURNING kind
        """, (resultado["state"], resultado["attempts"], resultado["last_error"],
              notificacion_id, episodio_id)).fetchone()
        if (fila and fila[0] == 'ALERTA' and resultado["state"] == 'SENT'
                and episodio["status"] == 'RECUPERADO'):
            preparar_recuperaciones(conexion, usuario_id, episodio_id)


def listar_notificaciones(conexion, usuario_id, episodio_id):
    with conexion.cursor(row_factory=dict_row) as cursor:
        return cursor.execute("""
            SELECT n.id, n.episode_id, n.contact_id, n.telegram_chat_id, n.kind,
                   n.state, n.attempts, n.created_at, n.last_error
            FROM public.notifications n JOIN public.fall_episodes e ON e.id = n.episode_id
            WHERE e.user_id = %s AND e.id = %s ORDER BY n.created_at, n.id
        """, (usuario_id, episodio_id)).fetchall()


def main():
    try:
        configuracion = leer_configuracion()
        with conectar(configuracion) as conexion:
            inicializar(conexion)
        print("Conexion correcta. Esquema inicializado; datos conservados.")
        return 0
    except psycopg.OperationalError:
        print("No se pudo conectar a PostgreSQL. Revisar Docker, host, puerto, base y credenciales de servidor/.env.")
    except psycopg.Error as error:
        print(f"PostgreSQL rechazo la inicializacion (SQLSTATE {error.sqlstate or 'no disponible'}). Transaccion revertida.")
    except (ValueError, OSError) as error:
        print(f"Inicializacion cancelada: {error}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
