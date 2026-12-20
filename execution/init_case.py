"""Define participantes, política de revisión y formatos de un expediente."""
import argparse
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

import _requisitos
import _scopes
import _socios
import _templates
import _seleccion_formatos

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

SCHEMA_VERSION = 1
POLITICAS = ("revision_ia", "revision_guiada")
CLAVES = ("scope", "insurer", "template")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--client-dir", required=True, help="Carpeta del expediente")
    p.add_argument("--policy", required=True, choices=POLITICAS,
                   help="Define la revisión del expediente antes de procesarlo.")
    p.add_argument("--assignment", action="append", default=[], metavar="scope=..,insurer=..,template=..",
                   help="Una salida prevista. Repetible.")

    p.add_argument("--adicional", action="append", default=[],
                   metavar="scope=..,insurer=..,template=..",
                   help="Formato adicional explícito. Repetible.")

    p.add_argument("--representante-comun", default=None, metavar="ID",
                   help="Participante que representa al consorcio. Solo entonces el ambito"
                        " `consorcio` hereda de el los datos de contacto de"
                        " _scopes.HERENCIA_CONSORCIO; sin esto no hereda nada. Sale del"
                        " contrato de consorcio, no se deduce.")
    p.add_argument("--cambiar-politica", action="store_true",
                   help="Permite cambiar la review_policy de un manifiesto ya creado."
                        " Queda registrado en policy_history con fecha.")
    p.add_argument("--case", default=None,
                   help="candidates.json de build_case.py para el ámbito socios.")

    p.add_argument("--perfil", default=None,
                   help="Perfil de requisitos con el umbral de la DJ por socio (default:"
                        " execution/rules/requisitos_expediente_v1.json)")
    p.add_argument("--out", required=True, help="Ruta del case_manifest.json")
    return p.parse_args()


SOCIOS = "socios"


def es_de_socios(scope: str) -> bool:
    return scope == SOCIOS or scope.startswith(SOCIOS + ":")


def expandir_socios(pedidas: list[dict], case: dict | None, perfil: dict) -> list[dict]:
    salida = []
    for a in pedidas:
        if not es_de_socios(a["scope"]):
            salida.append(a)
            continue
        if case is None:
            raise ValueError(f"La asignacion {a['scope']},{a['insurer']},{a['template']} necesita"
                             " --case (candidates.json): de ahi salen los socios.")
        part = a["scope"].split(":", 1)[1] if ":" in a["scope"] else _scopes.TOMADOR
        prefijo = "" if part == _scopes.TOMADOR else f"{_scopes.PREFIJO_PARTICIPANTE}.{part}."
        for sid in _socios.socios_con_dj(case, prefijo, a["insurer"], perfil):
            scope = f"persona:{part}/{sid}"
            salida.append({**a, "id": _scopes.ident(scope, a["insurer"], a["template"]),
                           "scope": scope})
    return salida


def parse_assignment(texto: str) -> dict:
    partes = {}
    for trozo in texto.split(","):
        if "=" not in trozo:
            raise ValueError(f"Asignacion mal formada: {texto!r}."
                             " Formato: scope=..,insurer=..,template=..")
        clave, _, valor = trozo.partition("=")
        partes[clave.strip()] = valor.strip()

    faltan = [c for c in CLAVES if not partes.get(c)]
    if faltan:
        raise ValueError(f"A la asignacion {texto!r} le faltan: {', '.join(faltan)}")
    sobran = [c for c in partes if c not in CLAVES]
    if sobran:
        raise ValueError(f"Claves no reconocidas en {texto!r}: {', '.join(sobran)}")

    if not es_de_socios(partes["scope"]):
        _scopes.partes(partes["scope"])

    ident = _scopes.ident(partes["scope"], partes["insurer"], partes["template"])
    return {"id": ident, **{c: partes[c] for c in CLAVES}}


def run(args: argparse.Namespace) -> dict:
    client_dir = Path(args.client_dir)
    if not client_dir.is_dir():
        raise FileNotFoundError(f"No existe la carpeta del expediente: {client_dir}")

    pedidas = [parse_assignment(a) for a in args.assignment]
    case = None
    if getattr(args, "case", None):
        case_path = Path(args.case)
        if not case_path.is_file():
            raise FileNotFoundError(f"No existe el expediente --case: {case_path}")
        case = json.loads(case_path.read_text(encoding="utf-8"))

    pedidas += [{**parse_assignment(a), "pedido_explicito": True}
                for a in getattr(args, "adicional", [])]
    asignaciones = list(pedidas)
    _seleccion_formatos.comprobar(asignaciones, Path(__file__).parent / "marcadores")
    if any(es_de_socios(a["scope"]) for a in pedidas):
        asignaciones = expandir_socios(asignaciones, case,
                                       _requisitos.cargar_perfil(getattr(args, "perfil", None)))
    ids = [a["id"] for a in asignaciones]
    repetidos = sorted({i for i in ids if ids.count(i) > 1})
    if repetidos:
        raise ValueError(f"Dos asignaciones producen el mismo id: {', '.join(repetidos)}."
                         " Cada salida tiene que ser distinguible.")
    if not asignaciones:
        log.warning("Sin --assignment: el manifiesto solo fijara la politica de revision.")

    if args.representante_comun:
        ambitos = {a["scope"] for a in asignaciones}
        if _scopes.NS_CONSORCIO not in ambitos:
            log.warning("Se declaro representante_comun=%s pero ninguna asignacion es de"
                        " ambito `consorcio`: la herencia no se va a usar.",
                        args.representante_comun)
        participantes = {_scopes.partes(s)["participante"] for s in ambitos}
        participantes.discard(None)
        if participantes and args.representante_comun not in participantes:
            raise ValueError(
                f"El representante comun {args.representante_comun!r} no es ninguno de los"
                f" participantes con asignaciones: {', '.join(sorted(participantes))}."
                " El consorcio solo puede heredar de un miembro del expediente.")

    out = Path(args.out)
    ahora = datetime.now().astimezone().isoformat(timespec="seconds")
    manifiesto = {
        "schema_version": SCHEMA_VERSION,
        "cliente_dir": str(client_dir),
        "review_policy": args.policy,
        "created_at": ahora,
        "policy_history": [{"policy": args.policy, "at": ahora}],
        "template_assignments": asignaciones,
    }

    if asignaciones != pedidas:

        manifiesto["solicitadas"] = [{c: a[c] for c in CLAVES} for a in pedidas]
    if args.representante_comun:
        manifiesto["representante_comun"] = args.representante_comun
    cambio_politica = False

    if out.is_file():
        previo = json.loads(out.read_text(encoding="utf-8"))
        manifiesto["created_at"] = previo.get("created_at", ahora)
        manifiesto["policy_history"] = previo.get("policy_history", [])
        anterior = previo.get("review_policy")
        if anterior and anterior != args.policy:
            if not args.cambiar_politica:
                raise ValueError(
                    f"El expediente ya esta en {anterior!r} y se pidio {args.policy!r}."
                    " La politica se elige antes de leer y es fija; para cambiarla a"
                    " conciencia pasa --cambiar-politica.")
            manifiesto["policy_history"].append({"policy": args.policy, "at": ahora,
                                                 "anterior": anterior})
            cambio_politica = True
            log.warning("Politica cambiada de %s a %s", anterior, args.policy)
        elif not manifiesto["policy_history"]:
            manifiesto["policy_history"] = [{"policy": args.policy, "at": ahora}]

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifiesto, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Escrito %s", out)

    return {
        "ok": True,
        "out": str(out),
        "cliente_dir": str(client_dir),
        "review_policy": args.policy,
        "cambio_politica": cambio_politica,
        "assignments": len(asignaciones),
        "assignment_ids": ids,
        "ambitos": sorted({a["scope"] for a in asignaciones}),
        "socios": sorted({a["scope"] for a in asignaciones if a["scope"].startswith("persona:")}),
        "representante_comun": args.representante_comun,
    }


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception as exc:

        log.exception("Traza del fallo")
        log.error("%s", exc)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
