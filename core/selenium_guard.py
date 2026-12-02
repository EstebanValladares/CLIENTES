"""
Guardia centralizado de Selenium para ejecución estable en servidor.
- Modo invisible (--headless=new) configurable vía SELENIUM_HEADLESS=true
- Soporte opcional para Docker Selenium Grid/noVNC vía SELENIUM_REMOTE_URL
- Lock global (1 bot de Chrome a la vez) para evitar picos de RAM
- Captura de pantalla automática en errores para diagnóstico sin pantalla
"""

import os
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ERRORES_DIR = os.path.join(BASE_DIR, "data", "errores_selenium")

_SELENIUM_LOCK = threading.Lock()
_ESTADO_LOCK = threading.Lock()
_BOT_ACTUAL: Optional[str] = None
_INICIADO_EN: Optional[float] = None


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name, "").strip().lower()
    if not val:
        return default
    return val in ("1", "true", "yes", "si", "on")


def es_headless(forzar_headless: Optional[bool] = None) -> bool:
    if forzar_headless is not None:
        return bool(forzar_headless)
    return _env_bool("SELENIUM_HEADLESS", default=False)


def aplicar_opciones_servidor(opciones: Any, forzar_headless: Optional[bool] = None) -> Any:
    """Agrega banderas de estabilidad, bajo consumo de RAM y modo invisible si aplica."""
    args_existentes = set(getattr(opciones, "arguments", []) or [])
    base_args = [
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-gpu",
        "--disable-extensions",
        "--disable-notifications",
        "--log-level=3",
        "--window-size=1366,768",
    ]
    for arg in base_args:
        if arg not in args_existentes:
            opciones.add_argument(arg)

    if es_headless(forzar_headless) and "--headless=new" not in args_existentes:
        opciones.add_argument("--headless=new")

    if _env_bool("SELENIUM_DISABLE_IMAGES", default=False):
        flag_img = "--blink-settings=imagesEnabled=false"
        if flag_img not in args_existentes:
            opciones.add_argument(flag_img)

    return opciones


def crear_driver_remoto_si_aplica(opciones: Any):
    """Si SELENIUM_REMOTE_URL está definido (ej. Docker + noVNC), conecta por WebDriver Remote."""
    remote_url = os.getenv("SELENIUM_REMOTE_URL", "").strip()
    if not remote_url:
        return None
    from selenium import webdriver
    return webdriver.Remote(command_executor=remote_url, options=opciones)


def estado_cola_selenium() -> Dict[str, Any]:
    with _ESTADO_LOCK:
        return {
            "ocupado": _BOT_ACTUAL is not None,
            "bot_actual": _BOT_ACTUAL,
            "segundos_transcurridos": round(time.time() - _INICIADO_EN, 1) if _INICIADO_EN else 0,
        }


@contextmanager
def turno_selenium(nombre_bot: str, timeout_espera: float = 180.0):
    """
    Asegura que solo 1 bot de Selenium use Chrome a la vez en el servidor.
    Si otro bot está corriendo, espera hasta `timeout_espera` segundos.
    """
    global _BOT_ACTUAL, _INICIADO_EN
    adquirido = _SELENIUM_LOCK.acquire(timeout=timeout_espera)
    if not adquirido:
        actual = estado_cola_selenium().get("bot_actual") or "otro proceso"
        raise RuntimeError(
            f"El navegador del servidor está ocupado con '{actual}'. Intenta de nuevo en unos segundos."
        )
    with _ESTADO_LOCK:
        _BOT_ACTUAL = nombre_bot
        _INICIADO_EN = time.time()
    try:
        yield
    finally:
        with _ESTADO_LOCK:
            _BOT_ACTUAL = None
            _INICIADO_EN = None
        _SELENIUM_LOCK.release()


def capturar_error_selenium(driver: Any, nombre_bot: str, error: Optional[Exception] = None) -> Optional[str]:
    """Toma captura de pantalla automática cuando un bot falla en segundo plano."""
    if driver is None:
        return None
    try:
        os.makedirs(ERRORES_DIR, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        limpio = "".join(c if c.isalnum() or c in "-_" else "_" for c in nombre_bot)
        ruta = os.path.join(ERRORES_DIR, f"{limpio}_{ts}.png")
        driver.save_screenshot(ruta)
        return ruta
    except Exception:
        return None
