"""Interacción de consola; la comunicación con el servidor pertenece a ClienteAPI."""

from datetime import datetime
from getpass import getpass

from api_client import ClienteAPI, ErrorAPI
from camera import buscar_camaras
from config import cargar_configuracion


ESTADOS_CAIDA = {"CONFIRMADO": "Caída confirmada", "RECUPERADO": "Recuperación detectada",
                 "FINALIZADO": "Finalizado sin recuperación confirmada"}
ESTADOS_ENVIO = {"PENDING": "Pendiente", "SENDING": "Enviando", "RETRY": "Reintentando",
                "SENT": "Enviada", "FAILED": "No enviada", "UNKNOWN": "Envío no confirmado",
                "CANCELLED": "Cancelada"}


def leer_campo(pregunta, *, obligatorio=False, secreto=False):
    while True:
        valor = getpass(pregunta) if secreto else input(pregunta).strip()
        if valor.casefold() == "/cancelar":
            raise InterruptedError
        if obligatorio and not valor:
            print("Este campo es obligatorio.")
            continue
        return valor


def leer_chat_id(*, opcional=False):
    while True:
        valor = leer_campo("Chat ID de Telegram: ", obligatorio=not opcional)
        if opcional and not valor:
            return None
        try:
            return int(valor)
        except ValueError:
            print("Ingresá un Chat ID entero, positivo o negativo.")


def seleccionar_elemento(elementos, pregunta):
    while True:
        valor = input(pregunta).strip()
        if valor == "0":
            return None
        try:
            numero = int(valor)
        except ValueError:
            numero = -1
        if 1 <= numero <= len(elementos):
            return elementos[numero - 1]
        print("Seleccioná una opción válida.")


def mostrar_error(error, contexto):
    if error.codigo_http == 401:
        raise error  # Volver al menú inicial desde cualquier pantalla protegida.
    if error.resultado_incierto:
        print("No se pudo confirmar el resultado de la operación. Consultá los datos antes de volver a intentarlo.")
    elif error.codigo_http is None:
        print("No se pudo conectar con el servidor. Intentá nuevamente.")
    elif error.codigo_http == 409:
        if contexto in ("registro", "perfil"):
            print("El correo electrónico ya está registrado.")
        elif contexto == "contacto":
            print("El contacto ya está registrado con ese Chat ID.")
        else:
            print("La cuenta cambió. Revisá tus datos antes de volver a intentarlo.")
    elif error.codigo_http == 404:
        print("No se encontró el contacto seleccionado." if contexto == "contacto"
              else "No se encontró la caída seleccionada.")
    elif error.codigo_http == 400 and contexto == "contraseña":
        print("La contraseña actual es incorrecta.")
    elif error.codigo_http == 422:
        detalles = error.detalle if isinstance(error.detalle, list) else []
        campos = [campo for detalle in detalles if isinstance(detalle, dict) for campo in detalle.get("loc", [])]
        if "telegram_username" in campos:
            print("El usuario de Telegram ingresado no es válido.")
        elif "telegram_chat_id" in campos:
            print("El Chat ID ingresado no es válido.")
        else:
            print("Los datos ingresados no son válidos.")
    else:
        print("No se pudo completar la operación. Intentá nuevamente.")


def registrarse(api):
    print("\n========== REGISTRO ==========\nEscribí /cancelar para volver.")
    nombre = leer_campo("Nombre: ", obligatorio=True)
    apellido = leer_campo("Apellido: ", obligatorio=True)
    correo = leer_campo("Correo electrónico: ", obligatorio=True)
    clave = leer_campo("Contraseña: ", obligatorio=True, secreto=True)
    repetida = leer_campo("Repetir contraseña: ", obligatorio=True, secreto=True)
    if clave != repetida:
        print("Las contraseñas no coinciden.")
        return
    print("Si configurás tu usuario de Telegram, tus contactos de emergencia podrán comunicarse con vos "
          "directamente desde las alertas de caída.")
    usuario_telegram = leer_campo("Usuario de Telegram (opcional, ejemplo: @juanperez): ")
    api.registrarse(nombre, apellido, correo, clave, telegram_username=usuario_telegram or None)
    print("Cuenta creada correctamente. Ya podés iniciar sesión.")


def iniciar_sesion(api):
    print("\n========== INICIAR SESIÓN ==========\nEscribí /cancelar para volver.")
    correo = leer_campo("Correo electrónico: ", obligatorio=True)
    clave = leer_campo("Contraseña: ", obligatorio=True, secreto=True)
    try:
        api.iniciar_sesion(correo, clave)
    except ErrorAPI as error:
        if error.codigo_http != 401:
            raise
        print("Correo electrónico o contraseña incorrectos.")
        return None
    return api.obtener_perfil()


def listar_contactos(api):
    contactos = api.listar_contactos()
    if not contactos:
        print("No tenés contactos de emergencia registrados.")
    for numero, contacto in enumerate(contactos, start=1):
        print(f"\n{numero}. {contacto['name']}\n   Chat ID: {contacto['telegram_chat_id']}")
    return contactos


def agregar_contacto(api):
    print("\nEscribí /cancelar para volver.")
    print("El destinatario debe haber iniciado una conversación con el bot de CareWatch. "
          "Para grupos, el bot debe tener acceso y permisos para enviar mensajes.")
    print("El Chat ID del destinatario es distinto de tu usuario de Telegram del perfil.")
    nombre = leer_campo("Nombre del contacto: ", obligatorio=True)
    chat_id = leer_chat_id()
    api.agregar_contacto(nombre, chat_id)
    print("Contacto registrado. Esto no verifica su cuenta ni envía mensajes de prueba.")


def editar_contacto(api):
    contactos = listar_contactos(api)
    if not contactos:
        return
    contacto = seleccionar_elemento(contactos, "Contacto a editar (0 para volver): ")
    if contacto is None:
        return
    print(f"\nNombre actual: {contacto['name']}\nChat ID actual: {contacto['telegram_chat_id']}")
    print("Dejá vacío para conservar; /cancelar para volver.")
    nombre = leer_campo("Nuevo nombre: ")
    chat_id = leer_chat_id(opcional=True)
    cambios = {}
    if nombre and nombre != contacto["name"]:
        cambios["name"] = nombre
    if chat_id is not None and chat_id != contacto["telegram_chat_id"]:
        cambios["telegram_chat_id"] = chat_id
    if not cambios:
        print("No se realizaron cambios.")
        return
    api.actualizar_contacto(contacto["id"], **cambios)
    print("Contacto actualizado correctamente.")


def eliminar_contacto(api):
    contactos = listar_contactos(api)
    if not contactos:
        return
    contacto = seleccionar_elemento(contactos, "Contacto a eliminar (0 para volver): ")
    if contacto is None:
        return
    while True:
        respuesta = leer_campo(f"¿Seguro que querés eliminar a {contacto['name']}? (s/n, /cancelar): ").casefold()
        if respuesta == "n":
            print("Eliminación cancelada.")
            return
        if respuesta == "s":
            api.eliminar_contacto(contacto["id"])
            print("Contacto eliminado correctamente.")
            return
        print("Respondé s o n.")


def menu_contactos(api):
    while True:
        print("\n========== CONTACTOS DE EMERGENCIA ==========\n\n1. Listar contactos\n2. Agregar contacto"
              "\n3. Editar contacto\n4. Eliminar contacto\n0. Volver")
        opcion = input("Seleccioná una opción: ").strip()
        try:
            if opcion == "0":
                return
            if opcion == "1":
                listar_contactos(api)
            elif opcion == "2":
                agregar_contacto(api)
            elif opcion == "3":
                editar_contacto(api)
            elif opcion == "4":
                eliminar_contacto(api)
            else:
                print("Seleccioná una opción válida.")
        except InterruptedError:
            print("Operación cancelada.")
        except ErrorAPI as error:
            mostrar_error(error, "contacto")


def fecha_local(valor):
    return datetime.fromisoformat(valor.replace("Z", "+00:00")).astimezone()


def mostrar_episodio(api, episodio_id):
    episodio = api.obtener_episodio(episodio_id)
    notificaciones = api.listar_notificaciones(episodio_id)
    print("\n========== DETALLE DE LA CAÍDA ==========\n")
    for campo, titulo in (("started_at", "Inicio"), ("confirmed_at", "Confirmación"),
                          ("recovered_at", "Recuperación"), ("ended_at", "Finalización")):
        if episodio[campo] is not None:
            print(f"{titulo}: {fecha_local(episodio[campo]):%d/%m/%Y - %H:%M:%S}")
    print(f"\nEstado: {ESTADOS_CAIDA[episodio['status']]}")
    print(f"Tiempo acumulado en el suelo registrado: {episodio['floor_seconds']:g} segundos")
    if episodio["status"] == "CONFIRMADO":
        print("Este tiempo corresponde al registro; no se actualiza en tiempo real.")
    print("\n---------- NOTIFICACIONES ----------")
    if not notificaciones:
        print("No se registraron notificaciones para esta caída.")
    por_chat = {}
    for notificacion in notificaciones:
        por_chat.setdefault(notificacion["telegram_chat_id"], []).append(notificacion)
    for chat_id, envios in por_chat.items():
        # La API no conserva nombres históricos; no atribuirles un nombre actual.
        print(f"\nChat ID: {chat_id}")
        for envio in envios:
            tipo = "Alerta" if envio["kind"] == "ALERTA" else "Recuperación"
            print(f"{tipo}: {ESTADOS_ENVIO[envio['state']]}")
    if any(n["state"] == "SENT" for n in notificaciones):
        print("\nEnviada significa aceptada por Telegram; no confirma recepción ni lectura.")
    while input("\n0. Volver\nSeleccioná una opción: ").strip() != "0":
        print("Seleccioná una opción válida.")


def consultar_historial(api):
    episodios = api.listar_episodios()
    if not episodios:
        print("No hay caídas registradas.")
        return
    while True:
        print("\n========== HISTORIAL DE CAÍDAS ==========\n")
        for numero, episodio in enumerate(episodios, start=1):
            print(f"{numero}. {fecha_local(episodio['started_at']):%d/%m/%Y - %H:%M}")
            print(f"   Estado: {ESTADOS_CAIDA[episodio['status']]}")
            print(f"   Tiempo en el suelo registrado: {episodio['floor_seconds']:g} segundos\n")
        print("0. Volver")
        seleccionado = seleccionar_elemento(episodios, "Seleccioná un episodio para ver sus detalles: ")
        if seleccionado is None:
            return
        mostrar_episodio(api, seleccionado["id"])


def editar_perfil(api, perfil):
    print("\nDejá vacío para conservar; /cancelar para volver.")
    cambios = {}
    for campo, titulo in (("first_name", "Nombre"), ("last_name", "Apellido"), ("email", "Correo electrónico")):
        valor = leer_campo(f"{titulo} actual: {perfil[campo]}\nNuevo valor: ")
        if valor and valor != perfil[campo]:
            cambios[campo] = valor
    print("Tu usuario de Telegram permite que tus contactos de emergencia puedan comunicarse con vos "
          "desde las alertas de caída.")
    print("Si eliminás este dato, las alertas seguirán enviándose normalmente, pero sin el botón de contacto.")
    print("Escribí ELIMINAR para quitarlo, vacío para conservar; /cancelar para volver.")
    valor = leer_campo("Usuario de Telegram (ejemplo: @juanperez): ")
    if valor.upper() == "ELIMINAR":
        if perfil["telegram_username"] is not None:
            cambios["telegram_username"] = None
    elif valor and valor.removeprefix("@") != perfil["telegram_username"]:
        cambios["telegram_username"] = valor
    if not cambios:
        print("No se realizaron cambios.")
        return perfil
    actualizado = api.actualizar_perfil(**cambios)
    print("Perfil actualizado correctamente.")
    return actualizado


def menu_perfil(api):
    perfil = api.obtener_perfil()
    while True:
        usuario_telegram = "@" + perfil["telegram_username"] if perfil["telegram_username"] else "No configurado"
        print(f"\n========== MI PERFIL ==========\n\nNombre: {perfil['first_name']}\nApellido: {perfil['last_name']}"
              f"\nCorreo electrónico: {perfil['email']}\nUsuario de Telegram: {usuario_telegram}\n\n1. Editar perfil\n0. Volver")
        opcion = input("Seleccioná una opción: ").strip()
        try:
            if opcion == "0":
                return perfil
            if opcion == "1":
                perfil = editar_perfil(api, perfil)
            else:
                print("Seleccioná una opción válida.")
        except InterruptedError:
            print("Operación cancelada.")
        except ErrorAPI as error:
            mostrar_error(error, "perfil")


def cambiar_contrasena(api):
    print("\n========== CAMBIAR CONTRASEÑA ==========\nEscribí /cancelar para volver.")
    actual = leer_campo("Contraseña actual: ", obligatorio=True, secreto=True)
    nueva = leer_campo("Nueva contraseña: ", obligatorio=True, secreto=True)
    repetida = leer_campo("Repetir nueva contraseña: ", obligatorio=True, secreto=True)
    if nueva != repetida:
        print("Las contraseñas nuevas no coinciden.")
        return
    api.cambiar_contrasena(actual, nueva)
    print("Contraseña actualizada correctamente.")


def seleccionar_camara(api, monitorear):
    print("\nBuscando camaras disponibles...")
    try:
        limite = cargar_configuracion(camara=0)["camara"]["indice_maximo_busqueda"]
    except ValueError:
        print("No se pudo leer la configuración de cámaras. Revisá config.properties.")
        return
    camaras = buscar_camaras(limite)
    while True:
        print("\n========== SELECCIONAR CÁMARA ==========\n")
        if not camaras:
            print("No se encontraron cámaras disponibles.")
        else:
            print("Cámaras disponibles:\n")
            for numero, _ in enumerate(camaras, start=1):
                print(f"{numero}. Cámara {numero}")
        print("\nA. Actualizar lista\n0. Volver")
        opcion = input("Seleccioná una opción: ").strip()
        if opcion == "0":
            return
        if opcion.casefold() == "a":
            print("Buscando camaras disponibles...")
            camaras = buscar_camaras(limite)
            continue
        try:
            numero = int(opcion)
        except ValueError:
            numero = -1
        if not 1 <= numero <= len(camaras):
            print("Seleccioná una opción válida.")
            continue
        try:
            api.obtener_perfil()  # Validar sesión y servidor una vez, antes de abrir la cámara.
            if not api.listar_contactos():
                print("No tenés contactos de emergencia registrados. Las caídas podrán registrarse, "
                      "pero no se enviarán alertas a contactos.")
            if not monitorear(api, camaras[numero - 1]):
                raise ErrorAPI("Sesion rechazada durante el monitoreo", codigo_http=401)
            return
        except ErrorAPI as error:
            mostrar_error(error, "monitoreo")
        except (ValueError, RuntimeError, OSError):
            print("No se pudo abrir o mantener la cámara. Actualizá la lista o seleccioná otra.")


def menu_principal(api, perfil, monitorear):
    while True:
        print(f"\n========== CAREWATCH ==========\n\nBienvenido/a, {perfil['first_name']}.\n\n1. Iniciar monitoreo"
              "\n2. Gestionar contactos de emergencia\n3. Consultar historial de caídas\n4. Mi perfil"
              "\n5. Cambiar contraseña\n6. Cerrar sesión\n0. Salir")
        opcion = input("Seleccioná una opción: ").strip()
        try:
            if opcion == "0":
                return True
            if opcion == "6":
                return False
            if opcion == "1":
                seleccionar_camara(api, monitorear)
            elif opcion == "2":
                menu_contactos(api)
            elif opcion == "3":
                consultar_historial(api)
            elif opcion == "4":
                perfil = menu_perfil(api)
            elif opcion == "5":
                cambiar_contrasena(api)
            else:
                print("Seleccioná una opción válida.")
        except InterruptedError:
            print("Operación cancelada.")
        except ErrorAPI as error:
            mostrar_error(error, "contraseña" if opcion == "5" else "historial")


def menu_inicial(monitorear):
    try:
        api = ClienteAPI()
    except ValueError:
        print("No se pudo leer la configuración de conexión. Revisá API_URL y el timeout del cliente.")
        return 1
    perfil = None
    try:
        while True:
            print("\n========== CAREWATCH ==========\n\n1. Iniciar sesión\n2. Registrarse\n0. Salir")
            opcion = input("Seleccioná una opción: ").strip()
            try:
                if opcion == "0":
                    return 0
                if opcion == "1":
                    perfil = iniciar_sesion(api)
                    if perfil is not None:
                        salir = menu_principal(api, perfil, monitorear)
                        api.cerrar_sesion()
                        perfil = None
                        if salir:
                            return 0
                elif opcion == "2":
                    registrarse(api)
                else:
                    print("Seleccioná una opción válida.")
            except InterruptedError:
                print("Operación cancelada.")
            except ErrorAPI as error:
                api.cerrar_sesion()
                perfil = None
                if error.codigo_http == 401:
                    print("Tu sesión expiró o fue rechazada. Volvé a iniciar sesión.")
                else:
                    mostrar_error(error, "registro" if opcion == "2" else "sesión")
    except (KeyboardInterrupt, EOFError):
        print()
        return 0
    finally:
        api.cerrar_sesion()
        perfil = None
        print("Gracias por utilizar CareWatch.")
