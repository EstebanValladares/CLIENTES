"""
Servicio de sincronización con Google Drive / Google Sheets para EK9 - EK10.
Soporta tanto archivos .xlsx alojados en Google Drive como Hojas de cálculo de Google nativas,
usando OAuth 2.0 local para operar con la cuenta del usuario (sin requerir ser dueño del archivo).
"""

import io
import os
import re
import threading
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
try:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload
    GOOGLE_DRIVE_DISPONIBLE = True
except ImportError:
    Request = None
    Credentials = None
    InstalledAppFlow = None
    build = None
    MediaIoBaseDownload = None
    MediaIoBaseUpload = None
    GOOGLE_DRIVE_DISPONIBLE = False

SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/spreadsheets",
]

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLIENT_FILE = os.path.join(BASE_DIR, "google_oauth_client.json")
TOKEN_FILE = os.path.join(BASE_DIR, "google_token.json")

GOOGLE_SHEET_MIME = "application/vnd.google-apps.spreadsheet"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

CAMPOS_SYNC_ORDEN = (
    "REQUISICION_EK10",
    "COMPLEMENTO",
    "ORDEN_COMPRA_EK10",
    "ESTADO",
    "VERIFICADO_ARYVE",
    "ORIGEN_REQUISICION",
)

_drive_lock = threading.Lock()


def _norm_header(val: Any) -> str:
    if val is None:
        return ""
    txt = str(val).strip().upper()
    txt = "".join(
        c for c in unicodedata.normalize("NFD", txt)
        if unicodedata.category(c) != "Mn"
    )
    txt = re.sub(r"[^A-Z0-9]+", "_", txt).strip("_")
    return txt


def extraer_file_id(url_o_id: str) -> str:
    """Extrae el fileId de una URL de Google Drive / Google Sheets o devuelve el ID si ya lo es."""
    raw = (url_o_id or "").strip()
    if not raw:
        raise ValueError("Ingresa un enlace o ID válido de Google Drive / Sheets.")

    patrones = [
        r"/spreadsheets/d/([a-zA-Z0-9_-]+)",
        r"/file/d/([a-zA-Z0-9_-]+)",
        r"[?&]id=([a-zA-Z0-9_-]+)",
        r"^([a-zA-Z0-9_-]{20,})$",
    ]
    for pat in patrones:
        m = re.search(pat, raw)
        if m:
            return m.group(1)

    raise ValueError("No se pudo extraer el ID del archivo desde ese enlace.")


def _cargar_creds_existentes() -> Optional[Credentials]:
    if not os.path.exists(TOKEN_FILE):
        return None
    try:
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            with open(TOKEN_FILE, "w", encoding="utf-8") as f:
                f.write(creds.to_json())
        return creds
    except Exception:
        return None


def obtener_estado_oauth() -> Dict[str, Any]:
    client_ok = os.path.exists(CLIENT_FILE)
    creds = _cargar_creds_existentes() if client_ok else None
    autenticado = bool(creds and creds.valid)
    return {
        "client_configurado": client_ok,
        "autenticado": autenticado,
    }


def conectar_oauth(forzar: bool = False) -> Dict[str, Any]:
    """Obtiene o renueva el token OAuth 2.0 (abre navegador local si hace falta)."""
    if not os.path.exists(CLIENT_FILE):
        raise FileNotFoundError(
            "No existe 'google_oauth_client.json' en DASHBOARD_EK10."
        )

    if not forzar:
        creds = _cargar_creds_existentes()
        if creds and creds.valid:
            return {"ok": True, "autenticado": True}

    flow = InstalledAppFlow.from_client_secrets_file(CLIENT_FILE, SCOPES)
    creds = flow.run_local_server(port=0)
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        f.write(creds.to_json())
    return {"ok": True, "autenticado": True}


def _obtener_creds_validas() -> Credentials:
    if not os.path.exists(CLIENT_FILE):
        raise RuntimeError("Falta 'google_oauth_client.json' en DASHBOARD_EK10.")
    creds = _cargar_creds_existentes()
    if not creds or not creds.valid:
        raise RuntimeError(
            "Sesión de Google no autorizada aún. Haz clic en 'Conectar Google' primero."
        )
    return creds


def _col_letter(idx_1_based: int) -> str:
    res = ""
    n = idx_1_based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _detectar_hojas(nombres: List[str]) -> Tuple[Optional[str], Optional[str]]:
    hoja_ordenes = None
    hoja_detalle = None
    for h in nombres:
        norm = _norm_header(h)
        if hoja_ordenes is None and any(k in norm for k in ("ORDEN", "EY0", "RESUMEN", "CABECERA")):
            hoja_ordenes = h
        elif hoja_detalle is None and any(k in norm for k in ("DETALLE", "PARTIDA", "INSUMO", "MATERIAL")):
            hoja_detalle = h
    if hoja_ordenes is None and nombres:
        hoja_ordenes = nombres[0]
    if hoja_detalle is None and len(nombres) > 1:
        hoja_detalle = next((h for h in nombres if h != hoja_ordenes), None)
    return hoja_ordenes, hoja_detalle


def _to_int_num(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    try:
        return int(float(str(val).strip()))
    except Exception:
        return None


def descargar_xlsx_desde_drive(url_o_id: str) -> Dict[str, Any]:
    """Descarga un .xlsx desde Drive (o exporta un Google Sheet a .xlsx) y devuelve sus bytes y metadatos."""
    file_id = extraer_file_id(url_o_id)
    creds = _obtener_creds_validas()

    with _drive_lock:
        drive = build("drive", "v3", credentials=creds)
        meta = drive.files().get(
            fileId=file_id,
            fields="id,name,mimeType,capabilities(canEdit)",
            supportsAllDrives=True,
        ).execute()

        mime = meta.get("mimeType", "")
        nombre = meta.get("name", f"drive_{file_id}.xlsx")
        can_edit = bool(meta.get("capabilities", {}).get("canEdit", False))

        if mime == GOOGLE_SHEET_MIME:
            req = drive.files().export_media(fileId=file_id, mimeType=XLSX_MIME)
            if not nombre.lower().endswith(".xlsx"):
                nombre = f"{nombre}.xlsx"
        else:
            req = drive.files().get_media(fileId=file_id, supportsAllDrives=True)

        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, req)
        done = False
        while not done:
            _, done = downloader.next_chunk()

    return {
        "file_id": file_id,
        "nombre": nombre,
        "mime_type": mime,
        "can_edit": can_edit,
        "contenido": buf.getvalue(),
    }


def _actualizar_hoja_openpyxl(ws, numero_target: int, valores_por_campo: Dict[str, Any]) -> int:
    """Actualiza las filas donde NUMERO == numero_target en una hoja openpyxl."""
    headers: Dict[str, int] = {}
    for col_idx in range(1, ws.max_column + 1):
        h = _norm_header(ws.cell(row=1, column=col_idx).value)
        if h and h not in headers:
            headers[h] = col_idx

    col_num = headers.get("NUMERO") or headers.get("ORDEN")
    if not col_num:
        return 0

    filas_actualizadas = 0
    for row_idx in range(2, ws.max_row + 1):
        num_val = _to_int_num(ws.cell(row=row_idx, column=col_num).value)
        if num_val == numero_target:
            for campo, val in valores_por_campo.items():
                col_idx = headers.get(campo)
                if col_idx:
                    ws.cell(row=row_idx, column=col_idx, value=val if val not in ("", None) else None)
            filas_actualizadas += 1
    return filas_actualizadas


def _sincronizar_google_sheet_nativo(
    creds: Credentials,
    file_id: str,
    numero_target: int,
    valores_por_campo: Dict[str, Any],
) -> Dict[str, Any]:
    sheets = build("sheets", "v4", credentials=creds)
    ss = sheets.spreadsheets().get(spreadsheetId=file_id).execute()
    nombres = [s["properties"]["title"] for s in ss.get("sheets", [])]
    hoja_ordenes, hoja_detalle = _detectar_hojas(nombres)

    data_updates = []
    filas_ordenes = 0
    filas_detalle = 0

    for idx_hoja, nombre_hoja in enumerate([hoja_ordenes, hoja_detalle]):
        if not nombre_hoja:
            continue
        res = sheets.spreadsheets().values().get(
            spreadsheetId=file_id,
            range=f"'{nombre_hoja}'!A1:Z",
        ).execute()
        rows = res.get("values", [])
        if not rows:
            continue

        headers = {_norm_header(h): c_idx + 1 for c_idx, h in enumerate(rows[0]) if _norm_header(h)}
        col_num = headers.get("NUMERO") or headers.get("ORDEN")
        if not col_num:
            continue

        for r_idx in range(1, len(rows)):
            row = rows[r_idx]
            raw_num = row[col_num - 1] if col_num - 1 < len(row) else None
            if _to_int_num(raw_num) == numero_target:
                for campo, val in valores_por_campo.items():
                    c_idx = headers.get(campo)
                    if c_idx:
                        celda = f"'{nombre_hoja}'!{_col_letter(c_idx)}{r_idx + 1}"
                        data_updates.append({
                            "range": celda,
                            "values": [["" if val is None else val]],
                        })
                if idx_hoja == 0:
                    filas_ordenes += 1
                else:
                    filas_detalle += 1

    if data_updates:
        sheets.spreadsheets().values().batchUpdate(
            spreadsheetId=file_id,
            body={"valueInputOption": "USER_ENTERED", "data": data_updates},
        ).execute()

    return {"ok": True, "filas_ordenes": filas_ordenes, "filas_detalle": filas_detalle}


def sincronizar_orden_en_drive(file_id: str, orden: Dict[str, Any]) -> Dict[str, Any]:
    """
    Sincroniza los campos editados de una orden (por NUMERO) hacia el archivo en Google Drive
    (.xlsx o Google Sheet nativo), actualizando tanto la hoja de Órdenes como la de Detalle.
    """
    numero_target = _to_int_num(orden.get("NUMERO"))
    if numero_target is None:
        return {"ok": False, "detail": "NUMERO inválido"}

    valores_por_campo = {
        k: orden.get(k) for k in CAMPOS_SYNC_ORDEN if k in orden
    }
    if not valores_por_campo:
        return {"ok": True, "filas_ordenes": 0, "filas_detalle": 0}

    creds = _obtener_creds_validas()

    with _drive_lock:
        drive = build("drive", "v3", credentials=creds)
        meta = drive.files().get(
            fileId=file_id,
            fields="id,name,mimeType,capabilities(canEdit)",
            supportsAllDrives=True,
        ).execute()

        if not meta.get("capabilities", {}).get("canEdit", False):
            raise PermissionError("Tu cuenta no tiene permiso de Editor en ese archivo de Drive.")

        mime = meta.get("mimeType", "")
        if mime == GOOGLE_SHEET_MIME:
            return _sincronizar_google_sheet_nativo(creds, file_id, numero_target, valores_por_campo)

        # Archivo .xlsx alojado en Drive: descargar, actualizar celdas y subir nueva revisión
        req = drive.files().get_media(fileId=file_id, supportsAllDrives=True)
        buf_in = io.BytesIO()
        downloader = MediaIoBaseDownload(buf_in, req)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        buf_in.seek(0)

        wb = openpyxl.load_workbook(buf_in)
        hoja_ordenes, hoja_detalle = _detectar_hojas(wb.sheetnames)

        filas_ordenes = (
            _actualizar_hoja_openpyxl(wb[hoja_ordenes], numero_target, valores_por_campo)
            if hoja_ordenes else 0
        )
        filas_detalle = (
            _actualizar_hoja_openpyxl(wb[hoja_detalle], numero_target, valores_por_campo)
            if hoja_detalle else 0
        )

        if filas_ordenes == 0 and filas_detalle == 0:
            return {"ok": True, "filas_ordenes": 0, "filas_detalle": 0}

        buf_out = io.BytesIO()
        wb.save(buf_out)
        buf_out.seek(0)

        media = MediaIoBaseUpload(buf_out, mimetype=XLSX_MIME, resumable=False)
        drive.files().update(
            fileId=file_id,
            media_body=media,
            supportsAllDrives=True,
        ).execute()

        return {
            "ok": True,
            "filas_ordenes": filas_ordenes,
            "filas_detalle": filas_detalle,
            "archivo": meta.get("name"),
        }
