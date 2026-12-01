"""
API REST intermedia del sistema de revision ortografica (Hito 2).

Expone rutas publicas (/salud, /docs, /openapi.json) y rutas protegidas con
clave X-API-Key (/v1/revisiones, /v1/metricas), validacion de archivos,
limitacion de tasa por minuto (rate limiting), historial y metricas p50/p95/p99.

Variables de entorno:
  API_KEY             Clave requerida en X-API-Key (obligatoria, no va en el codigo).
  BACKEND             "http" (por defecto, llama al contenedor del modelo) o "local".
  MODELO_URL          URL base del servidor del modelo (ej. http://modelo:8080).
  LIMITE_POR_MINUTO   Solicitudes maximas por minuto por clave (por defecto 60).
  MAX_MB              Tamano maximo de imagen en MB (por defecto 5).
"""
from __future__ import annotations

import io
import os
import secrets
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone

import requests
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from PIL import Image, UnidentifiedImageError

TIPOS_PERMITIDOS = {"image/png", "image/jpeg"}


class BackendLocal:
    """Ejecuta el modelo en el mismo proceso (util para pruebas unitarias o desarrollo sin contenedor)."""

    nombre = "local"

    def __init__(self):
        from app.modelo import RevisorOrtografico

        self.modelo = RevisorOrtografico.cargar()

    def revisar(self, datos: bytes, content_type: str) -> dict:
        return self.modelo.revisar(datos)


class BackendHttp:
    """Envia la imagen al contenedor del modelo mediante el contrato SageMaker (/invocations)."""

    nombre = "http"

    def __init__(self, url: str, timeout: int = 30):
        self.url = url.rstrip("/")
        self.timeout = timeout

    def revisar(self, datos: bytes, content_type: str) -> dict:
        resp = requests.post(
            f"{self.url}/invocations",
            data=datos,
            headers={"Content-Type": content_type, "Connection": "close"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()


def calcular_percentil(valores: list[float], p: float) -> float:
    """Calcula el percentil p (0-100) sobre una lista de latencias en milisegundos."""
    if not valores:
        return 0.0
    ordenados = sorted(valores)
    indice = min(len(ordenados) - 1, int(round(p / 100 * (len(ordenados) - 1))))
    return round(ordenados[indice], 1)


def _normalizar_tipo(content_type: str | None) -> str:
    tipo = (content_type or "").split(";")[0].strip().lower()
    if tipo == "image/jpg":
        return "image/jpeg"
    return tipo


def _validar_imagen(datos: bytes) -> None:
    """Verifica que los bytes correspondan realmente a una imagen PNG o JPEG valida."""
    try:
        with Image.open(io.BytesIO(datos)) as img:
            img.verify()
            formato = (img.format or "").upper()
        if formato not in ("PNG", "JPEG"):
            raise ValueError(f"Formato no permitido: {formato}")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(400, "El archivo no es una imagen PNG o JPEG valida.") from exc


def crear_app(backend, api_key: str, limite_por_minuto: int = 60, max_mb: int = 5) -> FastAPI:
    """Construye la aplicacion FastAPI con seguridad, validaciones, historial y metricas."""
    if not api_key:
        raise RuntimeError("Falta configurar la variable de entorno API_KEY.")

    max_bytes = max_mb * 1024 * 1024
    app = FastAPI(
        title="API de Revision Ortografica",
        version="1.0.0",
        description="API REST segura para revisar ortografia en afiches y banners antes de publicarlos.",
    )

    estado = {
        "ok": 0,
        "e4": 0,
        "e5": 0,
        "lat": deque(maxlen=2000),
        "hist": deque(maxlen=200),
        "ventanas": defaultdict(deque),
    }

    @app.exception_handler(HTTPException)
    async def manejar_http_exception(_request: Request, exc: HTTPException):
        if 400 <= exc.status_code < 500:
            estado["e4"] += 1
        elif exc.status_code >= 500:
            estado["e5"] += 1
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def manejar_validacion(_request: Request, exc: RequestValidationError):
        estado["e4"] += 1
        return JSONResponse({"detail": exc.errors()}, status_code=422)

    def autenticar(request: Request) -> None:
        clave = request.headers.get("x-api-key", "")
        if not clave or not secrets.compare_digest(clave.encode("utf-8"), api_key.encode("utf-8")):
            raise HTTPException(401, "Falta el encabezado X-API-Key o la clave es incorrecta.")

        ventana = estado["ventanas"][clave]
        ahora = time.time()
        while ventana and ahora - ventana[0] > 60:
            ventana.popleft()
        if len(ventana) >= limite_por_minuto:
            raise HTTPException(429, "Demasiadas solicitudes por minuto.", headers={"Retry-After": "60"})
        ventana.append(ahora)

    @app.get("/salud", tags=["operacion"], summary="Estado de salud de la API")
    def salud():
        return {"estado": "ok", "backend": backend.nombre}

    @app.post(
        "/v1/revisiones",
        tags=["revisiones"],
        summary="Revisar ortografia de una imagen",
        dependencies=[Depends(autenticar)],
    )
    async def crear_revision(
        request: Request,
        archivo: UploadFile = File(..., description="Imagen PNG o JPEG de hasta 5 MB"),
    ):
        tipo = _normalizar_tipo(archivo.content_type)
        if tipo not in TIPOS_PERMITIDOS:
            raise HTTPException(415, f"Tipo de archivo no soportado: {tipo or 'desconocido'}. Usa PNG o JPEG.")

        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > max_bytes + 4096:
            raise HTTPException(413, f"La imagen supera el tamano maximo de {max_mb} MB.")

        datos = await archivo.read(max_bytes + 1)
        if len(datos) > max_bytes:
            raise HTTPException(413, f"La imagen supera el tamano maximo de {max_mb} MB.")

        _validar_imagen(datos)

        t0 = time.perf_counter()
        try:
            resultado = await run_in_threadpool(backend.revisar, datos, tipo)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"El modelo no respondio: {type(exc).__name__}") from exc

        latencia_ms = round((time.perf_counter() - t0) * 1000, 1)
        estado["lat"].append(latencia_ms)
        estado["ok"] += 1

        respuesta = {
            "id": uuid.uuid4().hex[:12],
            "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "archivo": archivo.filename or "imagen",
            "latencia_ms": latencia_ms,
            **resultado,
        }
        estado["hist"].appendleft(
            {
                "id": respuesta["id"],
                "fecha": respuesta["fecha"],
                "archivo": respuesta["archivo"],
                "decision": respuesta.get("decision"),
                "motivo_decision": respuesta.get("motivo_decision"),
                "resumen": respuesta.get("resumen"),
                "latencia_ms": latencia_ms,
            }
        )
        return respuesta

    @app.get(
        "/v1/revisiones",
        tags=["revisiones"],
        summary="Historial reciente de revisiones",
        dependencies=[Depends(autenticar)],
    )
    def listar_revisiones(limite: int = 20):
        tope = max(1, min(limite, 200))
        return list(estado["hist"])[:tope]

    @app.get(
        "/v1/metricas",
        tags=["operacion"],
        summary="Metricas operativas y percentiles de latencia",
        dependencies=[Depends(autenticar)],
    )
    def obtener_metricas():
        latencias = list(estado["lat"])
        total = estado["ok"] + estado["e4"] + estado["e5"]
        return {
            "solicitudes_ok": estado["ok"],
            "errores_4xx": estado["e4"],
            "errores_5xx": estado["e5"],
            "tasa_error": round((estado["e4"] + estado["e5"]) / total, 4) if total else 0.0,
            "latencia_ms": {
                "p50": calcular_percentil(latencias, 50),
                "p95": calcular_percentil(latencias, 95),
                "p99": calcular_percentil(latencias, 99),
            },
        }

    return app


def crear_app_desde_entorno() -> FastAPI:
    """Fabrica de aplicacion usada por Uvicorn/Docker leyendo variables de entorno."""
    modo = os.getenv("BACKEND", "http").strip().lower()
    backend = BackendHttp(os.environ["MODELO_URL"]) if modo == "http" else BackendLocal()
    return crear_app(
        backend=backend,
        api_key=os.environ["API_KEY"],
        limite_por_minuto=int(os.getenv("LIMITE_POR_MINUTO", "60")),
        max_mb=int(os.getenv("MAX_MB", "5")),
    )
