"""Lee documentos, contrasta evidencias y completa formatos de un expediente."""
import argparse
import json
import sys
import tempfile
from pathlib import Path

from _flujo import ejecutar


def argumentos():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("entrada", type=Path, help="Carpeta con documentos de un solo caso")
    p.add_argument("--perfil", type=Path, required=True, help="Reglas de extracción en JSON")
    p.add_argument("--formatos", type=Path, required=True, help="Carpeta con formatos DOCX y XLSX")
    p.add_argument("--salida", type=Path, required=True, help="Carpeta nueva para los resultados")
    p.add_argument("--decisiones", type=Path, help="Selección revisada de candidatos en JSON")
    p.add_argument("--ocr", metavar="IDIOMA", help="Idioma de Tesseract, por ejemplo spa")
    p.add_argument("--incluir-originales", action="store_true", help="Añade fuentes únicas al ZIP")
    return p.parse_args()


def procesar(args):
    args.entrada = args.entrada.resolve(strict=True)
    args.formatos = args.formatos.resolve(strict=True)
    if not args.entrada.is_dir() or not args.formatos.is_dir():
        raise ValueError("Entrada y formatos deben ser carpetas")
    salida = args.salida.absolute()
    if salida.exists() or salida.is_symlink():
        raise FileExistsError("Usa una carpeta de salida nueva")
    rutas = (args.entrada, args.formatos, salida.resolve())
    if any(a.is_relative_to(b) for i, a in enumerate(rutas) for j, b in enumerate(rutas) if i != j):
        raise ValueError("Usa carpetas independientes para entrada, formatos y salida")
    salida.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=salida.parent) as temporal:
        trabajo = Path(temporal) / "resultado"
        trabajo.mkdir()
        informe = ejecutar(args, trabajo)
        trabajo.rename(salida)
    return {**informe, "salida": str(args.salida)}


def main():
    args = argumentos()
    try:
        informe = procesar(args)
    except Exception as error:
        print(json.dumps({"estado": "error", "mensaje": str(error)}))
        return 1
    print(json.dumps(informe))
    return 0 if informe["estado"] == "completo" else 3


if __name__ == "__main__":
    sys.exit(main())
