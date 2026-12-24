#!/usr/bin/env python3
"""Genera el catálogo de fichas de ChileAtiende para la app «Trámites en tu bolsillo».

Descarga /api/fichas (paginado) y /api/servicios, limpia el HTML de los textos,
valida y escribe en la carpeta de salida:
  - catalogo.json : fichas y servicios tal como los entrega la API, con texto limpio.
  - version.json  : versión, hashes y total, para que la app decida si actualizar.
  - index.html    : página pública con la fuente y el aviso de app no oficial.

No inventa campos: cada ficha conserva las claves que trae la API. Solo se exige
«id» y «titulo», que la documentación oficial muestra en su ejemplo.

Si la descarga falla o llega incompleta, termina con error y no escribe nada:
el flujo no publica y en GitHub Pages queda la última versión válida.

Uso: CHILEATIENDE_TOKEN=... python pipeline/catalogo.py --salida sitio --anterior URL/version.json
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Callable

API = "https://www.chileatiende.gob.cl/api"
FUENTE = {"nombre": "ChileAtiende", "url": "https://www.chileatiende.gob.cl"}
FORMATO = 1
MIN_FICHAS = 50          # menos que esto es una descarga incompleta
TOLERANCIA = 0.9         # no aceptar una caída de más del 10 % respecto de la versión anterior
POR_PAGINA = 100         # máximo permitido por la API
MAX_PAGINAS = 2000
PAUSA = 0.5              # segundos entre páginas, para no cargar el servicio

Fetch = Callable[[str, dict], dict]


class ErrorCatalogo(Exception):
    """Descarga fallida o catálogo inválido: no se publica."""


# ---------------------------------------------------------------- descarga

def crear_fetch(token: str, intentos: int = 3, espera: float = 2.0) -> Fetch:
    """GET con reintentos. Los mensajes de error nunca incluyen la URL con el token."""

    def fetch(ruta: str, params: dict) -> dict:
        consulta = dict(params, access_token=token, type="json")
        url = f"{API}/{ruta}?{urllib.parse.urlencode(consulta)}"
        ultimo = "sin respuesta"
        for i in range(intentos):
            try:
                req = urllib.request.Request(url, headers={
                    "User-Agent": "tramitesentubolsillo-catalogo/1",
                    "Accept": "application/json",
                })
                with urllib.request.urlopen(req, timeout=60) as r:
                    datos = json.loads(r.read().decode("utf-8"))
                revisar_respuesta(ruta, datos)
                return datos
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    raise ErrorCatalogo(f"/{ruta}: HTTP {e.code}, token inválido o sin permiso") from None
                ultimo = f"HTTP {e.code}"
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as e:
                ultimo = type(e).__name__
            time.sleep(espera * (2 ** i))
        raise ErrorCatalogo(f"/{ruta}: {ultimo} tras {intentos} intentos")

    return fetch


def revisar_respuesta(ruta: str, datos) -> None:
    """La API responde errores como JSON con «codigoRetorno» (visto el 2026-12-24 con HTTP 403)."""
    if not isinstance(datos, dict):
        raise ErrorCatalogo(f"/{ruta}: respuesta no es un objeto JSON")
    codigo = datos.get("codigoRetorno")
    if codigo is not None and str(codigo) != "200":
        raise ErrorCatalogo(f"/{ruta}: codigoRetorno {codigo} ({datos.get('glosaRetorno', '')})")


def desenvolver(item, clave: str):
    """Si un elemento viene como {"ficha": {...}} (forma del recurso individual), devuelve el interior."""
    if isinstance(item, dict) and len(item) == 1 and clave in item and isinstance(item[clave], dict):
        return item[clave]
    return item


def descargar_fichas(fetch: Fetch, pausa: float = PAUSA) -> list[dict]:
    fichas: list[dict] = []
    token_pagina = None
    vistos: set[str] = set()
    for _ in range(MAX_PAGINAS):
        params = {"maxResults": POR_PAGINA}
        if token_pagina:
            params["pageToken"] = token_pagina
        datos = fetch("fichas", params)
        feed = datos.get("fichas")
        if not isinstance(feed, dict) or not isinstance(feed.get("items"), list):
            raise ErrorCatalogo("/fichas: la respuesta no trae fichas.items")
        fichas.extend(desenvolver(x, "ficha") for x in feed["items"])
        token_pagina = feed.get("nextPageToken")
        if not token_pagina:
            return fichas
        if token_pagina in vistos:
            raise ErrorCatalogo("/fichas: nextPageToken repetido, la paginación no avanza")
        vistos.add(token_pagina)
        time.sleep(pausa)
    raise ErrorCatalogo(f"/fichas: más de {MAX_PAGINAS} páginas")


def descargar_servicios(fetch: Fetch) -> list[dict]:
    datos = fetch("servicios", {})
    # La documentación muestra el listado de servicios bajo la clave «fichas»; se acepta también «servicios».
    feed = datos.get("servicios") or datos.get("fichas")
    if not isinstance(feed, dict) or not isinstance(feed.get("items"), list):
        raise ErrorCatalogo("/servicios: la respuesta no trae items")
    return [desenvolver(x, "servicio") for x in feed["items"]]


# ---------------------------------------------------------------- limpieza

_ENLACE = re.compile(r'<a\b[^>]*?href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a\s*>', re.I | re.S)
_ITEM = re.compile(r"<li\b[^>]*>", re.I)
_SALTO = re.compile(r"<br\s*/?>|</(?:p|div|ul|ol|h[1-6]|tr|table)\s*>", re.I)
_ETIQUETA = re.compile(r"<[^>]+>")
_ESPACIOS = re.compile(r"[ \t\u00a0]+")
_LINEAS = re.compile(r"\n{3,}")


def _enlace(m: re.Match) -> str:
    href, texto = m.group(1).strip(), _ETIQUETA.sub("", m.group(2)).strip()
    if not href.lower().startswith(("http://", "https://")):
        return texto
    return f"{texto} ({href})" if texto and texto != href else href


def limpiar_html(texto: str) -> str:
    if "<" not in texto and "&" not in texto:
        return texto.strip()
    t = _ENLACE.sub(_enlace, texto)
    t = _ITEM.sub("\n• ", t)
    t = _SALTO.sub("\n", t)
    t = _ETIQUETA.sub("", t)
    t = html.unescape(t)
    t = "\n".join(_ESPACIOS.sub(" ", linea).strip() for linea in t.replace("\r", "").split("\n"))
    return _LINEAS.sub("\n\n", t).strip()


def limpiar(valor):
    if isinstance(valor, str):
        return limpiar_html(valor)
    if isinstance(valor, list):
        return [limpiar(v) for v in valor]
    if isinstance(valor, dict):
        return {k: limpiar(v) for k, v in valor.items()}
    return valor


# ---------------------------------------------------------------- validación

def validar(fichas: list, total_anterior: int | None) -> None:
    errores = []
    if len(fichas) < MIN_FICHAS:
        errores.append(f"solo {len(fichas)} fichas (mínimo {MIN_FICHAS})")
    if total_anterior and len(fichas) < total_anterior * TOLERANCIA:
        errores.append(f"{len(fichas)} fichas, menos del {TOLERANCIA:.0%} de las {total_anterior} anteriores")
    ids = set()
    for i, f in enumerate(fichas):
        if not isinstance(f, dict):
            errores.append(f"elemento {i} no es un objeto")
            continue
        fid = str(f.get("id", "")).strip()
        if not fid:
            errores.append(f"elemento {i} sin id")
        elif fid in ids:
            errores.append(f"id repetido: {fid}")
        ids.add(fid)
        if not str(f.get("titulo", "")).strip():
            errores.append(f"ficha {fid or i} sin titulo")
    if errores:
        muestra = "; ".join(errores[:10]) + (f" (y {len(errores) - 10} más)" if len(errores) > 10 else "")
        raise ErrorCatalogo("catálogo inválido: " + muestra)


def _clave_id(f: dict):
    fid = str(f.get("id", ""))
    return (0, int(fid), "") if fid.isdigit() else (1, 0, fid)


def hash_contenido(fichas: list, servicios: list) -> str:
    canon = json.dumps({"fichas": fichas, "servicios": servicios},
                       ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- generación

def generar(fetch: Fetch, salida: str, anterior: dict | None, ahora: datetime | None = None,
            pausa: float = PAUSA) -> dict | None:
    """Devuelve el contenido de version.json si hay cambios, o None si el catálogo es el mismo."""
    fichas = limpiar(descargar_fichas(fetch, pausa))
    servicios = limpiar(descargar_servicios(fetch))
    validar(fichas, (anterior or {}).get("total"))
    fichas.sort(key=_clave_id)
    servicios.sort(key=lambda s: _clave_id(s) if isinstance(s, dict) else (2, 0, ""))

    contenido = hash_contenido(fichas, servicios)
    if anterior and anterior.get("sha256_contenido") == contenido:
        return None

    ahora = ahora or datetime.now(timezone.utc)
    version = int(ahora.strftime("%Y%m%d%H%M"))
    if anterior and isinstance(anterior.get("version"), int) and version <= anterior["version"]:
        version = anterior["version"] + 1
    generado = ahora.replace(microsecond=0).isoformat().replace("+00:00", "Z")

    catalogo = {
        "formato": FORMATO, "version": version, "generado": generado, "fuente": FUENTE,
        "sha256_contenido": contenido, "total": len(fichas),
        "fichas": fichas, "servicios": servicios,
    }
    datos = json.dumps(catalogo, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    info = {
        "formato": FORMATO, "version": version, "generado": generado, "fuente": FUENTE,
        "total": len(fichas), "servicios": len(servicios), "bytes": len(datos),
        "sha256": hashlib.sha256(datos).hexdigest(), "sha256_contenido": contenido,
        "url": "catalogo.json",
    }
    os.makedirs(salida, exist_ok=True)
    with open(os.path.join(salida, "catalogo.json"), "wb") as f:
        f.write(datos)
    with open(os.path.join(salida, "version.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=2)
    with open(os.path.join(salida, "index.html"), "w", encoding="utf-8") as f:
        f.write(pagina(info))
    return info


def pagina(info: dict) -> str:
    return f"""<!DOCTYPE html>
<html lang="es-CL"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Catálogo · Trámites en tu bolsillo</title></head>
<body style="font-family:system-ui,sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem;line-height:1.5">
<h1>Catálogo de fichas · Trámites en tu bolsillo</h1>
<p><strong>App independiente, no oficial del Estado de Chile.</strong></p>
<p>Fuente: <a href="{FUENTE['url']}">ChileAtiende (www.chileatiende.gob.cl)</a>.
Actualizado: {html.escape(info['generado'])} · {info['total']} fichas · versión {info['version']}.</p>
<p><a href="version.json">version.json</a> · <a href="catalogo.json">catalogo.json</a></p>
</body></html>
"""


def leer_anterior(url: str) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            datos = json.loads(r.read().decode("utf-8"))
        return datos if isinstance(datos, dict) else None
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None  # todavía no hay nada publicado
        raise ErrorCatalogo(f"no se pudo leer la versión publicada: HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise ErrorCatalogo(f"no se pudo leer la versión publicada: {type(e).__name__}") from None


def salida_actions(**valores) -> None:
    ruta = os.environ.get("GITHUB_OUTPUT")
    if ruta:
        with open(ruta, "a", encoding="utf-8") as f:
            for k, v in valores.items():
                f.write(f"{k}={v}\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--salida", required=True)
    ap.add_argument("--anterior", help="URL del version.json publicado")
    args = ap.parse_args(argv)

    token = os.environ.get("CHILEATIENDE_TOKEN", "").strip()
    if not token:
        print("Falta el secreto CHILEATIENDE_TOKEN: no se descarga ni se publica nada.", file=sys.stderr)
        salida_actions(cambio="false")
        return 2
    try:
        anterior = leer_anterior(args.anterior) if args.anterior else None
        info = generar(crear_fetch(token), args.salida, anterior)
    except ErrorCatalogo as e:
        print(f"ERROR: {e}. Se conserva la última versión publicada.", file=sys.stderr)
        salida_actions(cambio="false")
        return 1
    if info is None:
        print("Sin cambios respecto de la versión publicada.")
        salida_actions(cambio="false")
        return 0
    print(f"Catálogo nuevo: versión {info['version']}, {info['total']} fichas, {info['bytes']} bytes.")
    salida_actions(cambio="true", version=info["version"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
