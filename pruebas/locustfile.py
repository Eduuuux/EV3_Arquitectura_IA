"""
Prueba de carga con Locust (Hito 5).

Uso:
  $env:API_KEY = "tu-clave"
  locust -f pruebas/locustfile.py --host https://localhost:8443 --headless -u 12 -r 3 -t 30s --csv resultados/carga_1_1
"""
from __future__ import annotations

import os
import random
from pathlib import Path

from locust import HttpUser, between, task
import urllib3

urllib3.disable_warnings()

API_KEY = os.environ.get("API_KEY", "")
if not API_KEY:
    raise RuntimeError("Define la variable de entorno API_KEY antes de ejecutar Locust.")

CABECERAS = {"X-API-Key": API_KEY}
RAIZ = Path(__file__).resolve().parent.parent
IMAGENES = [
    (p.name, p.read_bytes())
    for p in sorted((RAIZ / "datos" / "imagenes").glob("*.png"))[:20]
]
if not IMAGENES:
    raise RuntimeError("No se encontraron imagenes en datos/imagenes para la prueba de carga.")


class UsuarioComunicaciones(HttpUser):
    wait_time = between(0.2, 0.8)

    def on_start(self):
        # Certificado TLS autofirmado del gateway local
        self.client.verify = False

    @task(8)
    def revisar_afiche(self):
        nombre, contenido = random.choice(IMAGENES)
        self.client.post(
            "/v1/revisiones",
            files={"archivo": (nombre, contenido, "image/png")},
            headers=CABECERAS,
            name="POST /v1/revisiones",
        )

    @task(1)
    def consultar_salud(self):
        self.client.get("/salud", name="GET /salud")
