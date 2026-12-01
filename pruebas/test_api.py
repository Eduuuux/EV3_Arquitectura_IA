"""
Pruebas automatizadas de la API REST y casos extremos (Hito 6).

Cubren los casos exigidos en el enunciado:
  - imagen con falta (CORREGIR), sin falta (APROBAR), tilde omitida y borrosa (REVISION_MANUAL)
  - validaciones de seguridad y formato: sin clave (401), clave mala (401), tipo no soportado (415),
    archivo invalido (400), sin archivo (422), imagen > 5 MB (413), rate limit (429), modelo caido (502)
  - rutas publicas (/salud, /openapi.json, /docs), historial (/v1/revisiones) y metricas (/v1/metricas)
"""
from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFilter

from app.api import BackendLocal, crear_app

CLAVE_TEST = "clave-pruebas-automatizadas-ep3"
RAIZ = Path(__file__).resolve().parent.parent


class BackendFalla:
    nombre = "simulado_caido"

    def revisar(self, _datos: bytes, _content_type: str) -> dict:
        raise ConnectionError("Contenedor del modelo no disponible")


@pytest.fixture(scope="module")
def cliente():
    app = crear_app(BackendLocal(), api_key=CLAVE_TEST, limite_por_minuto=40, max_mb=5)
    return TestClient(app)


@pytest.fixture()
def cliente_limite_bajo():
    app = crear_app(BackendLocal(), api_key=CLAVE_TEST, limite_por_minuto=3, max_mb=5)
    return TestClient(app)


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_salud_publica_sin_clave(cliente):
    r = cliente.get("/salud")
    assert r.status_code == 200
    assert r.json()["estado"] == "ok"


def test_swagger_y_openapi_publicos(cliente):
    assert cliente.get("/openapi.json").status_code == 200
    assert cliente.get("/docs").status_code == 200


def test_sin_clave_responde_401(cliente, img_limpia):
    r = cliente.post("/v1/revisiones", files={"archivo": ("a.png", img_limpia.read_bytes(), "image/png")})
    assert r.status_code == 401


def test_clave_incorrecta_responde_401(cliente, img_limpia):
    r = cliente.post(
        "/v1/revisiones",
        headers={"X-API-Key": "clave-invalida"},
        files={"archivo": ("a.png", img_limpia.read_bytes(), "image/png")},
    )
    assert r.status_code == 401


def test_tipo_archivo_no_soportado_415(cliente):
    r = cliente.post(
        "/v1/revisiones",
        headers={"X-API-Key": CLAVE_TEST},
        files={"archivo": ("nota.txt", b"hola mundo", "text/plain")},
    )
    assert r.status_code == 415


def test_archivo_invalido_400(cliente):
    r = cliente.post(
        "/v1/revisiones",
        headers={"X-API-Key": CLAVE_TEST},
        files={"archivo": ("roto.png", b"esto no es una imagen valida", "image/png")},
    )
    assert r.status_code == 400


def test_sin_archivo_422(cliente):
    r = cliente.post("/v1/revisiones", headers={"X-API-Key": CLAVE_TEST})
    assert r.status_code == 422


def test_imagen_muy_grande_413(cliente):
    grande = b"\x89PNG" + b"0" * (5 * 1024 * 1024 + 1024)
    r = cliente.post(
        "/v1/revisiones",
        headers={"X-API-Key": CLAVE_TEST},
        files={"archivo": ("gigante.png", grande, "image/png")},
    )
    assert r.status_code == 413


def test_imagen_con_falta_corregir(cliente, img_con_falta):
    ruta, _ = img_con_falta
    r = cliente.post(
        "/v1/revisiones",
        headers={"X-API-Key": CLAVE_TEST},
        files={"archivo": (ruta.name, ruta.read_bytes(), "image/png")},
    )
    assert r.status_code == 200
    j = r.json()
    assert j["decision"] == "CORREGIR"
    assert j["resumen"]["faltas"] >= 1
    assert "id" in j and "latencia_ms" in j
    assert all(k in j["faltas"][0] for k in ("palabra", "sugerencias", "motivo", "caja"))


def test_imagen_sin_falta_aprobar(cliente, img_limpia):
    r = cliente.post(
        "/v1/revisiones",
        headers={"X-API-Key": CLAVE_TEST},
        files={"archivo": (img_limpia.name, img_limpia.read_bytes(), "image/png")},
    )
    assert r.status_code == 200
    j = r.json()
    assert j["decision"] == "APROBAR"
    assert j["faltas"] == []


def test_tilde_omitida_en_imagen(cliente, etiquetas):
    fila_tilde = next((e for e in etiquetas if "tilde" in e.get("tipos", "")), None)
    assert fila_tilde is not None, "Se esperaba al menos una imagen con falta de tilde en etiquetas.csv"
    ruta = RAIZ / "datos" / "imagenes" / fila_tilde["archivo"]
    r = cliente.post(
        "/v1/revisiones",
        headers={"X-API-Key": CLAVE_TEST},
        files={"archivo": (ruta.name, ruta.read_bytes(), "image/png")},
    )
    assert r.status_code == 200
    j = r.json()
    assert j["decision"] == "CORREGIR"
    assert any(f["tipo"] == "tilde" for f in j["faltas"])


def test_imagen_borrosa_revision_manual(cliente):
    img = Image.new("RGB", (600, 200), "white")
    draw = ImageDraw.Draw(img)
    draw.text((40, 80), "Texto muy borroso", fill=(180, 180, 180))
    borrosa = img.filter(ImageFilter.GaussianBlur(radius=9))
    r = cliente.post(
        "/v1/revisiones",
        headers={"X-API-Key": CLAVE_TEST},
        files={"archivo": ("borrosa.png", _png_bytes(borrosa), "image/png")},
    )
    assert r.status_code == 200
    assert r.json()["decision"] == "REVISION_MANUAL"


def test_limite_excedido_429(cliente_limite_bajo):
    cab = {"X-API-Key": CLAVE_TEST}
    codigos = [cliente_limite_bajo.get("/v1/revisiones", headers=cab).status_code for _ in range(5)]
    assert codigos[:3] == [200, 200, 200]
    assert 429 in codigos[3:]


def test_historial_y_metricas(cliente):
    cab = {"X-API-Key": CLAVE_TEST}
    hist = cliente.get("/v1/revisiones", headers=cab)
    assert hist.status_code == 200
    datos = hist.json()
    assert isinstance(datos, list) and len(datos) >= 2
    assert all("id" in item and "decision" in item for item in datos)

    met = cliente.get("/v1/metricas", headers=cab)
    assert met.status_code == 200
    m = met.json()
    assert m["solicitudes_ok"] >= 2
    assert m["errores_4xx"] >= 1
    assert set(m["latencia_ms"]) == {"p50", "p95", "p99"}


def test_modelo_caido_responde_502(img_limpia):
    app = crear_app(BackendFalla(), api_key=CLAVE_TEST, limite_por_minuto=20)
    c = TestClient(app)
    r = c.post(
        "/v1/revisiones",
        headers={"X-API-Key": CLAVE_TEST},
        files={"archivo": ("a.png", img_limpia.read_bytes(), "image/png")},
    )
    assert r.status_code == 502
