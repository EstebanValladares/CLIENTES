"""
Flujo de Automatización de Usuarios en Aryve (Selenium WebDriver).
Coordina:
1. Alta completa de nuevo usuario (Datos generales, niveles, grupos, clasificadores, verificación QA y guardado).
2. Asignación directa de clasificadores para usuarios existentes por ID.
"""
import os
import re
import time
import traceback
from typing import Any, Dict, Optional, Tuple

from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from USUARIOS.automation.browser import cerrar_driver_activo, crear_driver_chrome
from USUARIOS.automation.ui_helpers import (
    abrir_panel,
    buscar_y_marcar_clasificador_hijo,
    cancelar_y_cerrar_panel,
    guardar_y_cerrar_panel,
    iniciar_sesion,
    leer_contador_panel,
    obtener_panel_seccion,
    seleccionar_opcion_menu,
)
from USUARIOS.logger.bitacora import (
    limpiar_fallos_resueltos,
    registrar_fallo_clasificador,
    registrar_log_usuario,
)
from USUARIOS.puestos_service import (
    es_clasificador_omitido,
    extraer_padres_e_hijos,
    obtener_campo,
    obtener_configuracion_puesto,
)
from USUARIOS.selectores import (
    ARYVE_BASE_URL,
    ARYVE_NUEVO_USUARIO_URL,
    ID_SIMULADO_PRUEBA,
    POLL_INTERVAL_RAPIDO,
    SELECTORES,
    TIMEOUT_CORTO,
    TIMEOUT_LARGO,
    TIMEOUT_MEDIO,
    obtener_url_perfil_usuario,
)


# ==============================================================================
# SUB-FLUJOS ESPECÍFICOS DE PANELES
# ==============================================================================

def asignar_niveles(driver: Any, compania_texto: str, nivel_texto: str) -> bool:
    """Abre panel NIVELES ASIGNADOS, selecciona compañía y nivel y guarda."""
    if not abrir_panel(driver, "NIVELES ASIGNADOS"):
        print("  [NIVELES] [ERROR]: No se pudo abrir el panel NIVELES ASIGNADOS en modo edición.")
        return False
    time.sleep(0.3)
    exito_comp = seleccionar_opcion_menu(driver, SELECTORES["caja_compania"], compania_texto, "NIVELES")
    exito_niv = seleccionar_opcion_menu(driver, SELECTORES["caja_nivel"], nivel_texto, "NIVELES")
    if exito_comp and exito_niv:
        ok_save = guardar_y_cerrar_panel(driver, "NIVELES ASIGNADOS", SELECTORES["btn_guardar_niveles"])
        if ok_save:
            print(f"  [NIVELES] Nivel '{compania_texto}' - '{nivel_texto}' asignado y guardado correctamente.")
            return True
        else:
            print(f"  [NIVELES] [AVISO]: No se pudo confirmar el guardado de '{compania_texto}' - '{nivel_texto}'.")
            return False
    print(f"  [NIVELES] [ERROR]: Falló selección de nivel ('{compania_texto}' / '{nivel_texto}'). Cancelando...")
    cancelar_y_cerrar_panel(driver, "NIVELES ASIGNADOS")
    return False


def asignar_grupos(driver: Any, nombre_grupo: str) -> bool:
    """Abre panel GRUPOS, selecciona el grupo y guarda."""
    if not abrir_panel(driver, "GRUPOS"):
        print("  [GRUPOS] [ERROR]: No se pudo abrir el panel GRUPOS en modo edición.")
        return False
    time.sleep(0.3)
    exito = seleccionar_opcion_menu(driver, SELECTORES["caja_grupo"], nombre_grupo, "GRUPOS")
    if exito:
        ok_save = guardar_y_cerrar_panel(driver, "GRUPOS", SELECTORES["btn_guardar_grupos"])
        if ok_save:
            print(f"  [GRUPOS] Grupo '{nombre_grupo}' asignado y guardado correctamente.")
            return True
        else:
            print(f"  [GRUPOS] [AVISO]: No se pudo confirmar el guardado del grupo '{nombre_grupo}'.")
            return False
    print(f"  [GRUPOS] [ERROR]: Falló la selección de '{nombre_grupo}'. Cancelando edición...")
    cancelar_y_cerrar_panel(driver, "GRUPOS")
    return False


def asignar_clasificadores(
    driver: Any,
    clasificadores_dict: dict[str, Any],
    puesto_nombre: str = "",
) -> None:
    """Asigna todos los bloques padre/hijos en el panel CLASIFICADORES."""
    if not clasificadores_dict:
        return

    pares = extraer_padres_e_hijos(clasificadores_dict)
    if not pares:
        return

    print(f"\n--- Asignando {len(pares)} bloque(s) de clasificadores ---")
    for idx, (nombre_padre, lista_hijos) in enumerate(pares, start=1):
        if es_clasificador_omitido(nombre_padre):
            print(f" -> Omitiendo clasificador protegido: '{nombre_padre}'")
            continue

        print(f"\n  -> Bloque [{idx}/{len(pares)}]: Padre='{nombre_padre}' ({len(lista_hijos)} hijo(s))")

        try:
            if not abrir_panel(driver, "CLASIFICADORES"):
                print("[ERROR]: No se pudo desplegar el panel CLASIFICADORES.")
                continue

            time.sleep(0.4)

            # Seleccionar tipo padre
            caja_tipo = SELECTORES.get("caja_tipo_clasificador", "select2-formControl_TipoClasificador-container")
            exito_tipo = seleccionar_opcion_menu(driver, caja_tipo, nombre_padre, "CLASIFICADORES")
            if not exito_tipo:
                p = obtener_panel_seccion(driver, "CLASIFICADORES")
                if p:
                    try:
                        caja_sp = p.find_element(By.XPATH, ".//span[contains(@class, 'select2-selection')]")
                        exito_tipo = seleccionar_opcion_menu(driver, caja_sp, nombre_padre, "CLASIFICADORES")
                    except Exception:
                        pass

            if not exito_tipo:
                print(f"[ALERTA]: No se pudo seleccionar '{nombre_padre}'. Cancelando panel...")
                registrar_fallo_clasificador(
                    puesto_nombre, nombre_padre, "TODOS", "No se pudo seleccionar en el desplegable"
                )
                cancelar_y_cerrar_panel(driver, "CLASIFICADORES")
                continue

            # Esperar tabla DevExtreme
            try:
                WebDriverWait(driver, 8).until(
                    EC.presence_of_element_located((By.XPATH, "//div[contains(@class, 'dx-datagrid')]"))
                )
                time.sleep(0.3)
            except Exception:
                time.sleep(0.8)

            # Marcar hijos
            for hijo in lista_hijos:
                hijo_limpio = str(hijo).strip()
                if not hijo_limpio:
                    continue
                ok_hijo = buscar_y_marcar_clasificador_hijo(driver, hijo_limpio)
                if not ok_hijo:
                    registrar_fallo_clasificador(
                        puesto_nombre, nombre_padre, hijo_limpio, "Hijo no encontrado en la tabla"
                    )

            # Guardar panel
            guardar_y_cerrar_panel(
                driver, "CLASIFICADORES", SELECTORES.get("btn_guardar_clasificadores", "Clasificadores_saveButtonKey")
            )
            time.sleep(0.3)
        except Exception as err:
            print(f"[ERROR CLASIFICADORES]: {err}")
            cancelar_y_cerrar_panel(driver, "CLASIFICADORES")


def guardar_usuario_general(driver: Any) -> tuple[bool, str, str]:
    """Presiona el botón global de guardar usuario y extrae el nuevo ID numérico generado."""
    print("Guardando usuario en producción...")
    try:
        xpath_principal = SELECTORES.get(
            "btn_guardar_usuario",
            "//button[contains(@title, 'Guardar') and .//i[contains(@class, 'icon-cloud-upload')]]",
        )
        xpath_fallback = "//button[contains(@title, 'Guardar') or contains(., 'Guardar') or @id='btnSubmit']"
        try:
            btn_guardar = WebDriverWait(driver, 10).until(
                EC.element_to_be_clickable((By.XPATH, xpath_principal))
            )
        except Exception:
            btn_guardar = WebDriverWait(driver, 6).until(
                EC.element_to_be_clickable((By.XPATH, xpath_fallback))
            )

        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn_guardar)
        time.sleep(0.25)
        try:
            btn_guardar.click()
        except Exception:
            driver.execute_script("arguments[0].click();", btn_guardar)

        url_final = driver.current_url
        for _ in range(30):
            time.sleep(0.5)
            url_actual = driver.current_url
            url_final = url_actual
            m = re.search(r"/usuarios/(\d+)", url_actual) or re.search(r"[?&]id=(\d+)", url_actual)
            if m:
                id_nuevo = m.group(1)
                print(f"¡Usuario guardado con ÉXITO en Aryve! ID: {id_nuevo}")
                return True, id_nuevo, ""

        try:
            from core.selenium_guard import capturar_error_selenium
            ruta_cap = capturar_error_selenium(driver, "alta_usuario_guardar")
        except Exception:
            ruta_cap = None
        detalle = f"Se presionó Guardar pero Aryve no generó ID en la URL (URL actual: {url_final})."
        if ruta_cap:
            detalle += f" Captura: {os.path.basename(ruta_cap)}"
        return False, "", detalle
    except Exception as e:
        print(f"[ERROR GUARDAR GLOBAL]: {e}")
        try:
            from core.selenium_guard import capturar_error_selenium
            capturar_error_selenium(driver, "alta_usuario_btn_guardar", e)
        except Exception:
            pass
        return False, "", f"No se pudo presionar el botón Guardar en Aryve: {e}"


# ==============================================================================
# FLUJO 1: ALTA COMPLETA DE NUEVO USUARIO
# ==============================================================================

def _es_puesto_comisionable_ventas(puesto_nombre: str) -> bool:
    p = (puesto_nombre or "").strip().upper()
    return any(clave in p for clave in ("ASESOR DE VENT", "LIDER DE VENT", "GERENTE DE VENT"))


def configurar_agente_comisionable(driver: Any) -> bool:
    """
    Para puestos de Ventas (Asesor, Líder, Gerente):
    1. Clic en 'Información de Agente' desde /usuarios/id?nuevo
    2. Clic en Editar
    3. Marcar checkbox COMISIONABLE
    4. Guardar y regresar al formulario de creación de usuario.
    """
    print("  [AGENTE] Configurando Información de Agente (COMISIONABLE)...")
    try:
        btn_agente = WebDriverWait(driver, TIMEOUT_CORTO).until(
            EC.element_to_be_clickable(
                (By.XPATH, "//button[@aria-label='Información de Agente' or contains(., 'Información de Agente')]")
            )
        )
        try:
            btn_agente.click()
        except Exception:
            driver.execute_script("arguments[0].click();", btn_agente)

        WebDriverWait(driver, TIMEOUT_MEDIO).until(lambda d: "/agentes" in d.current_url)
        time.sleep(0.5)

        btn_editar = WebDriverWait(driver, TIMEOUT_MEDIO).until(
            EC.element_to_be_clickable(
                (By.XPATH, "//button[contains(@class, 'btn-editar') or contains(@title, 'Editar')]")
            )
        )
        try:
            btn_editar.click()
        except Exception:
            driver.execute_script("arguments[0].click();", btn_editar)
        time.sleep(0.5)

        # Buscar checkbox COMISIONABLE en modo edición (texto 'Comisionable' está a la derecha del checkbox)
        chk_com = None
        for xp_chk in [
            "//input[@type='checkbox' and (contains(translate(@id, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'comisionable') or contains(translate(@name, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'comisionable'))]",
            "//label[contains(translate(normalize-space(), 'abcdefghijklmnopqrstuvwxyz', 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'), 'COMISIONABLE') and not(contains(translate(normalize-space(), 'abcdefghijklmnopqrstuvwxyz', 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'), 'CRÉDITO'))]//input[@type='checkbox']",
            "//*[normalize-space()='Comisionable' or normalize-space()='COMISIONABLE']/preceding::input[@type='checkbox'][1]",
        ]:
            try:
                elems = driver.find_elements(By.XPATH, xp_chk)
                for el in elems:
                    chk_com = el
                    break
                if chk_com:
                    break
            except Exception:
                continue

        if chk_com is None:
            try:
                chk_com = driver.execute_script("""
                    var spans = document.querySelectorAll('label, span, div, td');
                    for (var i = 0; i < spans.length; i++) {
                        var el = spans[i];
                        var txt = (el.innerText || '').trim().toUpperCase();
                        if (txt === 'COMISIONABLE') {
                            var p = el.parentElement;
                            for (var d = 0; d < 4 && p; d++) {
                                var chks = p.querySelectorAll('input[type="checkbox"]');
                                if (chks.length === 1) return chks[0];
                                p = p.parentElement;
                            }
                        }
                    }
                    return null;
                """)
            except Exception:
                chk_com = None

        if chk_com is not None:
            if not chk_com.is_selected():
                try:
                    chk_com.click()
                except Exception:
                    driver.execute_script("arguments[0].click();", chk_com)
                time.sleep(0.2)
            print("  [AGENTE] Check COMISIONABLE activado.")
        else:
            print("  [AGENTE] [AVISO]: No se encontró input checkbox COMISIONABLE tras Editar.")

        # Guardar configuración de agente
        try:
            btn_guardar = WebDriverWait(driver, TIMEOUT_CORTO).until(
                EC.element_to_be_clickable(
                    (
                        By.XPATH,
                        "//button[contains(@class, 'btn-guardar') or (contains(@title, 'Guardar') and .//i[contains(@class, 'icon-cloud-upload')]) or contains(@title, 'Guardar')]",
                    )
                )
            )
            try:
                btn_guardar.click()
            except Exception:
                driver.execute_script("arguments[0].click();", btn_guardar)

            # Esperar a que termine de guardar y vuelva a modo lectura (reaparece botón Editar)
            try:
                WebDriverWait(driver, TIMEOUT_MEDIO).until(
                    EC.presence_of_element_located(
                        (By.XPATH, "//button[contains(@class, 'btn-editar') or contains(@title, 'Editar')]")
                    )
                )
            except Exception:
                time.sleep(1.5)
            print("  [AGENTE] Información de Agente guardada.")
        except Exception as e_save:
            print(f"  [AGENTE] [AVISO]: No se pudo presionar Guardar en Agente: {e_save}")

        # Regresar usando el botón de flecha 'Regresar' de la SPA (conserva el estado de Comisionable)
        try:
            btn_regresar = WebDriverWait(driver, TIMEOUT_CORTO).until(
                EC.element_to_be_clickable(
                    (
                        By.XPATH,
                        "//button[contains(@class, 'btn-cancelar') and (@aria-label='Regresar' or @data-tip='Regresar' or @title='Regresar')] | //button[contains(@class, 'btn-cancelar')]",
                    )
                )
            )
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn_regresar)
            time.sleep(0.2)
            try:
                btn_regresar.click()
            except Exception:
                driver.execute_script("arguments[0].click();", btn_regresar)

            WebDriverWait(driver, TIMEOUT_MEDIO).until(lambda d: "/usuarios/id" in d.current_url)
            print("  [AGENTE] Regresó al formulario de usuario con el botón Regresar.")
        except Exception as e_reg:
            print(f"  [AGENTE] [AVISO]: Botón Regresar no redirigió a tiempo ({e_reg}).")

        if "/usuarios/id" not in driver.current_url:
            driver.get(ARYVE_NUEVO_USUARIO_URL)

        WebDriverWait(driver, TIMEOUT_MEDIO, poll_frequency=POLL_INTERVAL_RAPIDO).until(
            EC.element_to_be_clickable((By.ID, SELECTORES["nombre"]))
        )
        return True
    except Exception as e:
        print(f"  [AGENTE] [AVISO]: No se pudo completar flujo de Información de Agente: {e}")
        if "/usuarios/id" not in driver.current_url:
            try:
                driver.get(ARYVE_NUEVO_USUARIO_URL)
                WebDriverWait(driver, TIMEOUT_MEDIO, poll_frequency=POLL_INTERVAL_RAPIDO).until(
                    EC.element_to_be_clickable((By.ID, SELECTORES["nombre"]))
                )
            except Exception:
                pass
        return False


def seleccionar_posicion_disponible(driver: Any, selector_caja: str, nombre_puesto: str) -> bool:
    """
    Abre el desplegable de POSICIÓN en Aryve (después de llenar datos básicos y antes de Área)
    y selecciona la opción POS-XXXX disponible más reciente (priorizando coincidencia con el puesto).
    Si solo aparece 'Sin Posición', cierra rápido sin bloquear.
    """
    from selenium.webdriver.common.keys import Keys

    puesto_obj = (nombre_puesto or "").strip().upper()
    print(f"  [POSICIÓN] Buscando posición disponible (puesto objetivo: '{puesto_obj}')...")
    try:
        caja = WebDriverWait(driver, TIMEOUT_CORTO).until(
            EC.element_to_be_clickable((By.ID, selector_caja))
        )
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", caja)
        time.sleep(0.15)
        try:
            caja.click()
        except Exception:
            driver.execute_script("arguments[0].click();", caja)

        # Esperar brevemente a que Select2 muestre las opciones disponibles (sin escribir aún)
        opciones_validas = []
        for _ in range(8):
            time.sleep(0.2)
            lis = driver.find_elements(
                By.XPATH,
                "//ul[contains(@class, 'select2-results__options')]/li[contains(@class, 'select2-results__option') and not(contains(@class, 'loading')) and not(contains(@class, 'select2-results__message'))]",
            )
            candidatos = []
            for li in lis:
                txt = (li.text or "").strip()
                txt_up = txt.upper()
                if not txt or "SIN POSICI" in txt_up:
                    continue
                candidatos.append((li, txt_up))
            if candidatos:
                opciones_validas = candidatos
                break

        # Si no aparecieron opciones al abrir, intentar escribir el nombre del puesto en el buscador
        if not opciones_validas and puesto_obj:
            try:
                inp = driver.find_element(
                    By.XPATH,
                    "//span[contains(@class, 'select2-container--open')]//input[contains(@class, 'select2-search__field')]",
                )
                inp.clear()
                inp.send_keys(puesto_obj)
                for _ in range(8):
                    time.sleep(0.2)
                    if driver.find_elements(
                        By.XPATH,
                        "//li[contains(@class, 'select2-results__message') and (contains(., 'No se encontraron') or contains(., 'No results'))]",
                    ):
                        break
                    lis = driver.find_elements(
                        By.XPATH,
                        "//ul[contains(@class, 'select2-results__options')]/li[contains(@class, 'select2-results__option') and not(contains(@class, 'loading')) and not(contains(@class, 'select2-results__message'))]",
                    )
                    candidatos = [
                        (li, (li.text or "").strip().upper())
                        for li in lis
                        if (li.text or "").strip() and "SIN POSICI" not in (li.text or "").upper()
                    ]
                    if candidatos:
                        opciones_validas = candidatos
                        break
            except Exception:
                pass

        if not opciones_validas:
            print("  [POSICIÓN] Solo disponible 'Sin Posición'. Cerrando desplegable...")
            try:
                driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
            except Exception:
                pass
            return False

        # Elegir mejor opción: coincidencia con puesto_obj + mayor número POS-XXXX (más reciente)
        def _score_opcion(item):
            _, txt_up = item
            coincide = 1 if (puesto_obj and puesto_obj in txt_up) else 0
            m = re.search(r"POS-(\d+)", txt_up)
            num_pos = int(m.group(1)) if m else 0
            return (coincide, num_pos)

        elegida_el, elegida_txt = max(opciones_validas, key=_score_opcion)
        try:
            elegida_el.click()
        except Exception:
            driver.execute_script("arguments[0].click();", elegida_el)
        time.sleep(0.2)
        print(f"  [POSICIÓN] Seleccionada: '{elegida_txt}'")
        return True
    except Exception as e:
        print(f"  [POSICIÓN] [AVISO]: No se pudo seleccionar posición disponible: {e}")
        try:
            driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
        except Exception:
            pass
        return False


def llenar_formulario_usuario(
    driver: Any,
    datos: dict[str, Any],
    guardar_en_produccion: bool = False,
) -> tuple[bool, str]:
    """Llena todos los campos del formulario de usuario, niveles, grupos y clasificadores."""
    puesto_nom = obtener_campo(datos, "Posicion", "posicion", "puesto")
    if _es_puesto_comisionable_ventas(puesto_nom):
        configurar_agente_comisionable(driver)

    puesto_cfg = obtener_configuracion_puesto(puesto_nom)

    # 1. Campos de texto básicos
    campos = [
        (SELECTORES["nombre"], obtener_campo(datos, "Nombre", "nombre"), "Nombre"),
        (SELECTORES["apellidos"], obtener_campo(datos, "Apellidos", "apellidos"), "Apellidos"),
        (SELECTORES["clave"], obtener_campo(datos, "Clave", "clave"), "Clave"),
        (SELECTORES["correo"], obtener_campo(datos, "Correo", "correo", "Email", "email"), "Correo"),
        (SELECTORES["telefono"], obtener_campo(datos, "Telefono", "telefono"), "Teléfono"),
        (SELECTORES["inicio"], obtener_campo(datos, "Inicio", "inicio"), "Inicio"),
        (SELECTORES["fin"], obtener_campo(datos, "Fin", "fin"), "Fin"),
    ]

    for id_campo, val, etiqueta in campos:
        if val:
            try:
                el = WebDriverWait(driver, 6).until(EC.presence_of_element_located((By.ID, id_campo)))
                el.clear()
                el.send_keys(val)
            except Exception as e:
                print(f"Error escribiendo '{etiqueta}': {e}")

    # 2. Casilla Activo
    try:
        chk = driver.find_element(By.ID, SELECTORES["estatus_activo"])
        if not chk.is_selected():
            driver.execute_script("arguments[0].click();", chk)
    except Exception:
        pass

    # 3. Posición en la Organización (Posición y Área Organizacional)
    seleccionar_posicion_disponible(driver, SELECTORES["caja_posicion"], puesto_cfg.nombre_puesto)
    time.sleep(0.3)

    area_org = puesto_cfg.area_organizacional or obtener_campo(datos, "Area", "area", "area_organizacion", "area_organizacional")
    if area_org:
        seleccionar_opcion_menu(driver, SELECTORES["caja_area"], area_org, "ÁREA ORGANIZACIONAL")
        time.sleep(0.3)

    # 4. Configuración Regional (Zona Horaria e Idioma)
    tz = obtener_campo(datos, "ZonaHoraria", "zonahoraria", "time_zone") or puesto_cfg.time_zone or "(UTC-06:00) Guadalajara, Ciudad de México, Monterrey"
    if tz:
        seleccionar_opcion_menu(driver, SELECTORES["caja_timezone"], tz, "ZONA HORARIA")
        time.sleep(0.3)

    lang = obtener_campo(datos, "Idioma", "idioma")
    if lang:
        seleccionar_opcion_menu(driver, SELECTORES["caja_idioma"], lang, "IDIOMA")
        time.sleep(0.3)

    # 5. Niveles Asignados (Compañía / Nivel)
    for n in puesto_cfg.niveles_asignados:
        cia = n.get("compania", "")
        niv = n.get("nivel", "")
        if cia and niv:
            asignar_niveles(driver, cia, niv)

    # 6. Grupos
    grupos_a_asignar = puesto_cfg.grupos
    if not grupos_a_asignar:
        g_raw = datos.get("grupos") or datos.get("Grupos") or []
        if isinstance(g_raw, list):
            grupos_a_asignar = g_raw
        elif isinstance(g_raw, str) and g_raw.strip():
            grupos_a_asignar = [x.strip() for x in g_raw.split(",") if x.strip()]

    print(f"\n--- Procesando {len(grupos_a_asignar)} grupo(s) asignados ---")
    for g in grupos_a_asignar:
        if g:
            print(f" -> Asignando grupo: '{g}'")
            asignar_grupos(driver, str(g).strip())
            time.sleep(0.3)

    # 7. Clasificadores
    if puesto_cfg.clasificadores:
        asignar_clasificadores(driver, puesto_cfg.clasificadores, puesto_nombre=puesto_cfg.nombre_puesto)

    # 8. Sin guardado ni cierre automático: se queda estático en pantalla para revisión
    return True, ""


def ejecutar_alta_usuario(
    datos_empleado: dict[str, Any],
    guardar_en_produccion: bool = False,
    usuario: str | None = None,
    password: str | None = None,
    on_driver_created: Any = None,
    headless: bool | None = False,
) -> tuple[bool, str, str]:
    """Orquesta la apertura visible de Chrome, login y llenado completo sin guardar ni cerrar."""
    nom = f"{datos_empleado.get('Nombre', '')} {datos_empleado.get('Apellidos', '')}".strip()
    driver = None
    try:
        driver, _ = crear_driver_chrome(
            detach=True,
            maximizar=True,
            on_driver_created=on_driver_created,
            headless=False,
        )
        driver.get(ARYVE_BASE_URL)
        iniciar_sesion(driver, usuario, password)

        # Navegar al formulario de nuevo usuario
        driver.get(ARYVE_NUEVO_USUARIO_URL)
        try:
            WebDriverWait(driver, 10, poll_frequency=POLL_INTERVAL_RAPIDO).until(
                EC.element_to_be_clickable((By.ID, SELECTORES["nombre"]))
            )
        except Exception:
            time.sleep(2.0)

        ok, res_val = llenar_formulario_usuario(driver, datos_empleado, guardar_en_produccion=False)
        if ok:
            msg = f"Llenado de '{nom}' completado en Chrome (sin guardar, ventana abierta)."
            return True, msg, ""
        detalle = res_val or f"El proceso de alta de '{nom}' no pudo completarse."
        return False, detalle, ""
    except Exception as err:
        err_msg = f"Error durante el llenado de '{nom}': {err}"
        traceback.print_exc()
        return False, err_msg, ""


# ==============================================================================
# FLUJO 2: ASIGNACIÓN DE CLASIFICADORES A USUARIO EXISTENTE
# ==============================================================================

def ejecutar_asignacion_clasificadores(
    id_usuario: str,
    clasificadores_dict: Dict[str, Any],
    puesto: str = "",
    nombre_usuario: str = "",
    usuario: Optional[str] = None,
    password: Optional[str] = None,
    on_driver_created: Optional[Any] = None,
) -> Tuple[bool, str]:
    """Abre el perfil del usuario id_usuario, entra a modo edición y asigna clasificadores."""
    if not id_usuario or str(id_usuario).strip() in ["", "0", "None"]:
        return False, "ID de usuario inválido o no especificado."

    if not clasificadores_dict:
        return False, "No se recibieron clasificadores para asignar."

    print(f"\n=== Asignando clasificadores a Usuario #{id_usuario} ({puesto}) ===")
    driver = None
    try:
        driver, _ = crear_driver_chrome(detach=True, maximizar=True, on_driver_created=on_driver_created)
        driver.get(ARYVE_BASE_URL)
        iniciar_sesion(driver, usuario, password)

        # Navegar directo al perfil del usuario
        url_destino = obtener_url_perfil_usuario(id_usuario)
        driver.get(url_destino)
        time.sleep(2.5)

        # Clic en Editar
        btn_edit = WebDriverWait(driver, 12).until(
            EC.element_to_be_clickable((By.XPATH, SELECTORES["btn_editar_usuario"]))
        )
        btn_edit.click()
        time.sleep(1.5)

        # Asignar clasificadores
        asignar_clasificadores(driver, clasificadores_dict, puesto_nombre=f"ID #{id_usuario} {puesto}")

        # Guardar cambios
        guardar_usuario_general(driver)
        time.sleep(1.0)

        if nombre_usuario:
            limpiar_fallos_resueltos(nombre_usuario)

        return True, f"Clasificadores asignados exitosamente al usuario #{id_usuario}."
    except Exception as e:
        err_msg = f"Error en asignación de clasificadores para #{id_usuario}: {e}"
        print(f"[ERROR]: {err_msg}")
        traceback.print_exc()
        return False, err_msg

