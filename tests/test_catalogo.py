import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pipeline"))
import catalogo as c  # noqa: E402

AHORA = datetime(2026, 12, 28, 9, 17, tzinfo=timezone.utc)


def ficha(i, **extra):
    return {"id": str(i), "titulo": f"<p>Trámite {i}</p>", "servicio": "Servicio X", **extra}


def fetch_falso(paginas, servicios=None, registro=None):
    """paginas: lista de listas de fichas; simula nextPageToken entre ellas."""
    def fetch(ruta, params):
        if registro is not None:
            registro.append((ruta, dict(params)))
        if ruta == "servicios":
            return {"fichas": {"titulo": "Listado de Servicios", "items": servicios or [{"id": "AB001", "nombre": "Servicio X"}]}}
        n = int(params.get("pageToken", "0"))
        feed = {"titulo": "Listado de Fichas", "tipo": "chileatiende#fichasFeed", "items": paginas[n]}
        if n + 1 < len(paginas):
            feed["nextPageToken"] = str(n + 1)
        return {"fichas": feed}
    return fetch


def lote(desde, hasta):
    return [ficha(i) for i in range(desde, hasta)]


class LimpiezaHtml(unittest.TestCase):
    def test_parrafos_listas_y_entidades(self):
        t = "<p>Requisitos:</p><ul><li>C&eacute;dula&nbsp;vigente</li><li>Foto</li></ul>"
        self.assertEqual(c.limpiar_html(t), "Requisitos:\n\n• Cédula vigente\n• Foto")

    def test_enlaces_conservan_la_url(self):
        t = 'Ingresa al <a href="https://www.registrocivil.cl">sitio</a> o <a href="/interno">aquí</a>.'
        self.assertEqual(c.limpiar_html(t), "Ingresa al sitio (https://www.registrocivil.cl) o aquí.")

    def test_texto_plano_sin_cambios(self):
        self.assertEqual(c.limpiar_html("  Ninguno.  "), "Ninguno.")

    def test_limpia_recursivo_sin_tocar_claves(self):
        self.assertEqual(c.limpiar({"temas": {"tema": ["<b>Salud</b>"]}, "id": 5}),
                         {"temas": {"tema": ["Salud"]}, "id": 5})


class Descarga(unittest.TestCase):
    def test_pagina_hasta_el_final(self):
        reg = []
        fichas = c.descargar_fichas(fetch_falso([lote(0, 100), lote(100, 150)], registro=reg), pausa=0)
        self.assertEqual(len(fichas), 150)
        self.assertEqual(reg[0], ("fichas", {"maxResults": 100}))
        self.assertEqual(reg[1], ("fichas", {"maxResults": 100, "pageToken": "1"}))

    def test_desenvuelve_ficha(self):
        fichas = c.descargar_fichas(fetch_falso([[{"ficha": ficha(1)}]]), pausa=0)
        self.assertEqual(fichas[0]["id"], "1")

    def test_token_repetido_es_error(self):
        def fetch(ruta, params):
            return {"fichas": {"items": [ficha(1)], "nextPageToken": "x"}}
        with self.assertRaises(c.ErrorCatalogo):
            c.descargar_fichas(fetch, pausa=0)

    def test_respuesta_sin_items_es_error(self):
        with self.assertRaises(c.ErrorCatalogo):
            c.descargar_fichas(lambda r, p: {"fichas": {}}, pausa=0)

    def test_error_de_la_api_en_json(self):
        with self.assertRaises(c.ErrorCatalogo):
            c.revisar_respuesta("fichas", {"codigoRetorno": 403, "glosaRetorno": "Unauthorized"})

    def test_servicios_bajo_fichas_o_servicios(self):
        self.assertEqual(len(c.descargar_servicios(lambda r, p: {"servicios": {"items": [{"id": "A"}]}})), 1)
        self.assertEqual(len(c.descargar_servicios(lambda r, p: {"fichas": {"items": [{"id": "A"}]}})), 1)


class Validacion(unittest.TestCase):
    def test_pocas_fichas(self):
        with self.assertRaises(c.ErrorCatalogo):
            c.validar(lote(0, 10), None)

    def test_caida_respecto_de_la_anterior(self):
        with self.assertRaises(c.ErrorCatalogo):
            c.validar(lote(0, 80), 100)
        c.validar(lote(0, 95), 100)

    def test_ids_repetidos_y_sin_titulo(self):
        fichas = lote(0, 60) + [ficha(5), {"id": "999", "titulo": " "}]
        with self.assertRaises(c.ErrorCatalogo) as e:
            c.validar(fichas, None)
        self.assertIn("id repetido: 5", str(e.exception))
        self.assertIn("ficha 999 sin titulo", str(e.exception))


class Generacion(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_escribe_catalogo_version_e_indice(self):
        info = c.generar(fetch_falso([lote(0, 100), lote(100, 120)]), self.dir, None, AHORA, pausa=0)
        self.assertEqual(info["version"], 202612280917)
        self.assertEqual(info["total"], 120)
        cat = json.load(open(os.path.join(self.dir, "catalogo.json"), encoding="utf-8"))
        self.assertEqual(cat["fichas"][0], {"id": "0", "titulo": "Trámite 0", "servicio": "Servicio X"})
        self.assertEqual(cat["fuente"]["url"], "https://www.chileatiende.gob.cl")
        self.assertEqual(cat["generado"], "2026-12-28T09:17:00Z")
        ver = json.load(open(os.path.join(self.dir, "version.json"), encoding="utf-8"))
        self.assertEqual(ver["bytes"], os.path.getsize(os.path.join(self.dir, "catalogo.json")))
        html = open(os.path.join(self.dir, "index.html"), encoding="utf-8").read()
        self.assertIn("no oficial del Estado de Chile", html)

    def test_no_inventa_campos(self):
        c.generar(fetch_falso([lote(0, 60)]), self.dir, None, AHORA, pausa=0)
        cat = json.load(open(os.path.join(self.dir, "catalogo.json"), encoding="utf-8"))
        self.assertEqual(set(cat["fichas"][0]), {"id", "titulo", "servicio"})

    def test_sin_cambios_no_escribe(self):
        info = c.generar(fetch_falso([lote(0, 60)]), self.dir, None, AHORA, pausa=0)
        otro = tempfile.mkdtemp()
        self.assertIsNone(c.generar(fetch_falso([lote(0, 60)]), otro, info, AHORA, pausa=0))
        self.assertEqual(os.listdir(otro), [])

    def test_orden_estable_no_cambia_el_hash(self):
        a = c.generar(fetch_falso([lote(0, 60)]), self.dir, None, AHORA, pausa=0)
        desordenadas = list(reversed(lote(0, 60)))
        self.assertIsNone(c.generar(fetch_falso([desordenadas]), tempfile.mkdtemp(), a, AHORA, pausa=0))

    def test_version_siempre_crece(self):
        anterior = {"version": 202612280917, "total": 60, "sha256_contenido": "otro"}
        info = c.generar(fetch_falso([lote(0, 60)]), self.dir, anterior, AHORA, pausa=0)
        self.assertEqual(info["version"], 202612280918)

    def test_descarga_incompleta_no_escribe(self):
        anterior = {"version": 1, "total": 500, "sha256_contenido": "x"}
        with self.assertRaises(c.ErrorCatalogo):
            c.generar(fetch_falso([lote(0, 100)]), self.dir, anterior, AHORA, pausa=0)
        self.assertEqual(os.listdir(self.dir), [])


class Principal(unittest.TestCase):
    def test_sin_token_termina_con_error_claro(self):
        os.environ.pop("CHILEATIENDE_TOKEN", None)
        self.assertEqual(c.main(["--salida", tempfile.mkdtemp()]), 2)


if __name__ == "__main__":
    unittest.main()
