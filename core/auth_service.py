"""
Servicio de autenticación y control de acceso por roles para DASHBOARD_EK10.
Roles soportados:
  - 'master': Acceso total, incluye tarjetas de Torre de Control y gestión de accesos.
  - 'cliente': Acceso operativo estándar (sin tarjetas de Torre de Control ni acciones de Master).
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from typing import Dict, List, Optional

from core.firebase_client import FirebaseClient, _sanitizar_doc_id

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "auth_dashboard.db")
SECRET_PATH = os.path.join(DATA_DIR, ".auth_secret")

FIRESTORE_COLLECTION = "login"
DEFAULT_LOGIN_PASSWORD = os.getenv("DASHBOARD_DEFAULT_PASS", "Velas2026!")
SESSION_COOKIE_NAME = "dashboard_session"
SESSION_TTL_SECONDS = 60 * 60 * 12  # 12 horas
_sync_lock = threading.Lock()
_ultimo_sync_firestore = 0.0


def _obtener_secret() -> bytes:
    env_secret = os.getenv("DASHBOARD_AUTH_SECRET", "").strip()
    if env_secret:
        return env_secret.encode("utf-8")

    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(SECRET_PATH):
        try:
            with open(SECRET_PATH, "r", encoding="utf-8") as f:
                val = f.read().strip()
            if val:
                return val.encode("utf-8")
        except Exception:
            pass

    nuevo = secrets.token_hex(32)
    with open(SECRET_PATH, "w", encoding="utf-8") as f:
        f.write(nuevo)
    return nuevo.encode("utf-8")


def _get_conn() -> sqlite3.Connection:
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _hash_password(password: str, salt: Optional[str] = None) -> str:
    if not salt:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        alg, salt, hex_digest = stored_hash.split("$", 2)
        if alg != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return hmac.compare_digest(dk.hex(), hex_digest)
    except Exception:
        return False


def _guardar_en_firestore(doc_data: Dict) -> None:
    """Guarda o actualiza un usuario en la colección 'login' de Firestore."""
    db = FirebaseClient.get_db()
    if db is None:
        return
    try:
        doc_id = _sanitizar_doc_id(doc_data["username"])
        db.collection(FIRESTORE_COLLECTION).document(doc_id).set(doc_data, merge=True)
    except Exception as e:
        print(f"[AuthService] Aviso guardando en Firestore '{FIRESTORE_COLLECTION}': {e}")


def _eliminar_en_firestore(username: str) -> None:
    """Elimina un usuario de la colección 'login' de Firestore."""
    db = FirebaseClient.get_db()
    if db is None:
        return
    try:
        doc_id = _sanitizar_doc_id(username)
        db.collection(FIRESTORE_COLLECTION).document(doc_id).delete()
    except Exception as e:
        print(f"[AuthService] Aviso eliminando en Firestore '{FIRESTORE_COLLECTION}': {e}")


def sincronizar_login_desde_firestore(forzar: bool = False) -> None:
    """
    Sincroniza la colección 'login' de Firestore con la base local SQLite.
    Si Firestore está vacío, sube los usuarios locales iniciales a 'login'.
    """
    global _ultimo_sync_firestore
    ahora = time.time()
    if not forzar and (ahora - _ultimo_sync_firestore) < 30:
        return

    with _sync_lock:
        if not forzar and (time.time() - _ultimo_sync_firestore) < 30:
            return
        _ultimo_sync_firestore = time.time()

        db = FirebaseClient.get_db()
        if db is None:
            return

        try:
            docs = list(db.collection(FIRESTORE_COLLECTION).stream(timeout=8.0))
        except Exception as e:
            print(f"[AuthService] No se pudo leer Firestore '{FIRESTORE_COLLECTION}': {e}")
            return

        conn = _get_conn()
        try:
            if not docs:
                # Si la colección 'login' está vacía en Firestore, subir usuarios locales
                locales = conn.execute(
                    "SELECT username, nombre, password_hash, rol, activo FROM usuarios_acceso"
                ).fetchall()
                for row in locales:
                    _guardar_en_firestore({
                        "username": row["username"],
                        "nombre": row["nombre"],
                        "password_hash": row["password_hash"],
                        "rol": row["rol"],
                        "activo": bool(row["activo"]),
                        "actualizado_en": time.strftime("%Y-%m-%d %H:%M:%S"),
                    })
                return

            # Sincronizar documentos de Firestore hacia SQLite local
            for doc in docs:
                data = doc.to_dict() or {}
                uname = (data.get("username") or doc.id or "").strip().lower()
                if not uname:
                    continue
                nombre = (data.get("nombre") or uname).strip()
                rol = data.get("rol") if data.get("rol") in ("master", "cliente") else "cliente"
                activo = 1 if data.get("activo", True) else 0
                pw_hash = data.get("password_hash") or ""
                # Soporte por si alguien crea un usuario directo en consola de Firestore con campo 'password' plano
                if not pw_hash and data.get("password"):
                    pw_hash = _hash_password(str(data["password"]))

                if not pw_hash:
                    continue

                existe = conn.execute(
                    "SELECT id FROM usuarios_acceso WHERE LOWER(username) = ?", (uname,)
                ).fetchone()
                if existe:
                    conn.execute(
                        """
                        UPDATE usuarios_acceso
                        SET nombre = ?, password_hash = ?, rol = ?, activo = ?
                        WHERE id = ?
                        """,
                        (nombre, pw_hash, rol, activo, existe["id"]),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO usuarios_acceso (username, nombre, password_hash, rol, activo)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (uname, nombre, pw_hash, rol, activo),
                    )
            conn.commit()
        finally:
            conn.close()


def init_auth_db() -> None:
    """Inicializa la tabla local y sincroniza con la colección 'login' de Firestore."""
    conn = _get_conn()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS usuarios_acceso (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                nombre TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                rol TEXT NOT NULL DEFAULT 'cliente' CHECK (rol IN ('master', 'cliente')),
                activo INTEGER NOT NULL DEFAULT 1,
                creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()

        cur = conn.execute("SELECT COUNT(*) AS total FROM usuarios_acceso")
        total = cur.fetchone()["total"]
        if total == 0:
            admin_user = (
                os.getenv("DASHBOARD_ADMIN_USER", "").strip()
                or os.getenv("EK10_USER", "").strip()
                or "admin"
            ).lower()
            admin_pass = (
                os.getenv("DASHBOARD_ADMIN_PASS", "").strip()
                or os.getenv("EK10_PASS", "").strip()
                or "Velas2026!"
            )
            conn.execute(
                """
                INSERT INTO usuarios_acceso (username, nombre, password_hash, rol, activo)
                VALUES (?, ?, ?, 'master', 1)
                """,
                (admin_user, "Administrador Master", _hash_password(admin_pass)),
            )
            conn.commit()
    finally:
        conn.close()

    # Sincronización en segundo plano para no bloquear si hay latencia de red
    threading.Thread(target=sincronizar_login_desde_firestore, kwargs={"forzar": False}, daemon=True).start()


def autenticar_usuario(username: str, password: str) -> Optional[Dict]:
    """
    Valida credenciales o auto-registra un usuario nuevo (rol 'cliente')
    si ingresa un nombre corto válido con la contraseña por defecto (Velas2026!).
    Registra usuario y contraseña en la colección 'login' de Firestore.
    """
    init_auth_db()
    raw_name = (username or "").strip()
    uname = raw_name.lower()
    if not uname or len(uname) < 2 or not password:
        return None

    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT id, username, nombre, password_hash, rol, activo FROM usuarios_acceso WHERE LOWER(username) = ?",
            (uname,),
        ).fetchone()

        if row:
            if not row["activo"]:
                return None
            if not _verify_password(password, row["password_hash"]):
                return None
            # Registrar/actualizar acceso en Firestore 'login'
            threading.Thread(
                target=_guardar_en_firestore,
                args=({
                    "username": row["username"],
                    "nombre": row["nombre"],
                    "password": password,
                    "password_hash": row["password_hash"],
                    "rol": row["rol"],
                    "activo": True,
                    "ultimo_acceso": time.strftime("%Y-%m-%d %H:%M:%S"),
                },),
                daemon=True,
            ).start()
            return {
                "id": row["id"],
                "username": row["username"],
                "nombre": row["nombre"],
                "rol": row["rol"],
            }

        # Usuario nuevo: permitir auto-registro con la contraseña por defecto como 'cliente'
        if password != DEFAULT_LOGIN_PASSWORD:
            return None

        nombre_visible = raw_name if any(c.isupper() for c in raw_name) else raw_name.title()
        pw_hash = _hash_password(password)
        cur = conn.execute(
            """
            INSERT INTO usuarios_acceso (username, nombre, password_hash, rol, activo)
            VALUES (?, ?, ?, 'cliente', 1)
            """,
            (uname, nombre_visible, pw_hash),
        )
        conn.commit()
        user_id = cur.lastrowid

        threading.Thread(
            target=_guardar_en_firestore,
            args=({
                "username": uname,
                "nombre": nombre_visible,
                "password": password,
                "password_hash": pw_hash,
                "rol": "cliente",
                "activo": True,
                "creado_en": time.strftime("%Y-%m-%d %H:%M:%S"),
                "ultimo_acceso": time.strftime("%Y-%m-%d %H:%M:%S"),
            },),
            daemon=True,
        ).start()

        return {
            "id": user_id,
            "username": uname,
            "nombre": nombre_visible,
            "rol": "cliente",
        }
    finally:
        conn.close()


def crear_token_sesion(user: Dict) -> str:
    """Genera un token firmado con HMAC-SHA256 para guardar en cookie HttpOnly."""
    payload = {
        "id": user["id"],
        "username": user["username"],
        "nombre": user["nombre"],
        "rol": user["rol"],
        "exp": int(time.time()) + SESSION_TTL_SECONDS,
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_obtener_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verificar_token_sesion(token: Optional[str]) -> Optional[Dict]:
    """Verifica firma, expiración y estado activo del usuario en base de datos."""
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.rsplit(".", 1)
        expected = hmac.new(_obtener_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None

        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None

        init_auth_db()
        conn = _get_conn()
        try:
            row = conn.execute(
                "SELECT id, username, nombre, rol, activo FROM usuarios_acceso WHERE id = ?",
                (payload.get("id"),),
            ).fetchone()
            if not row or not row["activo"]:
                return None
            return {
                "id": row["id"],
                "username": row["username"],
                "nombre": row["nombre"],
                "rol": row["rol"],
            }
        finally:
            conn.close()
    except Exception:
        return None


def listar_usuarios_acceso() -> List[Dict]:
    init_auth_db()
    conn = _get_conn()
    try:
        rows = conn.execute(
            "SELECT id, username, nombre, rol, activo, creado_en FROM usuarios_acceso ORDER BY rol DESC, id ASC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def crear_usuario_acceso(username: str, nombre: str, password: str, rol: str = "cliente") -> Dict:
    init_auth_db()
    uname = (username or "").strip().lower()
    nom = (nombre or "").strip() or uname
    rol_clean = "master" if rol == "master" else "cliente"
    if not uname or len(uname) < 3:
        raise ValueError("El usuario debe tener al menos 3 caracteres.")
    if not password or len(password) < 4:
        raise ValueError("La contraseña debe tener al menos 4 caracteres.")

    conn = _get_conn()
    try:
        existe = conn.execute("SELECT id FROM usuarios_acceso WHERE LOWER(username) = ?", (uname,)).fetchone()
        if existe:
            raise ValueError(f"El usuario '{uname}' ya existe.")
        pw_hash = _hash_password(password)
        cur = conn.execute(
            """
            INSERT INTO usuarios_acceso (username, nombre, password_hash, rol, activo)
            VALUES (?, ?, ?, ?, 1)
            """,
            (uname, nom, pw_hash, rol_clean),
        )
        conn.commit()
        _guardar_en_firestore({
            "username": uname,
            "nombre": nom,
            "password_hash": pw_hash,
            "rol": rol_clean,
            "activo": True,
            "actualizado_en": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
        return {
            "id": cur.lastrowid,
            "username": uname,
            "nombre": nom,
            "rol": rol_clean,
            "activo": 1,
        }
    finally:
        conn.close()


def actualizar_usuario_acceso(
    user_id: int,
    nombre: Optional[str] = None,
    password: Optional[str] = None,
    rol: Optional[str] = None,
    activo: Optional[int] = None,
) -> Dict:
    init_auth_db()
    conn = _get_conn()
    try:
        row = conn.execute("SELECT * FROM usuarios_acceso WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise ValueError("Usuario no encontrado.")

        nuevo_nombre = nombre.strip() if nombre and nombre.strip() else row["nombre"]
        nuevo_rol = rol if rol in ("master", "cliente") else row["rol"]
        nuevo_activo = int(bool(activo)) if activo is not None else row["activo"]
        nuevo_hash = _hash_password(password) if (password and len(password) >= 4) else row["password_hash"]

        conn.execute(
            """
            UPDATE usuarios_acceso
            SET nombre = ?, rol = ?, activo = ?, password_hash = ?
            WHERE id = ?
            """,
            (nuevo_nombre, nuevo_rol, nuevo_activo, nuevo_hash, user_id),
        )
        conn.commit()
        _guardar_en_firestore({
            "username": row["username"],
            "nombre": nuevo_nombre,
            "password_hash": nuevo_hash,
            "rol": nuevo_rol,
            "activo": bool(nuevo_activo),
            "actualizado_en": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
        return {
            "id": user_id,
            "username": row["username"],
            "nombre": nuevo_nombre,
            "rol": nuevo_rol,
            "activo": nuevo_activo,
        }
    finally:
        conn.close()


def eliminar_usuario_acceso(user_id: int, current_user_id: int) -> None:
    if user_id == current_user_id:
        raise ValueError("No puedes eliminar tu propio usuario mientras estás conectado.")
    init_auth_db()
    conn = _get_conn()
    try:
        row = conn.execute("SELECT username FROM usuarios_acceso WHERE id = ?", (user_id,)).fetchone()
        conn.execute("DELETE FROM usuarios_acceso WHERE id = ?", (user_id,))
        conn.commit()
        if row:
            _eliminar_en_firestore(row["username"])
    finally:
        conn.close()
