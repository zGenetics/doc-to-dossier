"""Clasifica tramos del texto extraído y enumera las páginas pendientes de clasificar."""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

import _clasificar_documentos as clasificar

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)


sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--texto-dir", required=True, help="Carpeta del volcado: index.json y un .txt por documento")
    p.add_argument("--out", required=True, help="Archivo JSON donde se escribe el inventario completo")
    p.add_argument("--reglas", default=None,
                   help=f"Reglas de tipos de documento (default: {clasificar.REGLAS_DEFECTO.name})")
    return p.parse_args()


def run(args: argparse.Namespace) -> dict:
    reglas = clasificar.cargar_reglas(args.reglas)
    inventario = clasificar.inventario(args.texto_dir, reglas)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(inventario, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, out)
    r = inventario["resumen"]
    log.info("%d documento(s), %d página(s), %d sin reconocer; escrito %s", r["documentos"],
             r["paginas"], r["paginas_sin_clasificar"], out)
    return {"ok": True, "formato": inventario["formato"], "reglas": inventario["reglas"],
            "out": str(out), "resumen": r}


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception as exc:
        log.exception("Falló el inventario de documentos")

        log.error("%s", exc)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
