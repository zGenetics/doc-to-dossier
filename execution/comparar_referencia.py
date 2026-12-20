"""Compara el expediente revisado con los textos de referencia locales."""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

import _comparar

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--approved", required=True,
                   help="approved.json del expediente (o extracted_regex.json: son isomorfos)")
    p.add_argument("--referencia", action="append", required=True, metavar="DIR",
                   help="Carpeta con los .txt del volcado de una referencia, recorrida"
                        " recursivamente. Repetible.")
    p.add_argument("--con-valores", action="store_true",
                   help="Incluir el valor de cada campo en el informe. Contiene PII:"
                        " usalo para mirar en local, no para pegar en ningun sitio.")
    p.add_argument("--out", help="Escribir tambien el informe a este archivo")
    return p.parse_args()


def cargar_referencias(dirs: list[str]) -> list[dict]:
    docs = []
    for d in dirs:
        base = Path(d)
        if not base.is_dir():
            raise NotADirectoryError(f"No es una carpeta: {d}")
        encontrados = sorted(base.rglob("*.txt"))
        if not encontrados:
            log.warning("%s no tiene ningun .txt", d)
        for txt in encontrados:
            nombre = str(txt.relative_to(base)).replace("\\", "/")
            docs.append(_comparar.indexar(nombre, txt.read_text(encoding="utf-8")))
    if not docs:
        raise ValueError(
            "Ninguna carpeta de --referencia tiene .txt. Vuelca los PDF primero con"
            " dump_client_text.py --client-dir <carpeta de referencias> --out-dir <dir>")
    return docs


def run(args: argparse.Namespace) -> dict:
    approved = json.loads(Path(args.approved).read_text(encoding="utf-8"))
    docs = cargar_referencias(args.referencia)
    log.info("%d documentos de referencia indexados", len(docs))

    informe = _comparar.informe(approved, docs, con_valores=args.con_valores)
    informe["approved"] = args.approved
    log.info("%d/%d campos comparables coinciden (%s)", informe["coinciden"],
             informe["campos_comparables"], informe["cobertura"])
    ausentes = [c["campo"] for c in informe["campos"] if c["estado"] == _comparar.AUSENTE]
    if ausentes:
        log.info("Sin rastro en la referencia: %s", ", ".join(ausentes))
    return informe


def main() -> int:
    args = parse_args()
    try:
        informe = run(args)
    except Exception:
        log.exception("Fallo la comparacion")
        return 1
    if args.out:
        destino = Path(args.out)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(json.dumps(informe, ensure_ascii=False, indent=2),
                           encoding="utf-8")
        log.info("Informe escrito en %s", destino)
    print(json.dumps(informe, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
