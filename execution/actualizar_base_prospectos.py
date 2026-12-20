"""Añade las entidades detectadas a un libro local y evita duplicados."""
import argparse
import datetime
import json
import logging
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _prospectos as P
from openpyxl import Workbook, load_workbook

logging.basicConfig(stream=sys.stderr, level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(Path(__file__).stem)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--anexo1", required=True, help="anexo1.json de captar_anexo1.py")
    p.add_argument("--base", required=True, help="Excel de la base (se crea si no existe)")
    return p.parse_args()


def comprobar_no_abierta(base: Path) -> None:
    bloqueo = base.parent / f"~${base.name}"
    if bloqueo.exists():
        raise RuntimeError(f"La base está abierta en Excel ({bloqueo.name} presente). Ciérrala y repite.")
    if base.exists():
        try:
            with open(base, "r+b"):
                pass
        except PermissionError as exc:
            raise RuntimeError(f"No se puede escribir la base (¿abierta en Excel?): {base}") from exc


def migrar_v1(wb, base: Path) -> int:
    respaldo = base.with_name(f"{base.stem} (respaldo {datetime.date.today():%Y-%m-%d}){base.suffix}")
    if not respaldo.exists():
        shutil.copy2(base, respaldo)
        log.info("Base con columnas de antes: respaldo en %s", respaldo.name)
    viejo = wb["Prospectos"]
    filas = []
    for fila in viejo.iter_rows(min_row=2):
        celdas = dict(zip(P.COLUMNAS_V1, fila))
        if any(c.value not in (None, "") for c in celdas.values()):
            filas.append(celdas)
    indice = wb.sheetnames.index("Prospectos")
    del wb["Prospectos"]
    ws = wb.create_sheet("Prospectos", indice)
    P.encabezado(ws)
    for celdas in filas:
        valores = [celdas[n].value if n in celdas else "" for n, _ in P.COLUMNAS]
        P.agregar(ws, [v if v is not None else "" for v in valores],
                  {n: celdas[n].hyperlink.target for n in P.ENLACES if n in celdas and celdas[n].hyperlink})
        for n, c in celdas.items():
            if c.value is not None and c.number_format != "General":
                ws.cell(ws.max_row, P.I[n] + 1).number_format = c.number_format
    if "Leyenda" in wb.sheetnames:
        del wb["Leyenda"]
    P.leyenda(wb)
    return len(filas)


def completar(ws, r: int, fila: list, enlaces: dict) -> bool:
    cambio = False
    for nombre in P.PROMESA:
        celda = ws.cell(r, P.I[nombre] + 1)
        if celda.value in (None, "") and fila[P.I[nombre]] not in (None, ""):
            celda.value = fila[P.I[nombre]]
            P.enlazar(ws, r, nombre, enlaces.get(nombre, ""))
            cambio = True
    return cambio


def run(args: argparse.Namespace) -> dict:
    origen, base = Path(args.anexo1), Path(args.base)
    if not origen.is_file():
        raise FileNotFoundError(f"No existe {origen}")
    anexo = json.loads(origen.read_text(encoding="utf-8"))
    if not anexo.get("ok") or not anexo.get("empresas"):
        raise ValueError(f"{origen} no trae empresas (¿la captación falló?)")
    prom_json = origen.parent / "promesa.json"
    promesa = json.loads(prom_json.read_text(encoding="utf-8")) if prom_json.is_file() else None
    comprobar_no_abierta(base)

    migradas = 0
    if base.exists():
        wb = load_workbook(base)
        ws = wb["Prospectos"]
        cabecera = [c.value for c in ws[1]]
        if cabecera[:len(P.COLUMNAS_V1)] == P.COLUMNAS_V1 and len([c for c in cabecera if c]) == len(P.COLUMNAS_V1):
            migradas = migrar_v1(wb, base)
            ws = wb["Prospectos"]
        elif cabecera[:len(P.COLUMNAS)] != [c for c, _ in P.COLUMNAS]:
            raise ValueError(f"La hoja Prospectos de {base} no tiene las columnas esperadas; no se toca.")
    else:
        base.parent.mkdir(parents=True, exist_ok=True)
        wb = Workbook()
        ws = wb.active
        ws.title = "Prospectos"
        P.encabezado(ws)
        P.leyenda(wb)
    existentes = {P.clave([c.value for c in fila]): r for r, fila in enumerate(ws.iter_rows(min_row=2), 2)}

    relativa = lambda archivo: Path(os.path.relpath(origen.parent / archivo, base.parent)).as_posix()
    enlace_promesa = relativa(promesa["recorte"]) if promesa and promesa.get("recorte") else ""
    agregadas, repetidas, completadas = 0, 0, 0
    for fila, enlaces in P.filas(anexo, relativa(anexo["recorte"]), datetime.date.today(), promesa, enlace_promesa):
        r = existentes.get(P.clave(fila))
        if r is not None:
            repetidas += 1
            completadas += completar(ws, r, fila, enlaces)
            continue
        P.agregar(ws, fila, enlaces)
        existentes[P.clave(fila)] = ws.max_row
        agregadas += 1
    if agregadas or completadas or migradas:
        wb.save(base)
    return {"ok": True, "base": str(base), "agregadas": agregadas, "ya_existian": repetidas,
            "completadas": completadas, "migradas": migradas, "filas_totales": ws.max_row - 1}


def main() -> int:
    args = parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        resultado = run(args)
    except Exception as exc:
        log.exception("Falló la actualización de la base")
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(resultado, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
