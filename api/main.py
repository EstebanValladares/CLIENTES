from Shared import es_modo_master, router as shared_router, obtener_estado_cliente, obtener_estado_oc_publicacion

import os
import json
import time
import threading
import urllib.request
import urllib.error
import subprocess
import re
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse

from api.routes import auth, usuarios, bots, operaciones, obras, proveedores_contratistas, chat, mapeo, escalatorias, oc_contratos, ek9_ek10, orden_compra
from core.auth_service import SESSION_COOKIE_NAME, init_auth_db, verificar_token_sesion
from core.user_service import UserService
from core.daemon_oc_service import iniciar_demonio_oc, forzar_sincronizacion_ahora
from core.auto_publisher import iniciar_auto_publisher

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

app = FastAPI(
    title="Dashboard Intelligence Solutions - VELAS",
    description="Clean Architecture API para control de bots RPA, Selenium y Gestión de Usuarios",
    version="2.0.0"
)

# CORS habilitado para flexibilidad de integración
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/"):
        rutas_publicas = ("/api/auth/login", "/api/auth/logout", "/api/auth/me")
        token = request.cookies.get(SESSION_COOKIE_NAME)
        user = verificar_token_sesion(token)
        if user:
            request.state.user = user
        elif path not in rutas_publicas and not path.startswith("/api/chat/"):
            return JSONResponse(status_code=401, content={"detail": "Sesión no iniciada o expirada."})
    return await call_next(request)

# Registrar rutas de dominio
app.include_router(auth.router)
app.include_router(usuarios.router)
app.include_router(bots.router)
app.include_router(operaciones.router)
app.include_router(obras.router)
app.include_router(proveedores_contratistas.router)
app.include_router(chat.router)
app.include_router(mapeo.router)
app.include_router(escalatorias.router)
app.include_router(oc_contratos.router)
app.include_router(ek9_ek10.router)
app.include_router(orden_compra.router)
app.include_router(shared_router)

@app.get("/api/metricas")
def metricas_globales():
    """KPIs del NUCLEO optimizados"""
    lista_usr = UserService.obtener_usuarios()
    catalogo = bots.BotRunnerService.obtener_catalogo()

    # Historial NUCLEO
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    hist_path = os.path.join(base_dir, "NUCLEO", "reportes", "historial.jsonl")
    total_ejec = 0
    total_ok = 0

    if os.path.exists(hist_path):
        try:
            with open(hist_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        total_ejec += 1
                        try:
                            d = json.loads(line)
                            if d.get("veredicto") == "OK":
                                total_ok += 1
                        except Exception:
                            pass
        except Exception:
            pass

    tasa_exito = round((total_ok / total_ejec * 100), 1) if total_ejec > 0 else 100.0

    return {
        "total_usuarios": len(lista_usr),
        "total_bots": len(catalogo),
        "total_ejecuciones": total_ejec,
        "tasa_exito": tasa_exito
    }

# ==============================================================================
# TORRE DE CONTROL: TELEMETRÍA EN VIVO (OC & CLIENTES)
# ==============================================================================
_estado_torre_cache = {
    "id": "OC",
    "nombre": "OC",
    "descripcion": "Control de Pagos & Órdenes de Compra",
    "icono": "fa-solid fa-file-invoice-dollar",
    "salud": "0%",
    "estado": "OFFLINE",
    "activo": False,
    "servicios": "Desconectado",
    "conexion": "http://127.0.0.1:5000",
    "ocs_hoy": 0,
    "monto_hoy": 0.0,
    "total_ocs": 0,
    "errores": 1,
    "latencia_ms": 0,
    "uptime": "0s",
    "ultima_fecha": "-"
}
_lock_torre = threading.Lock()

def _obtener_telemetria_directa_sqlite():
    """Fallback ultrarrápido: si Laravel no está encendido, lee la telemetría directo de SQLite."""
    db_candidates = [
        os.path.join(BASE_DIR, "..", "CONTROL_PAGOS_OC", "datos", "ecosistema_oc.db"),
        os.path.join(BASE_DIR, "..", "CONTROL_PAGOS_OC", "database", "ecosistema_oc.db"),
    ]
    for db_path in db_candidates:
        if os.path.isfile(db_path):
            try:
                import sqlite3
                conn = sqlite3.connect(db_path, timeout=1.0)
                cur = conn.cursor()
                
                cur.execute("SELECT COUNT(1) FROM ordenes_compra_ek9 WHERE empresa = 'ARYVE'")
                total_aryve = cur.fetchone()[0] or 0
                cur.execute("SELECT COUNT(1) FROM ordenes_compra_ek9 WHERE empresa = 'VELAS'")
                total_velas = cur.fetchone()[0] or 0

                cur.execute("SELECT COUNT(1), COALESCE(SUM(total), 0) FROM ordenes_compra_ek9 WHERE empresa = 'ARYVE' AND fecha = date('now', 'localtime')")
                r_a = cur.fetchone()
                ocs_a, monto_a = r_a[0] or 0, float(r_a[1] or 0.0)

                cur.execute("SELECT COUNT(1), COALESCE(SUM(total), 0) FROM ordenes_compra_ek9 WHERE empresa = 'VELAS' AND fecha = date('now', 'localtime')")
                r_v = cur.fetchone()
                ocs_v, monto_v = r_v[0] or 0, float(r_v[1] or 0.0)

                conn.close()
                return {
                    "datos": {
                        "dia_hoy": "Hoy",
                        "ocs_hoy_aryve": ocs_a,
                        "ocs_hoy_velas": ocs_v,
                        "ocs_hoy_total": ocs_a + ocs_v,
                        "monto_hoy_aryve": monto_a,
                        "monto_hoy_velas": monto_v,
                        "total_aryve": total_aryve,
                        "total_velas": total_velas,
                        "total_global": total_aryve + total_velas,
                        "errores": 0
                    },
                    "salud": "100%",
                    "estado": "OPERATIVO",
                    "uptime_segundos": 3600,
                    "latencia_db_ms": 1
                }
            except Exception:
                pass
    return None

def _sondear_telemetria_oc():
    """Consulta la telemetría en segundo plano sin congelar la API ni las búsquedas"""
    global _estado_torre_cache
    candidatos_oc = [u for u in [
        os.getenv("CONTROL_PAGOS_OC_URL", ""),
        "http://127.0.0.1:8050/api/telemetria",
        "http://localhost:8050/api/telemetria",
        "http://control_pagos_oc.test/api/telemetria",
        "http://localhost/control_pagos_oc/public/api/telemetria",
        "http://127.0.0.1:8000/api/telemetria",
        "http://127.0.0.1:5000/api/telemetria"
    ] if u]
    
    estado_oc = {
        "id": "OC",
        "nombre": "OC",
        "descripcion": "Control de Pagos & Órdenes de Compra",
        "icono": "fa-solid fa-file-invoice-dollar",
        "salud": "0%",
        "estado": "OFFLINE",
        "activo": False,
        "servicios": "Desconectado",
        "conexion": "http://127.0.0.1:8050",
        "ocs_hoy": 0,
        "monto_hoy": 0.0,
        "total_ocs": 0,
        "errores": 1,
        "latencia_ms": 0,
        "uptime": "0s",
        "ultima_fecha": "-"
    }

    data = None
    url_exitosa = None
    for oc_url in candidatos_oc:
        try:
            req = urllib.request.Request(oc_url, headers={"User-Agent": "TorreControl-CLIENTES"})
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    url_exitosa = oc_url
                    break
        except Exception:
            continue

    if not data:
        data = _obtener_telemetria_directa_sqlite()
        if data:
            url_exitosa = "Base de Datos SQLite (Local)"

    if data:
        try:
            datos = data.get("datos", {})
            uptime_seg = data.get("uptime_segundos", 0)
            if uptime_seg > 3600:
                uptime_str = f"{uptime_seg // 3600}h {(uptime_seg % 3600) // 60}m"
            elif uptime_seg > 60:
                uptime_str = f"{uptime_seg // 60}m {uptime_seg % 60}s"
            else:
                uptime_str = f"{uptime_seg}s"

            dia_nombre = datos.get("dia_hoy", "Hoy")
            estado_oc.update({
                "salud": data.get("salud", "100%"),
                "estado": data.get("estado", "OPERATIVO"),
                "activo": True,
                "servicios": "Aryve / Enkontrol (En Línea)",
                "conexion": url_exitosa,
                "dia_actual": dia_nombre,
                "ocs_hoy_aryve": datos.get("ocs_hoy_aryve", 0),
                "ocs_hoy_velas": datos.get("ocs_hoy_velas", 0),
                "ocs_hoy_total": datos.get("ocs_hoy_total", 0),
                "total_aryve": datos.get("total_aryve", 0),
                "total_velas": datos.get("total_velas", 0),
                "total_global": datos.get("total_global", 0),
                "historial_dias": datos.get("historial_dias", []),
                "errores": datos.get("errores", 0),
                "latencia_ms": data.get("latencia_db_ms", 0),
                "uptime": uptime_str
            })
        except Exception:
            pass

    try:
        pub_info = obtener_estado_oc_publicacion()
        estado_oc.update({
            "desactualizado": pub_info.get("desactualizado", False),
            "estado_publicacion": "CAMBIOS PENDIENTES" if pub_info.get("desactualizado") else "ACTUALIZADO",
            "archivos_pendientes": pub_info.get("archivos_pendientes", 0),
            "ultima_publicacion": pub_info.get("ultima_publicacion", "-"),
            "tiempo_transcurrido": pub_info.get("tiempo_transcurrido", "-"),
            "commit": pub_info.get("commit", "-"),
            "destino": "CONTROL_PAGOS",
            "es_master": es_modo_master()
        })
        if pub_info.get("desactualizado"):
            estado_oc["estado"] = "CAMBIOS PENDIENTES"
    except Exception:
        pass

    with _lock_torre:
        _estado_torre_cache = estado_oc

@app.on_event("startup")
def startup_event():
    init_auth_db()
    # Solo ejecutar demonio de OC si estamos en el entorno MASTER
    if es_modo_master():
        iniciar_demonio_oc(intervalo_segundos=60)
        # Auto-publisher en background desactivado para evitar commits automáticos con cada cambio
        # iniciar_auto_publisher(intervalo_segundos=45)
        from core.mapeo_service import MapeoService
        MapeoService.iniciar_demonio_mapeo(intervalo_minutos=30)
        def _bucle_torre():
            while True:
                _sondear_telemetria_oc()
                time.sleep(4)
        threading.Thread(target=_bucle_torre, daemon=True).start()

@app.post("/api/torre/sync-oc")
def sync_oc_manual():
    """Fuerza la sincronización inmediata de OCs desde Enkontrol"""
    res = forzar_sincronizacion_ahora(dias_atras=2)
    _sondear_telemetria_oc()
    return res

@app.get("/api/torre/proyectos")
def obtener_proyectos_torre(request: Request):
    """
    Torre de Control: Devuelve al instante el estado de la telemetría
    SOLO para usuarios con rol 'master' en entorno MASTER.
    Los usuarios con rol 'cliente' reciben lista vacía [].
    """
    user = getattr(request.state, "user", None)
    if not es_modo_master() or not user or user.get("rol") != "master":
        return []
    with _lock_torre:
        oc = dict(_estado_torre_cache)
    cliente = obtener_estado_cliente()
    return [oc, cliente]

# Servir Frontend (Vue)
STATIC_DIR = os.path.join(os.path.dirname(__file__), "..", "vue")
app.mount("/static", StaticFiles(directory=os.path.join(STATIC_DIR, "static")), name="static")

_html_cache_lock = threading.Lock()
_html_cache_content = None
_html_cache_mtime = 0.0


def _obtener_max_mtime_html() -> float:
    max_t = 0.0
    for root, _, files in os.walk(STATIC_DIR):
        for fname in files:
            if fname.endswith(".html"):
                try:
                    t = os.path.getmtime(os.path.join(root, fname))
                    if t > max_t:
                        max_t = t
                except OSError:
                    pass
    return max_t


def _ensamblar_index_html(index_file: str) -> str:
    global _html_cache_content, _html_cache_mtime
    max_t = _obtener_max_mtime_html()
    with _html_cache_lock:
        if _html_cache_content is not None and max_t <= _html_cache_mtime:
            return _html_cache_content

        with open(index_file, "r", encoding="utf-8") as f:
            html = f.read()

        def _resolver_include(match):
            rel_path = match.group(1).strip()
            target_file = os.path.join(STATIC_DIR, rel_path.replace("/", os.sep))
            if os.path.exists(target_file):
                with open(target_file, "r", encoding="utf-8") as inc_f:
                    return inc_f.read()
            return match.group(0)

        for _ in range(3):
            if "<!-- INCLUDE:" in html:
                html = re.sub(r'<!--\s*INCLUDE:\s*([^\s>]+)\s*-->', _resolver_include, html)
            else:
                break

        _html_cache_content = html
        _html_cache_mtime = max_t
        return html


@app.get("/")
@app.get("/{full_path:path}")
def servir_frontend(full_path: str = ""):
    if full_path.startswith("api/"):
        return JSONResponse(status_code=404, content={"detail": "Ruta de API no encontrada"})
    index_file = os.path.join(STATIC_DIR, "index.html")
    if not os.path.exists(index_file):
        return JSONResponse(status_code=404, content={"mensaje": "Frontend no encontrado"})

    try:
        html = _ensamblar_index_html(index_file)
        return HTMLResponse(content=html, media_type="text/html")
    except Exception:
        return FileResponse(index_file)
