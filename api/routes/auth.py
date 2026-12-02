"""
Rutas de autenticación y gestión de accesos para DASHBOARD_EK10.
"""

from typing import Optional
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from core.auth_service import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    actualizar_usuario_acceso,
    autenticar_usuario,
    crear_token_sesion,
    crear_usuario_acceso,
    eliminar_usuario_acceso,
    listar_usuarios_acceso,
    verificar_token_sesion,
)

router = APIRouter(prefix="/api/auth", tags=["Autenticación"])


class LoginPayload(BaseModel):
    username: str
    password: str


class CrearUsuarioAccesoPayload(BaseModel):
    username: str
    nombre: str = ""
    password: str
    rol: str = "cliente"


class ActualizarUsuarioAccesoPayload(BaseModel):
    nombre: Optional[str] = None
    password: Optional[str] = None
    rol: Optional[str] = None
    activo: Optional[bool] = None


def _require_master(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if not user:
        token = request.cookies.get(SESSION_COOKIE_NAME)
        user = verificar_token_sesion(token)
    if not user:
        raise HTTPException(status_code=401, detail="Sesión no iniciada.")
    if user.get("rol") != "master":
        raise HTTPException(status_code=403, detail="Solo el usuario Master puede administrar accesos.")
    return user


@router.post("/login")
def login(payload: LoginPayload, response: Response):
    user = autenticar_usuario(payload.username, payload.password)
    if not user:
        raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos.")

    token = crear_token_sesion(user)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return {"ok": True, "user": user}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request):
    token = request.cookies.get(SESSION_COOKIE_NAME)
    user = verificar_token_sesion(token)
    if not user:
        raise HTTPException(status_code=401, detail="No autenticado.")
    return {"ok": True, "user": user}


@router.get("/usuarios")
def listar_usuarios(request: Request):
    _require_master(request)
    return {"ok": True, "usuarios": listar_usuarios_acceso()}


@router.post("/usuarios")
def crear_usuario(payload: CrearUsuarioAccesoPayload, request: Request):
    _require_master(request)
    try:
        nuevo = crear_usuario_acceso(
            username=payload.username,
            nombre=payload.nombre,
            password=payload.password,
            rol=payload.rol,
        )
        return {"ok": True, "usuario": nuevo}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.patch("/usuarios/{user_id}")
def actualizar_usuario(user_id: int, payload: ActualizarUsuarioAccesoPayload, request: Request):
    _require_master(request)
    try:
        actualizado = actualizar_usuario_acceso(
            user_id=user_id,
            nombre=payload.nombre,
            password=payload.password,
            rol=payload.rol,
            activo=1 if payload.activo else (0 if payload.activo is False else None),
        )
        return {"ok": True, "usuario": actualizado}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/usuarios/{user_id}")
def eliminar_usuario(user_id: int, request: Request):
    current = _require_master(request)
    try:
        eliminar_usuario_acceso(user_id=user_id, current_user_id=current["id"])
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
