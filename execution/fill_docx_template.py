"""Completa párrafos, tablas y controles en un documento Word."""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

import docx

from _docx_marker_fill import fill_markers_everywhere
from _docx_paginacion import compactar_final, fundir_seccion_vacia
from _fill_common import MODOS_FALTANTE, fijar_faltantes
from _firmas import Informe, llenar_docx
from _docx_position_fill import apply_label_value, apply_row_records

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)


sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--template", required=True, help="Ruta a la plantilla .docx original")
    p.add_argument("--data", required=True, help="Ruta al JSON de extract_client_data.py")
    p.add_argument("--mapping", default=None,
                    help="Ruta al JSON de mapping (execution/mappings/*.json). "
                         "Si se omite, se usa modo marcador ({{campo}} / {{lista[].campo}} en la plantilla)")
    p.add_argument("--out", required=True, help="Ruta del .docx de salida")
    p.add_argument("--faltantes", choices=tuple(MODOS_FALTANTE), default="marca",
                   help="Que se escribe en un hueco sin dato: [FALTA] (marca, default) o nada"
                        " (blanco). El conteo de faltantes sale igual en el JSON.")
    p.add_argument("--firmas-dir", default=None,
                   help="Carpeta con <documento>.png de cada firmante (preparar_firma.py). Sin"
                        " ella, o sin la imagen de alguien, su hueco de firma queda en blanco")
    return p.parse_args()


def run(args: argparse.Namespace) -> dict:
    fijar_faltantes(getattr(args, "faltantes", "marca"))
    template_path = Path(args.template)
    if not template_path.exists():
        raise FileNotFoundError(f"No existe la plantilla: {template_path}")
    data_path = Path(args.data)
    if not data_path.exists():
        raise FileNotFoundError(f"No existe el JSON de datos: {data_path}")

    data = json.loads(data_path.read_text(encoding="utf-8"))

    doc = docx.Document(str(template_path))
    stats = {"filled": 0, "missing": 0}
    firmas = Informe()

    if args.mapping:
        mapping_path = Path(args.mapping)
        if not mapping_path.exists():
            raise FileNotFoundError(f"No existe el mapping: {mapping_path}")
        spec = json.loads(mapping_path.read_text(encoding="utf-8"))
        if spec["type"] == "label_value":
            apply_label_value(doc, data, spec, stats)
        elif spec["type"] == "row_records":
            apply_row_records(doc, data, spec, stats)
        else:
            raise ValueError(f"Tipo de mapping desconocido: {spec['type']}")
    else:

        llenar_docx(doc, data, getattr(args, "firmas_dir", None), firmas)
        fill_markers_everywhere(doc, data, stats)

    fundir_seccion_vacia(doc.element.body)
    compactar_final(doc.element.body)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    log.info("Escrito %s (%d campos llenados, %d marcados como faltantes)",
              out_path, stats["filled"], stats["missing"])

    return {"ok": True, "out": str(out_path), **stats, "firmas": firmas.como_json()}


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception:
        log.exception("Fallo el llenado de la plantilla")
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
