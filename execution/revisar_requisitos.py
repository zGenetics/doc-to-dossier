"""Contrasta un inventario con un perfil local de requisitos."""
import argparse
import datetime as dt
import json
import logging
import os
import sys
from pathlib import Path

import _requisitos as req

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
    p.add_argument("--inventario", required=True, help="inventario_documentos.json del expediente")
    p.add_argument("--case", required=True, help="candidates.json del expediente (build_case.py)")
    p.add_argument("--out", required=True, help="Archivo JSON donde se escribe el checklist completo")
    p.add_argument("--tipo-tomador", required=True,
                   choices=["persona_natural", "persona_juridica", "consorcio"])
    p.add_argument("--fecha", default=None, help="Fecha de la corrida, AAAA-MM-DD (default: hoy)")
    p.add_argument("--aseguradora", action="append", default=[],
                   help="Aseguradora elegida (repetible): fija el umbral de la DJ por socio")
    p.add_argument("--participante", action="append", default=[],
                   help="Empresa de un consorcio: id=RUC=Razón social (repetible)")
    p.add_argument("--documento", action="append", default=[],
                   help="De quién es un archivo: archivo=id del participante (o =comun); repetible."
                        " Lo que no aparece es común.")
    p.add_argument("--perfil", default=None,
                   help=f"Perfil de requisitos (default: {req.PERFIL_DEFECTO.name})")
    return p.parse_args()


def _participantes(valores: list[str]) -> list[dict]:
    salida = []
    for v in valores:
        partes = v.split("=", 2)
        if len(partes) != 3 or not partes[0].strip():
            raise ValueError(f"--participante {v!r}: se espera id=RUC=Razón social")
        pid, ruc, nombre = (x.strip() for x in partes)
        salida.append({"id": pid, "ruc": req._digitos(ruc) or None, "nombre": nombre or None,
                       "prefijo": f"participants.{pid}."})
    return salida


def _documentos(valores: list[str]) -> dict[str, str]:
    salida = {}
    for v in valores:
        archivo, sep, dueno = v.rpartition("=")
        if not sep or not archivo.strip() or not dueno.strip():
            raise ValueError(f"--documento {v!r}: se espera archivo=participante")
        salida[archivo.strip()] = dueno.strip()
    return salida


def run(args: argparse.Namespace) -> dict:
    inventario_path, case_path = Path(args.inventario), Path(args.case)
    for p in (inventario_path, case_path):
        if not p.is_file():
            raise FileNotFoundError(f"No existe {p}")
    perfil = req.cargar_perfil(args.perfil)
    hoy = dt.date.fromisoformat(args.fecha) if args.fecha else dt.date.today()
    participantes = _participantes(args.participante)
    if args.tipo_tomador == "consorcio" and not participantes:
        raise ValueError("Un consorcio necesita al menos un --participante")
    if participantes and args.tipo_tomador != "consorcio":
        raise ValueError("--participante solo vale con --tipo-tomador consorcio")
    resultado = req.evaluar(
        json.loads(inventario_path.read_text(encoding="utf-8")),
        json.loads(case_path.read_text(encoding="utf-8")),
        perfil, hoy, args.tipo_tomador, participantes or None, _documentos(args.documento),
        args.aseguradora)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, out)
    r = resultado["resumen"]
    log.info("%d por pedir, %d por verificar, %d presentes; escrito %s", r["por_pedir"],
             r["verificar"], r["presentes"], out)
    return {"ok": True, "formato": resultado["formato"], "perfil": resultado["perfil"],
            "out": str(out), "resumen": r}


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception as exc:
        log.exception("Falló el checklist de requisitos")

        log.error("%s", exc)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
