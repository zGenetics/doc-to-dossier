"""Agrupa los archivos de una oferta y genera su índice."""
import argparse
import datetime
import json
import logging
import os
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _prospectos as P
from _anexo1 import nombre_postor
from _archivos import escribir_json
from _secciones import cifras_orden, nombres_con_postor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

logging.basicConfig(stream=sys.stderr, level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(Path(__file__).stem)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dir", required=True, help="Carpeta de la captación (captacion/<oferta>)")
    return p.parse_args()


def hoja_simple(wb, titulo: str, cabecera: list[str], anchos: list[int]):
    ws = wb.create_sheet(titulo)
    ws.append(cabecera)
    for i, (c, ancho) in enumerate(zip(ws[1], anchos)):
        c.fill, c.font = PatternFill("solid", fgColor=P.AZUL), Font(bold=True, color="FFFFFF")
        ws.column_dimensions[c.column_letter].width = ancho
    ws.freeze_panes = "A2"
    ws.page_setup.orientation = "landscape"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    return ws


def recortar_titulo(titulo: str, largo: int = 150) -> str:
    return titulo if len(titulo) <= largo else titulo[:largo].rsplit(" ", 1)[0] + " …"


LIMITE_RUTA, TITULO_MAXIMO, TITULO_MINIMO = 259, 70, 20


def largo_de_titulo(dir_secciones: Path, nombre: str, n_secciones: int) -> int:
    fijo = (len(str(dir_secciones.resolve())) + 1 + len(nombre) + len(" - ") + cifras_orden(n_secciones)
            + len(" - ") + len(".pdf"))
    return max(TITULO_MINIMO, min(TITULO_MAXIMO, LIMITE_RUTA - fijo))


def renombrar_secciones(carpeta: Path, separacion: dict, nombre: str) -> int:
    dir_sec = carpeta / "secciones"
    nuevos = nombres_con_postor(nombre, separacion["secciones"],
                                largo_de_titulo(dir_sec, nombre, len(separacion["secciones"])))
    cambios = [(s, n) for s, n in zip(separacion["secciones"], nuevos) if s["archivo"] != n]
    for i, (s, _) in enumerate(cambios):
        os.replace(dir_sec / s["archivo"], dir_sec / f"__renombrando_{i}.pdf")
    for i, (s, nuevo) in enumerate(cambios):
        os.replace(dir_sec / f"__renombrando_{i}.pdf", dir_sec / nuevo)
        s["archivo"] = nuevo
    if cambios:
        escribir_json(carpeta / "secciones.json", separacion, indent=1)
    return len(cambios)


def elegir_nombres(carpeta: Path, nombre: str | None, registro: dict) -> tuple[Path, Path, set[str], set[str]]:
    base = nombre or carpeta.name
    excels = {n for n in (registro.get("excel"), f"{carpeta.name}.xlsx") if n}
    zips = {n for n in (registro.get("zip"), f"{carpeta.name}.zip") if n}
    candidato, n = f"{base}.zip", 1
    while (carpeta.parent / candidato).exists() and candidato not in zips:
        n += 1
        candidato = f"{base} ({n}).zip"
    return carpeta / f"{base}.xlsx", carpeta.parent / candidato, excels, zips


def run(args: argparse.Namespace) -> dict:
    carpeta = Path(args.dir)
    anexo_json = carpeta / "anexo1.json"
    if not anexo_json.is_file():
        raise FileNotFoundError(f"Falta {anexo_json}: corre antes captar_anexo1.py")
    anexo = json.loads(anexo_json.read_text(encoding="utf-8"))
    sec_json = carpeta / "secciones.json"
    separacion = json.loads(sec_json.read_text(encoding="utf-8")) if sec_json.is_file() else None
    prom_json = carpeta / "promesa.json"
    promesa = json.loads(prom_json.read_text(encoding="utf-8")) if prom_json.is_file() else None
    enlace_promesa = (promesa or {}).get("recorte") or ""
    nombre = nombre_postor(anexo)
    if nombre is None:
        log.warning("El Anexo 1 no trae un nombre de postor legible: los archivos quedan sin él.")
    renombradas = renombrar_secciones(carpeta, separacion, nombre) if separacion and nombre else 0
    reg_json = carpeta / "empaquetado.json"
    registro = json.loads(reg_json.read_text(encoding="utf-8")) if reg_json.is_file() else {}
    excel, zip_path, excels_propios, zips_propios = elegir_nombres(carpeta, nombre, registro)

    wb = Workbook()
    ws = wb.active
    ws.title = "Prospectos"
    P.encabezado(ws)
    enlaces = []
    for fila, destinos in P.filas(anexo, anexo["recorte"], datetime.date.today(), promesa, enlace_promesa):
        P.agregar(ws, fila, destinos)
        enlaces += [d for d in destinos.values() if d]

    sec = hoja_simple(wb, "Secciones", ["N°", "Capítulo", "Título", "Desde", "Hasta", "Páginas", "Cómo se detectó",
                                        "PDF"], [5, 30, 80, 7, 7, 8, 16, 8])
    if separacion:
        for i, s in enumerate(separacion["secciones"], 1):
            sec.append([i, s.get("capitulo", ""), recortar_titulo(s["titulo"]), s["desde"], s["hasta"],
                        s["hasta"] - s["desde"] + 1, s["motivo"], "abrir"])
            for c in sec[sec.max_row]:
                c.alignment = Alignment(wrap_text=True, vertical="top")
            c = sec.cell(sec.max_row, 8)
            c.hyperlink, c.font = f"secciones/{s['archivo']}", P.ENLACE
            enlaces.append(f"secciones/{s['archivo']}")
        sec.auto_filter.ref = sec.dimensions
    else:
        sec.append(["", "La oferta no se separó (no se corrió separar_oferta.py)."])

    if separacion and separacion.get("indice"):
        ind = hoja_simple(wb, "Índice", ["Entrada del índice de la oferta", "Página", "Cómo"], [70, 8, 18])
        for e in separacion["indice"]:
            ind.append([e["entrada"], e["pagina"] or "", e["como"]])
            if not e["pagina"]:
                ind.cell(ind.max_row, 3).fill = PatternFill("solid", fgColor=P.AMBAR)

    extra = [("Hoja Secciones", f"Oferta cortada por familia '{separacion['familia']}': cada fila abre su PDF.")] \
        if separacion else []
    if separacion and separacion.get("indice"):
        extra.append(("Hoja Índice", "Lo que el índice del postor dice que presentó; en ámbar lo no localizado."))
    P.leyenda(wb, extra)
    wb.save(excel)

    incluir = [excel.name] + list(dict.fromkeys(enlaces))
    with zipfile.ZipFile(zip_path, "w") as z:
        for rel in incluir:
            f = carpeta / rel
            if f.is_file():
                z.write(f, rel, compress_type=zipfile.ZIP_STORED if f.suffix.lower() == ".pdf"
                        else zipfile.ZIP_DEFLATED)
        nombres = set(z.namelist())
    rotos = [e for e in enlaces if e not in nombres]
    if rotos:
        raise RuntimeError(f"{len(rotos)} enlace(s) del Excel sin archivo en el ZIP: {rotos[:3]}")
    for viejo in [carpeta / n for n in excels_propios - {excel.name}] +                  [carpeta.parent / n for n in zips_propios - {zip_path.name}]:
        if viejo.is_file():
            viejo.unlink()
            log.info("Borrado %s: esta oferta ya se empaqueta con otro nombre", viejo.name)
    escribir_json(reg_json, {"nombre_postor": nombre, "excel": excel.name, "zip": zip_path.name}, indent=1)
    avisos = sum(1 for fila, _ in P.filas(anexo, "", None, promesa) if fila[P.I["Revisar"]])
    return {"ok": True, "nombre_postor": nombre, "secciones_renombradas": renombradas,
            "excel": str(excel), "zip": str(zip_path), "zip_mb": round(zip_path.stat().st_size / 2**20),
            "empresas": len(anexo["empresas"]), "filas_con_revisar": avisos,
            "secciones": len(separacion["secciones"]) if separacion else 0, "enlaces_verificados": len(enlaces)}


def main() -> int:
    args = parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        resultado = run(args)
    except Exception as exc:
        log.exception("Falló el empaquetado")
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(resultado, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
