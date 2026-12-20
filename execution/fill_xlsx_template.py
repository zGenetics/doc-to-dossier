"""Completa celdas y bloques repetibles en un libro Excel."""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

import openpyxl

from _fill_common import (MODOS_FALTANTE, NO_APLICA, celdas_existentes, fijar_faltantes, get_dotted,
                          marca_faltante, resolve_markers)
from _xlsx_bloques import bloques_del_libro, llenar_bloque, marcadores_de_lista_sueltos
from _xlsx_parche import cambios_entre, guardar_parcheando
from _xlsx_controles import llenar_controles
from _firmas import Informe, llenar_xlsx

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)


sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def is_merged_non_anchor(ws, coord: str) -> bool:
    cell = ws[coord]
    return type(cell).__name__ == "MergedCell"


def fill_with_mapping(wb: openpyxl.Workbook, data: dict, spec: dict, stats: dict) -> None:
    for sheet_spec in spec["sheets"]:
        name = sheet_spec["name"]
        if name not in wb.sheetnames:
            log.warning("La plantilla no tiene la hoja '%s'", name)
            continue
        ws = wb[name]
        for cell_spec in sheet_spec["cells"]:
            coord = cell_spec["coord"]
            if is_merged_non_anchor(ws, coord):
                log.warning("Hoja '%s' celda %s: no es la celda ancla de su rango combinado, se omite", name, coord)
                continue
            value = get_dotted(data, cell_spec["field"])
            if value is NO_APLICA:
                ws[coord] = ""
                stats["filled"] += 1
                continue
            presente = value not in (None, "")
            ws[coord] = value if presente else marca_faltante()
            stats["filled" if presente else "missing"] += 1


def fill_blocks(wb: openpyxl.Workbook, data: dict, stats: dict) -> None:
    bloques = bloques_del_libro(wb)
    sueltos = marcadores_de_lista_sueltos(wb, bloques)
    if sueltos:
        raise ValueError(
            "Marcador(es) de lista sin bloque definido, saldrian crudos: %s. Declara un"
            " bloque_xlsx en la receta y regenera con insert_markers.py" % ", ".join(sueltos))
    for bloque in bloques:
        resumen = llenar_bloque(wb[bloque["hoja"]], bloque, data, stats, log)
        stats.setdefault("listas", {})[bloque["lista"]] = resumen


def fill_with_markers(wb: openpyxl.Workbook, data: dict, stats: dict) -> None:
    casillas_vistas: set[str] = set()
    for ws in wb.worksheets:
        for cell in celdas_existentes(ws):
            if type(cell).__name__ == "MergedCell":
                continue
            value = cell.value
            if not isinstance(value, str) or "{{" not in value:
                continue
            new_text, filled, missing = resolve_markers(value, data, casillas_vistas)
            cell.value = new_text
            if isinstance(new_text, str) and new_text.startswith("="):
                cell.data_type = "s"
            stats["filled"] += filled
            stats["missing"] += len(missing)
            for path in missing:
                log.warning("Hoja '%s' celda %s: marcador '{{%s}}' sin dato en el JSON",
                            ws.title, cell.coordinate, path)


def run(args: argparse.Namespace) -> dict:
    fijar_faltantes(getattr(args, "faltantes", "marca"))
    template_path = Path(args.template)
    if not template_path.exists():
        raise FileNotFoundError(f"No existe la plantilla: {template_path}")
    data_path = Path(args.data)
    if not data_path.exists():
        raise FileNotFoundError(f"No existe el JSON de datos: {data_path}")

    data = json.loads(data_path.read_text(encoding="utf-8"))

    original = openpyxl.load_workbook(str(template_path))
    wb = openpyxl.load_workbook(str(template_path))
    stats = {"filled": 0, "missing": 0}
    firmas = Informe()
    imagenes: list[dict] = []

    if args.mapping:
        mapping_path = Path(args.mapping)
        if not mapping_path.exists():
            raise FileNotFoundError(f"No existe el mapping: {mapping_path}")
        spec = json.loads(mapping_path.read_text(encoding="utf-8"))
        if spec.get("type") != "cells":
            raise ValueError(f"Tipo de mapping desconocido para xlsx: {spec.get('type')}")
        fill_with_mapping(wb, data, spec, stats)
    else:

        imagenes = llenar_xlsx(wb, data, getattr(args, "firmas_dir", None), firmas)
        fill_blocks(wb, data, stats)
        fill_with_markers(wb, data, stats)
        from _xlsx_presentacion import resolver_anexos
        resolver_anexos(wb, data)

    out_path = Path(args.out)
    cambios = cambios_entre(original, wb)
    if not args.mapping:
        cambios['controles'] = llenar_controles(wb, data, stats)
    cambios["imagenes"] = imagenes
    guardar_parcheando(template_path, out_path, cambios)
    log.info("Escrito %s (%d campos llenados, %d marcados como faltantes)",
              out_path, stats["filled"], stats["missing"])

    return {"ok": True, "out": str(out_path), **stats, "firmas": firmas.como_json()}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--template", required=True, help="Ruta a la plantilla .xlsx original")
    p.add_argument("--data", required=True, help="Ruta al JSON de extract_client_data.py")
    p.add_argument("--mapping", default=None,
                    help="Ruta al JSON de mapping (execution/mappings/*.json). "
                         "Si se omite, se usa modo marcador ({{campo}} en la plantilla)")
    p.add_argument("--out", required=True, help="Ruta del .xlsx de salida")
    p.add_argument("--faltantes", choices=tuple(MODOS_FALTANTE), default="marca",
                   help="Que se escribe en un hueco sin dato: [FALTA] (marca, default) o nada"
                        " (blanco). El conteo de faltantes sale igual en el JSON.")
    p.add_argument("--firmas-dir", default=None,
                   help="Carpeta con <documento>.png de cada firmante (preparar_firma.py). Sin"
                        " ella, o sin la imagen de alguien, su hueco de firma queda en blanco")
    return p.parse_args()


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
