"""Comprueba si los originales, los marcadores y los formatos preparados están sincronizados."""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

from _templates import (ARCHIVO_HUELLAS, _leer, archivo_plantilla, huella_receta,
                        leer_huellas, sha256_archivo)

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

MARCABLES = (".docx", ".xlsx", ".xlsm")

ROMPEN = ("desfasada", "sin_salida", "sin_original")


def _marcable(p: Path) -> bool:
    return (p.is_file() and p.suffix.lower() in MARCABLES
            and not p.name.startswith(("_", "~$", ".")))


def estado_de(recipe: dict, receta: Path, root: Path, huellas: dict) -> dict:
    aseg = recipe["aseguradora"]
    original = root / aseg / "original" / recipe["template"]
    salida = root / aseg / "con_marcadores" / archivo_plantilla(receta)
    fila = {"aseguradora": aseg, "receta": receta.name, "template": recipe["template"],
            "salida": salida.name, "marcas": len(recipe.get("marcas", []))}
    manual = recipe.get("marcado") == "manual"
    huella = huellas.get(salida.name)
    if original.is_file():
        fila["original_sha256"] = sha256_archivo(original)[:12]

    if not salida.is_file():
        fila["estado"] = "sin_salida"
        fila["detalle"] = ("receta manual sin su archivo marcado" if manual
                           else "corre insert_markers.py --recipe %s" % receta.as_posix())
        return fila
    if manual:
        if huella and huella.get("receta_sha256") != huella_receta(recipe):
            fila["estado"] = "desfasada"

            fila["detalle"] = ("la receta cambio despues de deducirla del archivo marcado:"
                               " si el .docx marcado es el nuevo, corre insert_markers.py"
                               " --from-template y despues --recipe %s (es --recipe quien"
                               " estampa la huella)" % receta.as_posix())
        else:
            fila["estado"] = "manual"
        return fila
    if not original.is_file():
        fila["estado"] = "sin_original"
        fila["detalle"] = "no existe %s" % original.as_posix()
        return fila
    if not huella:
        fila["estado"] = "sin_huella"
        fila["detalle"] = "sin entrada en %s: regenera para saber si esta al dia" % ARCHIVO_HUELLAS
        return fila

    cambios = []
    if huella.get("original_sha256") != sha256_archivo(original):
        cambios.append("el original cambio")
    if huella.get("receta_sha256") != huella_receta(recipe):
        cambios.append("la receta cambio")
    if cambios:
        fila["estado"] = "desfasada"
        fila["detalle"] = " y ".join(cambios) + " desde la ultima regeneracion"
    else:
        fila["estado"] = "al_dia"
    return fila


def run(args: argparse.Namespace) -> dict:
    root = Path(args.templates_root)
    recetas_dir = Path(args.recipes)
    if not root.is_dir():
        raise FileNotFoundError(f"No existe la raiz de plantillas: {root}")
    if not recetas_dir.is_dir():
        raise FileNotFoundError(f"No existe la carpeta de recetas: {recetas_dir}")

    filas, con_receta, producidas = [], set(), set()
    huellas_por_aseg: dict[str, dict] = {}
    for receta in sorted(recetas_dir.rglob("*.json")):
        recipe = _leer(receta)
        if not recipe.get("marcas") or not recipe.get("aseguradora"):
            continue
        aseg = recipe["aseguradora"]
        if args.aseguradora and aseg != args.aseguradora:
            continue
        if aseg not in huellas_por_aseg:
            huellas_por_aseg[aseg] = leer_huellas(root / aseg / "con_marcadores")
        fila = estado_de(recipe, receta, root, huellas_por_aseg[aseg])
        filas.append(fila)
        con_receta.add((aseg, recipe["template"]))
        producidas.add((aseg, fila["salida"]))
        if fila["estado"] in ROMPEN:
            log.warning("%s / %s: %s - %s", aseg, fila["salida"], fila["estado"],
                        fila.get("detalle", ""))

    sin_receta, huerfanas = [], []
    for carpeta in sorted(p for p in root.iterdir() if p.is_dir()):
        if args.aseguradora and carpeta.name != args.aseguradora:
            continue
        for p in sorted((carpeta / "original").glob("*")):
            if _marcable(p) and (carpeta.name, p.name) not in con_receta:
                sin_receta.append(f"{carpeta.name}/{p.name}")
        for p in sorted((carpeta / "con_marcadores").glob("*")):
            if _marcable(p) and (carpeta.name, p.name) not in producidas:
                huerfanas.append(f"{carpeta.name}/{p.name}")

    resumen: dict[str, int] = {}
    for f in filas:
        resumen[f["estado"]] = resumen.get(f["estado"], 0) + 1
    return {"ok": not any(f["estado"] in ROMPEN for f in filas),
            "recetas": filas, "originales_sin_receta": sin_receta,
            "salidas_huerfanas": huerfanas, "resumen": dict(sorted(resumen.items()))}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--templates-root", default="plantillas",
                   help="Raiz de las carpetas por aseguradora (default: plantillas)")
    p.add_argument("--recipes", default="execution/marcadores",
                   help="Carpeta de recetas (default: execution/marcadores)")
    p.add_argument("--aseguradora", help="Solo esta aseguradora")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception:
        log.exception("Fallo estado_plantillas")
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
