# Catálogo de fichas · Trámites en tu bolsillo

Genera cada semana el catálogo de fichas de trámites que usa la app Android **Trámites en tu bolsillo** y lo publica en GitHub Pages:

- `https://qwat-dev.github.io/tramitesentubolsillo-datos/version.json`: versión, total, tamaño y hashes. La app lo consulta y solo descarga el catálogo si cambió la versión.
- `https://qwat-dev.github.io/tramitesentubolsillo-datos/catalogo.json`: las fichas y los servicios.

> **App independiente, no oficial del Estado de Chile.** Fuente: [ChileAtiende](https://www.chileatiende.gob.cl), según sus [términos de uso de la API](https://www.chileatiende.gob.cl/desarrolladores/politica-de-uso).

## Cómo funciona
1. `pipeline/catalogo.py` descarga `/api/fichas` (paginado, 100 por página) y `/api/servicios` con el `access_token`.
2. Limpia el HTML de todos los textos (párrafos, listas, enlaces con su URL) sin agregar ni quitar campos.
3. Valida: al menos 50 fichas, sin una caída de más del 10 % respecto de la versión publicada, todas con `id` y `titulo`, y sin ids repetidos.
4. Si el contenido no cambió, no publica nada. Si cambió, sube una versión nueva (`AAAAMMDDhhmm`).
5. **Si la descarga falla o llega incompleta, no publica nada y en Pages queda la última versión válida.**

## Configuración
- Secreto del repo: `CHILEATIENDE_TOKEN` (Settings → Secrets and variables → Actions). No se guarda en ningún otro lugar.
- Pages: Settings → Pages → Source: **GitHub Actions**.
- Ejecución: los lunes a las 09:17 UTC, o a mano desde Actions → Catálogo → Run workflow.
- GitHub desactiva los flujos programados de un repo público después de 60 días sin actividad. Si eso pasa, se reactivan desde la pestaña Actions.

## Pruebas
```
python -I -m unittest discover -s tests -v
```
