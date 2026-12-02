"""
Extractor de Llave Maestra de Posiciones desde la API oficial de Aryve.
Recorre todas las posiciones registradas en USUARIOS/data/Usuarios.json,
omite usuarios/posiciones vacías, selecciona la plantilla más completa por posición
y guarda el resultado en USUARIOS/data/llave_maestra_posiciones.json.
"""

import base64
import concurrent.futures
import datetime
import json
import os
import sys
import threading
from typing import Any, Dict, List, Optional, Tuple

import requests
import urllib3
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

USUARIOS_JSON = os.path.join(BASE_DIR, "USUARIOS", "data", "Usuarios.json")
SALIDA_JSON = os.path.join(BASE_DIR, "USUARIOS", "data", "llave_maestra_posiciones.json")
ARYVE_BASE = "https://suite.ekloud.net:1445/Aryve"


def _b64(obj: dict) -> str:
    return base64.b64encode(json.dumps(obj).encode("utf-8")).decode("ascii")


def _crear_sesion_aryve() -> Tuple[requests.Session, Dict[str, str]]:
    urllib3.disable_warnings()
    load_dotenv(os.path.join(BASE_DIR, ".env"))
    user = os.getenv("EK10_USER", "").strip()
    pwd = os.getenv("EK10_PASS", "").strip()
    if not user or not pwd:
        raise RuntimeError("Faltan EK10_USER o EK10_PASS en .env")

    s = requests.Session()
    s.verify = False
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": f"{ARYVE_BASE}/",
    }
    r = s.post(
        f"{ARYVE_BASE}/kontrol/login/validate",
        data={"username": user, "password": pwd, "returnUrl": "", "msj": ""},
        headers=headers,
        timeout=15,
    )
    if r.status_code != 200 or ".AspNet.ApplicationCookie" not in s.cookies:
        raise RuntimeError(f"Error de autenticación en Aryve (HTTP {r.status_code})")
    return s, headers


def _extraer_detalle_usuario(
    s: requests.Session, headers: Dict[str, str], uid: int
) -> Optional[Dict[str, Any]]:
    try:
        r_u = s.post(
            f"{ARYVE_BASE}/base/kontrol/usuarios/GetBP/GetUsuario",
            json={"parametros": {"ID": uid}},
            headers=headers,
            timeout=15,
        )
        u_list = r_u.json() if r_u.status_code == 200 else []
        if not u_list or not isinstance(u_list, list):
            return None
        u_info = u_list[0]

        p_usr = _b64({"idUsuario": uid})
        r_niv = s.get(f"{ARYVE_BASE}/kontrol/usuarios/niveles/{p_usr}", headers=headers, timeout=15)
        niv_raw = r_niv.json() if r_niv.status_code == 200 else []
        niveles = []
        for n in (niv_raw if isinstance(niv_raw, list) else []):
            c_obj = n.get("Compania") or {}
            n_obj = n.get("Nivel") or {}
            c_nom = str(c_obj.get("Nombre") or "").strip()
            n_nom = str(n_obj.get("Nombre") or "").strip()
            if c_nom and n_nom:
                niveles.append({
                    "compania": c_nom,
                    "compania_clave": str(c_obj.get("Clave") or "").strip(),
                    "nivel": n_nom,
                    "nivel_clave": str(n_obj.get("Clave") or "").strip(),
                })

        r_grp = s.get(
            f"{ARYVE_BASE}/base/kontrol/GruposUsuario/Get/GetGroupsDetailsUser/{p_usr}",
            headers=headers,
            timeout=15,
        )
        grp_raw = r_grp.json() if r_grp.status_code == 200 else []
        grupos = []
        vistos_g = set()
        for g in (grp_raw if isinstance(grp_raw, list) else []):
            g_obj = g.get("Grupo") or {}
            g_nom = str(g_obj.get("Nombre") or "").strip()
            g_cve = str(g_obj.get("Clave") or "").strip()
            if g_nom and g_nom not in vistos_g:
                vistos_g.add(g_nom)
                grupos.append({
                    "clave": g_cve,
                    "nombre": g_nom,
                    "integrantes": g.get("Integrantes"),
                    "estatus": g.get("Estatus"),
                })

        p_cls = _b64({"claveEntidad": "usuarios", "idEntidad": uid})
        r_cls = s.get(
            f"{ARYVE_BASE}/base/kontrol/catalogoClasificador/Get/GetAllObject/{p_cls}",
            headers=headers,
            timeout=20,
        )
        cls_raw = r_cls.json() if r_cls.status_code == 200 else []
        clasificadores: Dict[str, Any] = {}
        clasificadores_detalle: List[Dict[str, str]] = []
        resumen_abuelo: Dict[str, int] = {}

        for item in (cls_raw if isinstance(cls_raw, list) else []):
            proc = str((item.get("Proceso") or {}).get("Nombre") or "").strip()
            tipo = str((item.get("TipoClasificador") or {}).get("Nombre") or "").strip()
            cls_obj = item.get("Clasificador") or {}
            cve = str(cls_obj.get("Clave") or cls_obj.get("Nombre") or "").strip()
            nom_cls = str(cls_obj.get("Nombre") or "").strip()
            if not tipo or not cve:
                continue

            abuelo = proc if proc else tipo
            resumen_abuelo[abuelo] = resumen_abuelo.get(abuelo, 0) + 1
            clasificadores_detalle.append({
                "proceso": proc,
                "tipo": tipo,
                "clave": cve,
                "nombre": nom_cls,
            })

            if proc and proc.upper() != tipo.upper():
                nodo = clasificadores.setdefault(proc, {})
                if isinstance(nodo, dict):
                    lista = nodo.setdefault(tipo, [])
                    if cve not in lista:
                        lista.append(cve)
            else:
                lista = clasificadores.setdefault(tipo, [])
                if isinstance(lista, list) and cve not in lista:
                    lista.append(cve)

        pos_obj = u_info.get("Posicion") or {}
        area_obj = u_info.get("AreaOrganizacion") or {}
        tz_obj = u_info.get("TimeZone") or {}

        return {
            "id_usuario": uid,
            "nombre_usuario": f"{u_info.get('Nombre', '')} {u_info.get('Apellidos', '')}".strip(),
            "clave_posicion": str(pos_obj.get("Clave") or "").strip(),
            "id_posicion": pos_obj.get("ID"),
            "posicion_nombre": str(pos_obj.get("Nombre") or "").strip().upper(),
            "area_organizacion": {
                "clave": str(area_obj.get("Clave") or "").strip(),
                "nombre": str(area_obj.get("Nombre") or "").strip(),
            },
            "time_zone": str(tz_obj.get("Nombre") or "").strip(),
            "niveles_asignados": niveles,
            "grupos": grupos,
            "clasificadores": clasificadores,
            "clasificadores_detalle": clasificadores_detalle,
            "resumen_clasificadores": resumen_abuelo,
            "total_clasificadores": len(clasificadores_detalle),
        }
    except Exception:
        return None


def _puntaje_completitud(info: Dict[str, Any]) -> Tuple[int, int]:
    """Calcula qué tan completa está una plantilla (bloques con datos, total items)."""
    tiene_niv = 1 if info.get("niveles_asignados") else 0
    tiene_grp = 1 if info.get("grupos") else 0
    tiene_cls = 1 if info.get("total_clasificadores", 0) > 0 else 0
    tiene_area = 1 if (info.get("area_organizacion") or {}).get("nombre") else 0
    bloques = tiene_niv + tiene_grp + tiene_cls + tiene_area
    total_items = len(info.get("niveles_asignados", [])) + len(info.get("grupos", [])) + info.get("total_clasificadores", 0)
    return bloques, total_items


def extraer_todas_las_posiciones(max_workers: int = 6) -> Dict[str, Any]:
    with open(USUARIOS_JSON, "r", encoding="utf-8") as f:
        usuarios = json.load(f)

    por_posicion: Dict[str, List[Dict[str, Any]]] = {}
    for u in usuarios:
        pos = str(u.get("Posicion") or "").strip().upper()
        uid = u.get("ID")
        if not pos or pos in ("SIN POSICIÓN", "SIN POSICION") or not uid:
            continue
        por_posicion.setdefault(pos, []).append(u)

    # Ordenar candidatos de cada posición: primero activos
    for pos, lista in por_posicion.items():
        lista.sort(key=lambda x: 0 if str(x.get("Estatus", "")).lower() == "activo" else 1)

    sesion, headers = _crear_sesion_aryve()
    lock = threading.Lock()
    posiciones_resultado: Dict[str, Any] = {}
    omitidas_vacias: List[str] = []
    total_pos = len(por_posicion)
    procesadas = 0

    def _procesar_posicion(item: Tuple[str, List[Dict[str, Any]]]):
        nonlocal procesadas
        pos_nom, candidatos = item
        mejor: Optional[Dict[str, Any]] = None
        mejor_score = (0, 0)

        # Revisar hasta 6 candidatos por posición hasta hallar uno con Niveles + Grupos + Clasificadores
        for cand in candidatos[:6]:
            uid = int(cand["ID"])
            det = _extraer_detalle_usuario(sesion, headers, uid)
            if not det:
                continue
            score = _puntaje_completitud(det)
            # Solo considerar si tiene al menos Niveles, Grupos o Clasificadores (no vacía)
            if score[1] > 0 and score > mejor_score:
                mejor = det
                mejor_score = score
            # Si ya tiene Niveles, Grupos y Clasificadores, es plantilla completa -> parar búsqueda
            if det.get("niveles_asignados") and det.get("grupos") and det.get("total_clasificadores", 0) > 0:
                break

        with lock:
            procesadas += 1
            if mejor and (mejor.get("niveles_asignados") or mejor.get("grupos") or mejor.get("total_clasificadores", 0) > 0):
                posiciones_resultado[pos_nom] = mejor
            else:
                omitidas_vacias.append(pos_nom)
            if procesadas % 25 == 0 or procesadas == total_pos:
                print(f"[{procesadas}/{total_pos}] Con datos: {len(posiciones_resultado)} | Omitidas vacías: {len(omitidas_vacias)}", flush=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        list(pool.map(_procesar_posicion, sorted(por_posicion.items())))

    salida = {
        "fecha_extraccion": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_posiciones_analizadas": total_pos,
        "total_posiciones_con_datos": len(posiciones_resultado),
        "total_posiciones_omitidas_vacias": len(omitidas_vacias),
        "posiciones": dict(sorted(posiciones_resultado.items())),
        "posiciones_omitidas_vacias": sorted(omitidas_vacias),
    }
    with open(SALIDA_JSON, "w", encoding="utf-8") as f:
        json.dump(salida, f, ensure_ascii=False, indent=2)

    return salida


if __name__ == "__main__":
    res = extraer_todas_las_posiciones()
    print(f"\n[LISTO] Guardado en: {SALIDA_JSON}")
    print(f"Posiciones con datos: {res['total_posiciones_con_datos']} | Omitidas vacías: {res['total_posiciones_omitidas_vacias']}")
