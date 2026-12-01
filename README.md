# Revisor Ortográfico de Piezas Gráficas (EP3)

Sistema en contenedores Docker para revisar ortografía en afiches y banners antes de publicarlos (`APROBAR`, `CORREGIR`, `REVISION_MANUAL`), con API REST segura (`FastAPI`), gateway TLS (`nginx`), modelo OCR + corrector (`Tesseract 5` + `pyspellchecker`) y dashboard en `Streamlit`.

## Levantar el sistema en 3 pasos

1. **Configurar variables de entorno (sin subir claves a Git):**
   ```powershell
   Copy-Item .env.example .env
   # Edita .env y define una clave propia en API_KEY
   ```

2. **Construir y levantar todos los servicios:**
   ```powershell
   docker compose up -d --build
   ```

3. **Verificar que todo está operativo:**
   * **Dashboard:** http://localhost:8501
   * **API (HTTPS):** https://localhost:8443/salud
   * **Swagger UI:** https://localhost:8443/docs

## Verificación, pruebas y carga

* **Contrato de la API:**
  ```powershell
  python verificar_contrato.py --url https://localhost:8443 --clave TU_CLAVE --limite 60
  ```
* **Pruebas automatizadas (`pytest`, 25 casos con OCR real en contenedor):**
  ```powershell
  docker run --rm -v "${PWD}/app:/opt/program/app" -v "${PWD}/datos:/opt/program/datos" -v "${PWD}/modelo:/opt/program/modelo" -v "${PWD}/pruebas:/opt/program/pruebas" revisor-ortografico-starter-modelo sh -c "pip install -q pytest httpx requests && pytest pruebas -v"
  ```
* **Prueba de carga (`Locust`) y escalado:**
  ```powershell
  docker compose up -d --scale modelo=2 --scale api=2
  $env:API_KEY="TU_CLAVE"
  locust -f pruebas/locustfile.py --host https://localhost:8443 --headless -u 12 -r 4 -t 25s --csv resultados/carga_2_2
  ```
