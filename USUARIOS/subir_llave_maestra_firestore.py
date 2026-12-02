"""
Actualiza USUARIOS/data/puestos.json y la colección 'POSICIONES' en Firestore
a partir de USUARIOS/data/llave_maestra_posiciones.json.
"""

import json
import os
import sys
import time
from typing import Any, Dict

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from core.firebase_client import FirebaseClient, _sanitizar_doc_id

LLAVE_PATH = os.path.join(BASE_DIR, "USUARIOS", "data", "llave_maestra_posiciones.json")


def subir_llave_maestra() -> Dict[str, Any]:
    with open(LLAVE_PATH, "r", encoding="utf-8") as f:
        llave = json.load(f)

    posiciones_src = llave.get("posiciones", {})
    if not posiciones_src:
        raise RuntimeError("No hay posiciones en llave_maestra_posiciones.json")

    ahora = time.strftime("%Y-%m-%d %H:%M:%S")
    puestos_locales = FirebaseClient._leer_puestos_locales()
    docs_para_firestore: Dict[str, Dict[str, Any]] = {}

    for pos_nom, info in posiciones_src.items():
        nombre_limpio = str(pos_nom).strip().upper()
        if not nombre_limpio:
            continue

        area_obj = info.get("area_organizacion") or {}
        area_nom = str(area_obj.get("nombre") or "").strip()
        area_cve = str(area_obj.get("clave") or "").strip()

        grupos_det = info.get("grupos") or []
        grupos_nombres = [
            str(g.get("nombre")).strip()
            for g in grupos_det
            if isinstance(g, dict) and g.get("nombre")
        ]

        niveles = info.get("niveles_asignados") or []
        clasif = info.get("clasificadores") or {}
        resumen_abuelo = info.get("resumen_clasificadores") or {}
        total_cls = int(info.get("total_clasificadores") or 0)

        payload_pos: Dict[str, Any] = {
            "nombre": nombre_limpio,
            "area_organizacion": area_nom,
            "area_organizacional": area_nom,
            "area_clave": area_cve,
            "time_zone": info.get("time_zone") or "(UTC-06:00) Guadalajara, Ciudad de México, Monterrey",
            "clave_posicion_cloud": info.get("clave_posicion") or "",
            "id_posicion_cloud": info.get("id_posicion"),
            "niveles_asignados": niveles,
            "grupos": grupos_nombres,
            "grupos_detalle": grupos_det,
            "clasificadores": clasif,
            "resumen_clasificadores_por_abuelo": resumen_abuelo,
            "total_clasificadores": total_cls,
            "usuario_referencia_id": info.get("id_usuario"),
            "usuario_referencia_nombre": info.get("nombre_usuario") or "",
            "actualizado_en": ahora,
        }

        actual = puestos_locales.get(nombre_limpio, {})
        if isinstance(actual, dict):
            actual.update(payload_pos)
            puestos_locales[nombre_limpio] = actual
        else:
            puestos_locales[nombre_limpio] = payload_pos

        doc_id = _sanitizar_doc_id(nombre_limpio)
        docs_para_firestore[doc_id] = puestos_locales[nombre_limpio]

    # 1. Guardar respaldo local en puestos.json y refrescar caché en RAM
    with FirebaseClient._lock:
        FirebaseClient._escribir_puestos_locales(puestos_locales)
        FirebaseClient._cache_puestos = puestos_locales

    # 2. Subir en batches a Firestore (colección POSICIONES)
    db = FirebaseClient.get_db()
    if db is None:
        raise RuntimeError("No se pudo conectar a Firestore (revisa firebase_credentials.json).")

    col = db.collection("POSICIONES")
    items = list(docs_para_firestore.items())
    tam_lote = 100
    subidos = 0

    for i in range(0, len(items), tam_lote):
        lote = items[i : i + tam_lote]
        batch = db.batch()
        for doc_id, data in lote:
            batch.set(col.document(doc_id), data, merge=True)
        batch.commit(timeout=30.0)
        subidos += len(lote)
        print(f"Subidos a Firestore POSICIONES: {subidos}/{len(items)}", flush=True)

    col.document("META_CONSECUTIVO").set({"puestos_actualizado_en": ahora}, merge=True)

    return {
        "ok": True,
        "total_locales": len(puestos_locales),
        "total_subidos_firestore": subidos,
    }


if __name__ == "__main__":
    res = subir_llave_maestra()
    print("[LISTO]", res)
