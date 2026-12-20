"""Exporta los datos iniciales de una oferta para revisión."""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

from _archivos import escribir_json
from _captacion_inicial import construir


def run(args):
    origen = Path(args.dir).resolve()
    anexo = json.loads((origen / "anexo1.json").read_text(encoding="utf-8-sig"))
    promesa_path = origen / "promesa.json"
    promesa = None
    aviso = None
    if promesa_path.exists():
        try:
            promesa = json.loads(promesa_path.read_text(encoding="utf-8-sig"))
        except (ValueError, UnicodeError):
            aviso = "promesa.json ilegible: se exportan solo los datos del Anexo 1."
    resultado = construir(anexo, promesa)
    if aviso:
        resultado["avisos"].append(aviso)
        resultado["texto"] += f"\nAviso: {aviso}\n"
    destino = Path(args.out_dir).resolve() if args.out_dir else origen
    destino.mkdir(parents=True, exist_ok=True)
    txt = destino / "captacion_inicial.txt"
    resultado.update(txt=str(txt), json=str(destino / "captacion_inicial.json"))
    temporal = txt.with_name(txt.name + ".tmp")
    temporal.write_text(resultado["texto"], encoding="utf-8", newline="\n")
    os.replace(temporal, txt)
    escribir_json(destino / "captacion_inicial.json", resultado, indent=2)
    return resultado


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", required=True, help="Carpeta que contiene anexo1.json y, si existe, promesa.json")
    parser.add_argument("--out-dir", help="Destino; por defecto, la carpeta de captación")
    args = parser.parse_args()
    try:
        resultado = run(args)
    except Exception as exc:
        logging.exception("No se pudo preparar la captación inicial")
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(resultado, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
