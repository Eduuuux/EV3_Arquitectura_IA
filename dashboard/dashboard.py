"""
Dashboard en Streamlit para la Direccion de Comunicaciones (Hito 4).

Consume exclusivamente la API REST intermedia (nunca el modelo directo).
Variables de entorno:
  API_URL   URL interna de la API (por defecto http://api:8000)
  API_KEY   Clave X-API-Key (opcional si se ingresa en la barra lateral)
"""
from __future__ import annotations

import io
import os

import pandas as pd
import requests
import streamlit as st
from PIL import Image, ImageDraw, ImageOps

API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
API_KEY_ENV = os.getenv("API_KEY", "")

SEMAFORO = {
    "APROBAR": ("success", "🟢 APROBAR — Se puede publicar"),
    "REVISION_MANUAL": ("warning", "🟡 REVISIÓN MANUAL — No se leyó con seguridad"),
    "CORREGIR": ("error", "🔴 CORREGIR — Se encontraron faltas de ortografía"),
}


def dibujar_cajas(imagen_bytes: bytes, faltas: list[dict], dudosas: list[dict]) -> Image.Image:
    """Dibuja recuadros sobre las palabras marcadas usando las coordenadas de 'caja'."""
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(imagen_bytes))).convert("RGB")
    draw = ImageDraw.Draw(img)

    for f in faltas:
        c = f["caja"]
        x0, y0 = c["x"], c["y"]
        x1, y1 = x0 + c["ancho"], y0 + c["alto"]
        draw.rectangle([x0, y0, x1, y1], outline="#dc2626", width=3)
        sug = f.get("sugerencias") or []
        etiqueta = f"{f['palabra']} -> {sug[0]}" if sug else f["palabra"]
        draw.text((x0, max(0, y0 - 14)), etiqueta, fill="#dc2626")

    for d in dudosas:
        c = d["caja"]
        x0, y0 = c["x"], c["y"]
        x1, y1 = x0 + c["ancho"], y0 + c["alto"]
        draw.rectangle([x0, y0, x1, y1], outline="#d97706", width=3)
        draw.text((x0, max(0, y0 - 14)), f"{d['palabra']} (?)", fill="#d97706")

    return img


st.set_page_config(page_title="Revisor Ortográfico de Piezas Gráficas", layout="wide")
st.title("Revisor Ortográfico de Afiches y Banners")
st.caption("Dirección de Comunicaciones · Consume la API REST segura (nunca directo al modelo)")

with st.sidebar:
    st.header("Conexión a la API")
    api_url = st.text_input("URL de la API", value=API_URL)
    api_key = st.text_input("Clave X-API-Key", value=API_KEY_ENV, type="password")
    st.markdown(
        "**Semáforo de decisión**\n"
        "- 🟢 **APROBAR**: sin faltas detectadas.\n"
        "- 🟡 **REVISIÓN MANUAL**: texto ambiguo o baja confianza OCR.\n"
        "- 🔴 **CORREGIR**: faltas de ortografía encontradas."
    )

cabeceras = {"X-API-Key": api_key} if api_key else {}

archivo = st.file_uploader("Sube un afiche o banner (PNG o JPEG, máx. 5 MB)", type=["png", "jpg", "jpeg"])

if archivo is not None:
    datos_img = archivo.getvalue()
    if st.button("Revisar pieza gráfica", type="primary"):
        if not api_key:
            st.error("Ingresa la clave X-API-Key en la barra lateral o configúrala en .env.")
            st.stop()
        mime = archivo.type or "image/png"
        try:
            resp = requests.post(
                f"{api_url.rstrip('/')}/v1/revisiones",
                files={"archivo": (archivo.name, datos_img, mime)},
                headers=cabeceras,
                timeout=60,
                verify=False,
            )
        except requests.RequestException as exc:
            st.error(f"No se pudo conectar a la API: {exc}")
            st.stop()

        if resp.status_code != 200:
            try:
                detalle = resp.json().get("detail", resp.text)
            except ValueError:
                detalle = resp.text
            st.error(f"Error {resp.status_code}: {detalle}")
            st.stop()

        res = resp.json()
        nivel, titulo = SEMAFORO.get(res["decision"], ("info", res["decision"]))
        getattr(st, nivel)(f"### {titulo}\n{res['motivo_decision']}")

        resumen = res.get("resumen", {})
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Palabras revisadas", resumen.get("palabras_revisadas", 0))
        c2.metric("Faltas detectadas", resumen.get("faltas", 0))
        c3.metric("Palabras dudosas", resumen.get("dudosas", 0))
        c4.metric("Latencia API (ms)", res.get("latencia_ms", 0))

        faltas = res.get("faltas", [])
        dudosas = res.get("dudosas", [])

        col_img, col_det = st.columns([1.2, 1])
        with col_img:
            st.subheader("Imagen analizada")
            anotada = dibujar_cajas(datos_img, faltas, dudosas)
            st.image(anotada, width="stretch")

        with col_det:
            st.subheader("Explicación por palabra")
            filas = []
            for f in faltas:
                filas.append({
                    "Estado": "🔴 Falta",
                    "Palabra": f["palabra"],
                    "Sugerencia": ", ".join(f.get("sugerencias") or []) or "—",
                    "Tipo": f.get("tipo", "—"),
                    "Conf. OCR": f.get("confianza_ocr", "—"),
                    "Motivo": f["motivo"],
                })
            for d in dudosas:
                filas.append({
                    "Estado": "🟡 Dudosa",
                    "Palabra": d["palabra"],
                    "Sugerencia": "Revisión visual",
                    "Tipo": "baja_confianza",
                    "Conf. OCR": d.get("confianza_ocr", "—"),
                    "Motivo": d["motivo"],
                })
            if filas:
                st.dataframe(pd.DataFrame(filas), width="stretch", hide_index=True)
            else:
                st.info("No se marcaron faltas ni palabras dudosas.")

        with st.expander("Texto completo detectado por OCR"):
            st.write(res.get("texto_detectado", ""))

st.divider()
st.subheader("Historial reciente de revisiones")
if api_key:
    try:
        hist_resp = requests.get(f"{api_url.rstrip('/')}/v1/revisiones", headers=cabeceras, timeout=5, verify=False)
        if hist_resp.status_code == 200 and hist_resp.json():
            st.dataframe(pd.DataFrame(hist_resp.json()), width="stretch", hide_index=True)
        elif hist_resp.status_code == 200:
            st.info("Aún no hay revisiones registradas en esta instancia de la API.")
        else:
            st.warning(f"No se pudo cargar el historial (HTTP {hist_resp.status_code}).")
    except requests.RequestException:
        st.info("Historial no disponible en este momento.")
else:
    st.info("Ingresa una clave X-API-Key para consultar el historial.")
