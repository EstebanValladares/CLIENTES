"""
Bot de Automatización: Órdenes de Compra (EK10 / Aryve)
Archivo: ORDEN_COMPRA/oc_bot.py

Abre el navegador (acoplándose a Chrome CDP 9222 si está activo o iniciando Chrome
autónomo con login automático usando EK10_USER / EK10_PASS), navega a:
  https://suite.ekloud.net:1445/Aryve/#/soc/OrdenesDeCompra
y hace clic en el botón:
  "Agregar Orden de Compra a partir de Requisiciones" (fas fa-layer-plus).
"""

import datetime
import os
import sys
import threading
import time
import unicodedata
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CDP_URL = "http://127.0.0.1:9222"
URL_ARYVE_BASE = os.getenv("ARYVE_BASE_URL", "https://suite.ekloud.net:1445/Aryve/").rstrip("/")
URL_LOGIN = f"{URL_ARYVE_BASE}/#/login"
URL_ORDENES_COMPRA = f"{URL_ARYVE_BASE}/#/soc/OrdenesDeCompra"


class OrdenCompraBotService:
    _lock = threading.Lock()
    _estado: Dict[str, Any] = {
        "ejecutando": False,
        "estado": "LISTO",
        "modo": "",
        "mensaje": "Listo para abrir Órdenes de Compra en Aryve.",
        "logs": [],
        "url_destino": URL_ORDENES_COMPRA,
        "actualizado": "",
    }
    _driver_activo = None

    @classmethod
    def obtener_estado(cls) -> Dict[str, Any]:
        with cls._lock:
            return {
                **cls._estado,
                "logs": list(cls._estado["logs"]),
            }

    @classmethod
    def _registrar_log(cls, msg: str) -> None:
        linea = f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {msg}"
        print(f"[OrdenCompraBot] {linea}")
        with cls._lock:
            cls._estado["logs"].append(linea)
            if len(cls._estado["logs"]) > 80:
                cls._estado["logs"] = cls._estado["logs"][-80:]
            cls._estado["actualizado"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    @classmethod
    def _verificar_chrome_cdp(cls) -> bool:
        try:
            with urllib.request.urlopen(f"{CDP_URL}/json", timeout=2) as resp:
                return resp.status == 200
        except Exception:
            return False

    @classmethod
    def _resolver_credenciales(cls) -> Tuple[bool, Tuple[str, str] | str]:
        env_path = os.path.join(BASE_DIR, ".env")
        if os.path.exists(env_path):
            try:
                from dotenv import load_dotenv
                load_dotenv(env_path)
            except Exception:
                pass

        user = os.getenv("EK10_USER", "").strip()
        password = os.getenv("EK10_PASS", "").strip()
        if user and password:
            return True, (user, password)

        try:
            if BASE_DIR not in sys.path:
                sys.path.insert(0, BASE_DIR)
            from NUCLEO.config import obtener_credenciales_aryve
            u, p = obtener_credenciales_aryve()
            if u and p:
                return True, (u, p)
        except Exception:
            pass

        return False, "Credenciales EK10_USER / EK10_PASS no encontradas en .env ni en NUCLEO."

    @classmethod
    def _iniciar_driver(cls) -> Tuple[Any, str]:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        if cls._verificar_chrome_cdp():
            cls._registrar_log(f"Chrome CDP detectado en {CDP_URL}. Acoplándose a la sesión activa...")
            options = Options()
            options.add_experimental_option("debuggerAddress", "127.0.0.1:9222")
            driver = webdriver.Chrome(options=options)
            return driver, "CDP_9222"

        cls._registrar_log("Puerto 9222 no activo. Abriendo Chrome autónomo (permanecerá abierto)...")
        ok, creds = cls._resolver_credenciales()
        if not ok:
            raise RuntimeError(str(creds))

        usuario, password = creds
        options = Options()
        options.add_experimental_option("detach", True)
        options.add_argument("--start-maximized")
        options.add_argument("--ignore-certificate-errors")
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--disable-notifications")
        options.add_argument("--log-level=3")

        try:
            from selenium.webdriver.chrome.service import Service
            from webdriver_manager.chrome import ChromeDriverManager
            driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=options)
        except Exception as e_drv:
            cls._registrar_log(f"Usando ChromeDriver del sistema ({e_drv})...")
            driver = webdriver.Chrome(options=options)

        cls._driver_activo = driver
        cls._registrar_log("Iniciando sesión en Aryve / EK10...")
        driver.get(URL_LOGIN)
        wait = WebDriverWait(driver, 25)

        user_input = wait.until(EC.element_to_be_clickable((By.ID, "username")))
        user_input.clear()
        user_input.send_keys(usuario)

        pass_input = driver.find_element(By.ID, "password")
        pass_input.clear()
        pass_input.send_keys(password)

        driver.find_element(By.ID, "btnSubmit").click()
        wait.until(EC.presence_of_element_located((By.TAG_NAME, "body")))
        time.sleep(2.5)
        cls._registrar_log("Sesión iniciada correctamente en Aryve.")
        return driver, "AUTONOMO"

    @classmethod
    def abrir_agregar_oc_desde_requisicion(cls, datos: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Lanza en segundo plano la apertura del navegador y clic en Agregar OC a partir de Requisiciones."""
        with cls._lock:
            if cls._estado["ejecutando"]:
                return {"ok": False, "mensaje": "Ya hay una apertura de navegador en curso."}
            cls._estado["ejecutando"] = True
            cls._estado["estado"] = "EJECUTANDO"
            cls._estado["mensaje"] = "Abriendo navegador y navegando a Órdenes de Compra..."
            cls._estado["logs"] = []

        t = threading.Thread(target=cls._worker_abrir_oc, args=(datos or {},), daemon=True)
        t.start()
        return {"ok": True, "mensaje": "Navegador iniciándose en segundo plano..."}

    @classmethod
    def _worker_abrir_oc(cls, datos: Optional[Dict[str, Any]] = None) -> None:
        datos = datos or {}
        try:
            from selenium.webdriver.common.by import By
            from selenium.webdriver.support import expected_conditions as EC
            from selenium.webdriver.support.ui import WebDriverWait

            driver, modo = cls._iniciar_driver()
            with cls._lock:
                cls._estado["modo"] = modo

            cls._registrar_log(f"Navegando a {URL_ORDENES_COMPRA}...")
            driver.get(URL_ORDENES_COMPRA)

            wait = WebDriverWait(driver, 25)
            wait.until(EC.presence_of_element_located((By.TAG_NAME, "body")))
            time.sleep(2.0)

            cls._registrar_log("Buscando botón 'Agregar Orden de Compra a partir de Requisiciones'...")
            selectores = [
                (By.CSS_SELECTOR, "button[aria-label='Agregar Orden de Compra a partir de Requisiciones']"),
                (By.CSS_SELECTOR, "button[data-tip='Agregar Orden de Compra a partir de Requisiciones']"),
                (By.CSS_SELECTOR, "button[title='Agregar Orden de Compra a partir de Requisiciones']"),
                (By.XPATH, "//button[.//i[contains(@class, 'fa-layer-plus')]]"),
                (By.XPATH, "/html[1]/body[1]/div[1]/div[1]/div[4]/div[4]/div[2]/div[1]/div[1]/div[1]/div[2]/div[2]/button[5]"),
            ]

            boton = None
            for by, sel in selectores:
                try:
                    candidato = WebDriverWait(driver, 6).until(EC.element_to_be_clickable((by, sel)))
                    if candidato:
                        boton = candidato
                        cls._registrar_log(f"Botón localizado con selector: {sel}")
                        break
                except Exception:
                    continue

            if not boton:
                raise RuntimeError(
                    "No se encontró el botón 'Agregar Orden de Compra a partir de Requisiciones' en la pantalla."
                )

            try:
                driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", boton)
                time.sleep(0.3)
                boton.click()
            except Exception:
                driver.execute_script("arguments[0].click();", boton)

            cls._registrar_log("Clic ejecutado en 'Agregar Orden de Compra a partir de Requisiciones'.")

            # Esperar a que abra el modal y marcar el checkbox "Comercializadora" si aplica
            chk_id = "formControl_OrdenesDeCompra_Comercializadora"
            chk = WebDriverWait(driver, 15).until(
                EC.presence_of_element_located((By.ID, chk_id))
            )
            time.sleep(0.5)
            marcar_comercializadora = datos.get("comercializadora", True)
            if marcar_comercializadora and not chk.is_selected():
                cls._registrar_log("Marcando checkbox 'Comercializadora'...")
                try:
                    lbl = driver.find_element(By.CSS_SELECTOR, f"label[for='{chk_id}']")
                    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", lbl)
                    lbl.click()
                except Exception:
                    driver.execute_script("arguments[0].click();", chk)
                time.sleep(0.3)
            if chk.is_selected():
                cls._registrar_log("Checkbox 'Comercializadora' marcado correctamente.")

            # Llenar Centro de Costo (Select2) si viene en el formulario
            centro_costo = str(datos.get("centro_costo") or "").strip()
            if centro_costo:
                cls._seleccionar_select2(driver, "formControl_CentroCosto", centro_costo, "Centro de Costo")
                time.sleep(1.8)

            # Llenar Compañía (01 CONSTRUCCIONES ARYVE S.A. DE C.V. / 20 CONSOLIDADORA) si viene en el formulario
            compania = str(datos.get("compania") or "").strip()
            if compania:
                cls._seleccionar_select2_por_label_o_id(
                    driver,
                    ids_posibles=["formControl_IdCompania", "formControl_Compania", "formControl_OrdenesDeCompra_Compania"],
                    label_texto="COMPAÑÍA",
                    valor=compania,
                    etiqueta="Compañía",
                    timeout=8,
                )
                time.sleep(0.8)

            # Intentar llenar campos adicionales si fueron capturados en el formulario
            campos_select2 = [
                ("contratacion", ["formControl_Contratacion", "formControl_IdContratacion", "formControl_OrdenesDeCompra_Contratacion"], "CONTRATACIÓN", "Contratación", False),
                ("proveedor", ["formControl_Proveedor", "formControl_IdProveedor", "formControl_OrdenesDeCompra_Proveedor"], "PROVEEDOR", "Proveedor", False),
                ("tipo_documento", ["formControl_TipoDocumento", "formControl_IdTipoDocumento", "formControl_OrdenesDeCompra_TipoDocumento"], "TIPO DE DOCUMENTO", "Tipo de Documento", False),
                ("solicitante", ["formControl_Solicitante", "formControl_IdSolicitante", "formControl_OrdenesDeCompra_Solicitante"], "SOLICITANTE", "Solicitante", True),
            ]
            for key, ids_posibles, lbl_txt, etiqueta, dos_palabras in campos_select2:
                val = str(datos.get(key) or "").strip()
                if not val:
                    continue
                cls._seleccionar_select2_por_label_o_id(
                    driver,
                    ids_posibles=ids_posibles,
                    label_texto=lbl_txt,
                    valor=val,
                    etiqueta=etiqueta,
                    timeout=8,
                    solo_dos_palabras=dos_palabras,
                )
                time.sleep(0.8)

            # Filtrar por Folio de Requisición y marcar los insumos solicitados en la tabla REQUISICIONES
            folio_req = str(datos.get("folio_requisicion") or "").strip()
            insumos_req = [
                it for it in (datos.get("insumos") or [])
                if isinstance(it, dict) and str(it.get("insumo") or "").strip()
            ]
            if folio_req or insumos_req:
                time.sleep(1.5)
                marcados = cls._filtrar_y_marcar_requisiciones(driver, folio_req, insumos_req)
                if marcados > 0 and datos.get("guardar_nube", True):
                    time.sleep(0.8)
                    cls._guardar_oc_nube(driver)

            with cls._lock:
                cls._estado["ejecutando"] = False
                cls._estado["estado"] = "COMPLETADO"
                cls._estado["mensaje"] = "Navegador abierto en 'Agregar Orden de Compra a partir de Requisiciones' con 'Comercializadora' marcado."
                cls._estado["actualizado"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        except Exception as exc:
            err_msg = str(exc)
            cls._registrar_log(f"ERROR: {err_msg}")
            with cls._lock:
                cls._estado["ejecutando"] = False
                cls._estado["estado"] = "ERROR"
                cls._estado["mensaje"] = err_msg
                cls._estado["actualizado"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    @classmethod
    def _seleccionar_select2(
        cls,
        driver: Any,
        select_id: str,
        valor: str,
        etiqueta: str = "",
        timeout: int = 10,
    ) -> bool:
        """Abre un Select2 por su ID, escribe el texto de búsqueda y selecciona la coincidencia."""
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        try:
            # Esperar a que exista un contenedor visible dentro del modal flotante (el último visible en el DOM)
            def _buscar_combo_visible(d):
                combos = d.find_elements(
                    By.CSS_SELECTOR,
                    f"span[aria-labelledby='select2-{select_id}-container']",
                )
                visibles = [c for c in combos if c.is_displayed()]
                return visibles[-1] if visibles else False

            combo = WebDriverWait(driver, timeout).until(_buscar_combo_visible)
            time.sleep(0.4)

            # Obtener el <select> hermano anterior al span.select2 para abrir exactamente el del modal
            abierto = False
            try:
                res_jq = driver.execute_script(
                    """
                    var combo = arguments[0];
                    var s2 = combo.closest('.select2-container');
                    var sel = s2 ? s2.previousElementSibling : null;
                    if (window.jQuery && sel && sel.tagName === 'SELECT') {
                        jQuery(sel).select2('open');
                        return true;
                    }
                    return false;
                    """,
                    combo,
                )
                abierto = bool(res_jq)
            except Exception:
                abierto = False

            if not abierto:
                driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", combo)
                combo.click()

            search_input = WebDriverWait(driver, 5).until(
                EC.visibility_of_element_located(
                    (By.CSS_SELECTOR, ".select2-container--open .select2-search__field")
                )
            )
            search_input.click()
            search_input.clear()
            partes = valor.strip().split()
            termino_busqueda = partes[0] if (len(partes) > 1 and partes[0].isdigit()) else valor
            search_input.send_keys(termino_busqueda)

            results_sel = f"#select2-{select_id}-results li.select2-results__option:not(.select2-results__message):not(.loading-results)"
            WebDriverWait(driver, 10).until(
                lambda d: len(d.find_elements(By.CSS_SELECTOR, results_sel)) > 0
            )
            time.sleep(0.5)
            opciones = driver.find_elements(By.CSS_SELECTOR, results_sel)
            if not opciones:
                return False

            val_up = valor.strip().upper()
            term_up = termino_busqueda.strip().upper()
            elegida = next(
                (op for op in opciones if val_up in (op.text or "").strip().upper() or term_up in (op.text or "").strip().upper()),
                opciones[0],
            )
            try:
                elegida.click()
            except Exception:
                driver.execute_script(
                    "var evt = new MouseEvent('mouseup', {bubbles: true, cancelable: true}); arguments[0].dispatchEvent(evt); arguments[0].click();",
                    elegida,
                )
            cls._registrar_log(f"{etiqueta or select_id} seleccionado: {valor}")
            return True
        except Exception as exc:
            cls._registrar_log(f"Aviso seleccionando {etiqueta or select_id} ({valor}): {exc}")
            return False

    @classmethod
    def _sin_acentos(cls, texto: str) -> str:
        s = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")
        return " ".join(s.upper().split())

    @classmethod
    def _seleccionar_select2_por_label_o_id(
        cls,
        driver: Any,
        ids_posibles: List[str],
        label_texto: str,
        valor: str,
        etiqueta: str = "",
        timeout: int = 8,
        solo_dos_palabras: bool = False,
    ) -> bool:
        """Busca un Select2 dentro del modal visible por su ID o por el texto de su <label> y selecciona la opción."""
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        # 1. Intentar por IDs conocidos (si no requiere recorte de 2 palabras)
        if not solo_dos_palabras:
            for cid in ids_posibles:
                combos = driver.find_elements(By.CSS_SELECTOR, f"span[aria-labelledby='select2-{cid}-container']")
                if any(c.is_displayed() for c in combos):
                    if cls._seleccionar_select2(driver, cid, valor, etiqueta, timeout=timeout):
                        return True

        # 2. Buscar por texto del <label> dentro del modal visible (último form-group visible)
        try:
            def _encontrar_combo_por_label(d):
                sel_el = d.execute_script(
                    """
                    var target = arguments[0].toUpperCase();
                    var labels = Array.from(document.querySelectorAll('label'));
                    var matches = [];
                    for (var i = 0; i < labels.length; i++) {
                        var lb = labels[i];
                        if (!lb.offsetParent) continue;
                        var txt = (lb.innerText || '').toUpperCase();
                        if (txt.indexOf(target) !== -1) {
                            var grp = lb.closest('.form-group');
                            if (grp) {
                                var combo = grp.querySelector('.select2-selection');
                                if (combo && combo.offsetParent) matches.push(combo);
                            }
                        }
                    }
                    return matches.length ? matches[matches.length - 1] : null;
                    """,
                    label_texto,
                )
                return sel_el if sel_el else False

            combo = WebDriverWait(driver, timeout).until(_encontrar_combo_por_label)
            abierto = driver.execute_script(
                """
                var combo = arguments[0];
                var s2 = combo.closest('.select2-container');
                var sel = s2 ? s2.previousElementSibling : null;
                if (window.jQuery && sel && sel.tagName === 'SELECT') {
                    jQuery(sel).select2('open');
                    return true;
                }
                return false;
                """,
                combo,
            )
            if not abierto:
                combo.click()

            # Escribir en el buscador:
            # - Código numérico si empieza con dígitos (ej. '01 ...')
            # - Primeras 2 palabras si solo_dos_palabras=True (ej. Solicitante)
            # - Texto completo en el resto
            partes = valor.strip().split()
            if len(partes) > 1 and partes[0].isdigit():
                termino_busqueda = partes[0]
            elif solo_dos_palabras and len(partes) > 2:
                termino_busqueda = " ".join(partes[:2])
            else:
                termino_busqueda = valor

            try:
                search_input = WebDriverWait(driver, 2).until(
                    EC.visibility_of_element_located(
                        (By.CSS_SELECTOR, ".select2-container--open .select2-search__field")
                    )
                )
                search_input.click()
                search_input.clear()
                search_input.send_keys(termino_busqueda)
                time.sleep(0.6)
            except Exception:
                pass

            results_sel = ".select2-container--open li.select2-results__option:not(.select2-results__message):not(.loading-results)"
            WebDriverWait(driver, 8).until(
                lambda d: len(d.find_elements(By.CSS_SELECTOR, results_sel)) > 0
            )
            time.sleep(0.4)
            opciones = driver.find_elements(By.CSS_SELECTOR, results_sel)
            val_norm = cls._sin_acentos(valor)
            term_norm = cls._sin_acentos(termino_busqueda)

            elegida = next(
                (op for op in opciones if val_norm in cls._sin_acentos(op.text)),
                None,
            ) or next(
                (op for op in opciones if term_norm in cls._sin_acentos(op.text)),
                opciones[0] if opciones else None,
            )
            if not elegida:
                return False
            try:
                elegida.click()
            except Exception:
                driver.execute_script(
                    "var evt = new MouseEvent('mouseup', {bubbles: true, cancelable: true}); arguments[0].dispatchEvent(evt); arguments[0].click();",
                    elegida,
                )
            cls._registrar_log(f"{etiqueta or label_texto} seleccionado: {valor}")
            return True
        except Exception as exc:
            cls._registrar_log(f"Aviso seleccionando {etiqueta or label_texto} ({valor}): {exc}")
            return False

    @classmethod
    def _filtrar_y_marcar_requisiciones(
        cls,
        driver: Any,
        folio_req: str,
        insumos_req: List[Dict[str, Any]],
    ) -> int:
        """Filtra la tabla REQUISICIONES por folio y marca el check de cada insumo solicitado."""
        from selenium.webdriver.common.by import By
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support.ui import WebDriverWait

        marcados_count = 0
        try:
            # 1. Localizar el buscador del grid REQUISICIONES dentro del modal visible (último buscador visible)
            if folio_req:
                cls._registrar_log(f"Buscando folio de requisición '{folio_req}' en la tabla REQUISICIONES...")
                buscadores = driver.find_elements(
                    By.CSS_SELECTOR,
                    ".dx-datagrid-search-panel input.dx-texteditor-input",
                )
                visibles = [b for b in buscadores if b.is_displayed()]
                if visibles:
                    buscador = visibles[-1]
                    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", buscador)
                    buscador.click()
                    buscador.clear()
                    buscador.send_keys(folio_req)
                    time.sleep(1.8)
            else:
                # Si no se filtró por folio, intentar mostrar "Todos" en el paginador si está disponible
                try:
                    btn_todos = driver.execute_script(
                        """
                        var btns = Array.from(document.querySelectorAll('.dx-page-size'));
                        var vis = btns.filter(function(b) { return b.offsetParent && /todos/i.test(b.innerText || ''); });
                        if (vis.length) { vis[vis.length - 1].click(); return true; }
                        return false;
                        """
                    )
                    if btn_todos:
                        time.sleep(1.2)
                except Exception:
                    pass

            if not insumos_req:
                return 0

            # 2. Esperar filas de datos visibles en el grid del modal
            def _obtener_filas_visibles(d):
                filas = d.find_elements(By.CSS_SELECTOR, "tr.dx-data-row")
                return [f for f in filas if f.is_displayed()]

            WebDriverWait(driver, 8).until(_obtener_filas_visibles)

            def _parse_num(txt: str) -> Optional[float]:
                try:
                    limpio = str(txt or "").replace(",", "").replace("$", "").strip()
                    return float(limpio) if limpio else None
                except Exception:
                    return None

            # Detectar índice de columna CANT. REQ. desde los encabezados visibles del grid
            idx_cant_req = driver.execute_script(
                """
                var headers = Array.from(document.querySelectorAll('.dx-datagrid-headers td'));
                for (var i = 0; i < headers.length; i++) {
                    var t = (headers[i].innerText || '').toUpperCase();
                    if (t.indexOf('CANT. REQ') !== -1 || t.indexOf('CANT REQ') !== -1) {
                        return headers[i].cellIndex;
                    }
                }
                return 5;
                """
            )

            filas_ya_marcadas = set()

            for it in insumos_req:
                insumo_clave = str(it.get("insumo") or "").strip().upper()
                cantidad_str = str(it.get("cantidad") or "").strip()
                cantidad_obj = _parse_num(cantidad_str)
                if not insumo_clave:
                    continue

                # Re-consultar filas visibles en cada iteración porque dgOnClickSelect re-renderiza el grid
                filas_vis = WebDriverWait(driver, 8).until(_obtener_filas_visibles)

                candidatas = []
                for idx_f, fila in enumerate(filas_vis):
                    try:
                        txt_fila = (fila.text or "").upper()
                    except Exception:
                        continue
                    if insumo_clave in txt_fila:
                        cant_req_val = None
                        try:
                            tds = fila.find_elements(By.TAG_NAME, "td")
                            if idx_cant_req is not None and 0 <= int(idx_cant_req) < len(tds):
                                cant_req_val = _parse_num(tds[int(idx_cant_req)].text)
                        except Exception:
                            cant_req_val = None
                        candidatas.append((idx_f, fila, cant_req_val))

                if not candidatas:
                    cls._registrar_log(f"No se encontró el insumo '{insumo_clave}' en las filas visibles.")
                    continue

                # Elegir primero la que coincida en INSUMO + CANT. REQ. (si se dio cantidad)
                elegida = None
                if cantidad_obj is not None:
                    for idx_f, fila, cant_req_val in candidatas:
                        if idx_f not in filas_ya_marcadas and cant_req_val is not None and abs(cant_req_val - cantidad_obj) <= 0.01:
                            elegida = (idx_f, fila)
                            break

                # Respaldo: primera fila coincidente por INSUMO que no hayamos marcado aún
                if elegida is None:
                    for idx_f, fila, _ in candidatas:
                        if idx_f not in filas_ya_marcadas:
                            elegida = (idx_f, fila)
                            break
                if elegida is None:
                    elegida = (candidatas[0][0], candidatas[0][1])

                idx_elegida, fila_encontrada = elegida
                filas_ya_marcadas.add(idx_elegida)

                # Marcar checkbox real de Enkontrol: <i title="No Seleccionado" onclick="window.dgOnClickSelect(...)">
                try:
                    icono_chk = None
                    for sel_chk in (
                        "i[title='No Seleccionado']",
                        "i[onclick*='dgOnClickSelect']",
                        "i.fa-square",
                        "td.dx-command-select .dx-checkbox",
                    ):
                        encontrados = fila_encontrada.find_elements(By.CSS_SELECTOR, sel_chk)
                        if encontrados:
                            icono_chk = encontrados[0]
                            break

                    if not icono_chk:
                        raise RuntimeError("No se encontró el icono de check en la fila.")

                    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", icono_chk)
                    titulo_chk = (icono_chk.get_attribute("title") or "").strip().lower()
                    clases_chk = (icono_chk.get_attribute("class") or "").lower()
                    ya_marcado = ("seleccionado" in titulo_chk and "no seleccionado" not in titulo_chk) or ("dx-checkbox-checked" in clases_chk) or ("fa-check-square" in clases_chk)

                    if not ya_marcado:
                        try:
                            icono_chk.click()
                        except Exception:
                            driver.execute_script("arguments[0].click();", icono_chk)
                        time.sleep(0.8)

                    marcados_count += 1
                    cls._registrar_log(
                        f"Insumo '{insumo_clave}' (Cant. Req: {cantidad_str or 'N/A'}) marcado con check."
                    )
                except Exception as e_chk:
                    cls._registrar_log(f"No se pudo marcar check para '{insumo_clave}': {e_chk}")

        except Exception as exc:
            cls._registrar_log(f"Aviso filtrando/marcando requisiciones: {exc}")
        return marcados_count

    @classmethod
    def _guardar_oc_nube(cls, driver: Any) -> bool:
        """Hace clic en el botón de la nube (Guardar OC) en la esquina superior derecha del modal."""
        try:
            cls._registrar_log("Buscando botón de Guardar (nube) en la ventana de OC...")
            btn_nube = driver.execute_script(
                """
                // Buscar primero iconos de nube visibles dentro del modal/ventana superior
                var iconos = Array.from(document.querySelectorAll("i[class*='fa-cloud'], span[class*='fa-cloud']"));
                var visibles = iconos.filter(function(el) { return el.offsetParent !== null; });
                if (visibles.length) {
                    var ic = visibles[visibles.length - 1];
                    return ic.closest('button, a') || ic;
                }
                // Respaldo: botones con title/aria-label Guardar visibles
                var btns = Array.from(document.querySelectorAll("button[title*='Guardar'], a[title*='Guardar'], button[aria-label*='Guardar']"));
                var visBtns = btns.filter(function(b) { return b.offsetParent !== null; });
                return visBtns.length ? visBtns[visBtns.length - 1] : null;
                """
            )
            if not btn_nube:
                cls._registrar_log("No se encontró el botón de la nube (Guardar) visible.")
                return False

            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", btn_nube)
            time.sleep(0.3)
            try:
                btn_nube.click()
            except Exception:
                driver.execute_script("arguments[0].click();", btn_nube)

            time.sleep(1.5)
            cls._registrar_log("Botón de la nube (Guardar OC) presionado correctamente.")
            return True
        except Exception as exc:
            cls._registrar_log(f"Aviso al pulsar botón de la nube: {exc}")
            return False
