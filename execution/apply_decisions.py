"""Registra una decisión de revisión con motivo y origen para un campo o una incidencia."""
import argparse
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

import _campos
import _scopes
from _rules import ACCIONES, _fallo_de_formato

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

SCHEMA_VERSION = 1


ACCIONES_POR_CAMPO = ("enter_value", "not_applicable", "accept_missing")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--case", required=True, help="candidates.json de build_case.py")
    p.add_argument("--validation", required=True, help="validation.json de validate_case.py")
    p.add_argument("--rules", required=True, help="Reglas versionadas (execution/rules/*.json)")
    p.add_argument("--decisions", required=True,
                   help="decisions.json a crear o actualizar. Es una ENTRADA del pipeline:"
                        " va junto al expediente, no en .tmp/")
    sobre = p.add_mutually_exclusive_group(required=True)
    sobre.add_argument("--issue", help="Id de la incidencia a decidir")
    sobre.add_argument("--field",
                       help="Ruta del expediente sobre la que aportar un dato sin incidencia"
                            " (tomador.telefono, participants.02.tomador.telefono,"
                            " cobertura.tipo_fianza). Solo enter_value, not_applicable o"
                            " accept_missing.")
    p.add_argument("--action", required=True, choices=ACCIONES)
    p.add_argument("--candidate-id", default=None, help="Para select_candidate")
    p.add_argument("--value", default=None, help="Para enter_value")
    p.add_argument("--value-json-file", default=None,
                   help="JSON de filas de personas para enter_value; alternativo a --value.")
    p.add_argument("--replace-field-decisions", action="store_true",
                   help="Sustituir decisiones previas del campo solo después de validar el valor; conserva historial.")
    p.add_argument("--source", default=None,
                   help="Con --field enter_value: de donde sale el dato (correo del cliente,"
                        " indicacion de la jefa). Queda como `source` de la hoja aprobada.")
    p.add_argument("--decided-by", required=True,
                   help="Quien decide. Un identificador local; no se asume el del sistema.")
    p.add_argument("--reason", required=True,
                   help="Por que. Es lo que distingue una aprobacion de un dato inferido.")
    return p.parse_args()


def cargar(ruta: str, etiqueta: str) -> dict:
    path = Path(ruta)
    if not path.is_file():
        raise FileNotFoundError(f"No existe el JSON de {etiqueta}: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"El JSON de {etiqueta} no es valido ({path}): {exc}") from exc


def clave_de(args: argparse.Namespace) -> str:
    return args.issue if args.issue else f"field:{args.field.strip()}"


def _con_defaults(args: argparse.Namespace) -> argparse.Namespace:
    for nombre in ("issue", "field", "source", "candidate_id", "value", "value_json_file", "replace_field_decisions"):
        if not hasattr(args, nombre):
            setattr(args, nombre, None)
    return args


def validar_campo(ruta: str, case: dict, validation: dict, catalogo: dict, permitir_lista: bool = False) -> list[str]:
    ruta = ruta.strip()
    if not _campos.conocida(ruta, catalogo):
        raise ValueError(f"--field {ruta!r}: {_campos.explicar(ruta, catalogo)}")
    ns, campo = _campos.partir(ruta)
    lista_entera = campo is None and _campos.es_lista(ns, catalogo)
    if (campo is None or _campos.es_lista(ns, catalogo)) and not (permitir_lista and lista_entera):
        raise ValueError(f"--field {ruta!r}: una lista no se aporta por linea de comandos;"
                         " va entera en el expediente (build_case.py).")

    rutas = list(case.get("fields", {})) + list(case.get("lists", {}))
    pid = _scopes.participante_de(ruta)
    if pid is not None:
        trozos = ruta.split(".")
        persona = trozos[3] if len(trozos) > 4 and trozos[2] == _scopes.PREFIJO_PERSONA else None
        scope = f"persona:{pid}/{persona}" if persona else f"participant:{pid}"
        _scopes.comprobar_existe(scope, rutas)
    elif ruta.startswith(_scopes.PREFIJO_PARTICIPANTE + "."):
        raise ValueError(f"--field {ruta!r}: ruta de participante mal formada.")
    elif ruta.startswith(_scopes.PREFIJO_PERSONA + "."):

        _scopes.comprobar_existe(f"persona:{_scopes.TOMADOR}/{ruta.split('.')[1]}", rutas)
    abiertas = [i["id"] for i in validation.get("issues", []) if i.get("field") == ruta]
    if abiertas:
        raise ValueError(f"{ruta} tiene una incidencia abierta: decidela con --issue"
                         f" {abiertas[0]}, no con --field.")
    if lista_entera and ruta not in case.get("lists", {}):
        raise ValueError(f"--field {ruta!r}: la lista no está en el expediente")
    campo_case = case.get("fields", {}).get(ruta) or case.get("lists", {}).get(ruta) or {}
    return sorted(c["id"] for c in campo_case.get("candidates", []))


def validar(args: argparse.Namespace, case: dict, validation: dict, rules: dict,
            catalogo: dict | None = None) -> dict:

    args = _con_defaults(args)
    if not args.issue and not args.field:
        raise ValueError("Hace falta --issue o --field.")
    if not args.reason.strip():
        raise ValueError("--reason no puede estar vacio.")
    if args.value_json_file and args.action != "enter_value":
        raise ValueError("--value-json-file solo acompaña a enter_value.")

    if args.issue:
        if args.source:
            raise ValueError("--source solo va con --field.")
        issue = next((i for i in validation.get("issues", []) if i["id"] == args.issue), None)
        if issue is None:
            conocidas = ", ".join(i["id"] for i in validation.get("issues", [])) or "ninguna"
            raise ValueError(f"La incidencia {args.issue!r} no esta en el validation.json."
                             f" Incidencias abiertas: {conocidas}")
        ruta = issue["field"]
        entrada = {"field": ruta, "action": args.action,
                   "decided_by": args.decided_by, "reason": args.reason.strip()}
    else:
        if args.action not in ACCIONES_POR_CAMPO:
            raise ValueError(f"{args.action} es sobre una incidencia (usa --issue). Con"
                             f" --field: {', '.join(ACCIONES_POR_CAMPO)}.")
        ruta = args.field.strip()
        vistos = validar_campo(ruta, case, validation, catalogo or _campos.cargar(),
                               permitir_lista=args.action == "accept_missing" or bool(args.value_json_file))
        entrada = {"field": ruta, "action": args.action, "via": "field",
                   "candidates_seen": vistos,
                   "decided_by": args.decided_by, "reason": args.reason.strip()}
        if args.source and args.source.strip():
            if args.action != "enter_value":
                raise ValueError("--source solo acompana a enter_value.")
            entrada["source"] = args.source.strip()

    if args.action == "select_candidate":
        if not args.candidate_id:
            raise ValueError("select_candidate necesita --candidate-id.")
        campo = case.get("fields", {}).get(ruta) or case.get("lists", {}).get(ruta, {})
        disponibles = [c["id"] for c in campo.get("candidates", [])]
        if args.candidate_id not in disponibles:
            raise ValueError(
                f"El candidato {args.candidate_id!r} no esta en {ruta}."
                f" Candidatos del expediente: {', '.join(disponibles) or 'ninguno'}")
        entrada["candidate_id"] = args.candidate_id

    elif args.action == "enter_value":
        if args.value_json_file:
            if args.value is not None:
                raise ValueError("Usa --value o --value-json-file, no ambos.")
            from _listas_manuales import validar as validar_filas
            entrada["value"] = validar_filas(ruta, cargar(args.value_json_file, "filas manuales"), catalogo)
            return entrada
        if args.value is None or not args.value.strip():
            raise ValueError("enter_value necesita un --value no vacio.")
        valor = args.value.strip()
        canonica = _scopes.ruta_canonica(ruta)
        regla = rules.get("formato", {}).get(canonica, {})
        if _fallo_de_formato(regla, valor, canonica):

            raise ValueError(f"El valor {valor!r} no pasa la regla de {ruta}:"
                             f" {regla.get('mensaje', 'formato invalido')}")
        entrada["value"] = valor

    elif args.candidate_id or args.value or args.value_json_file:
        raise ValueError(f"{args.action} no admite --candidate-id ni --value.")

    return entrada


def run(args: argparse.Namespace) -> dict:
    args = _con_defaults(args)
    case = cargar(args.case, "expediente")
    validation = cargar(args.validation, "validacion")
    rules = cargar(args.rules, "reglas")
    if args.replace_field_decisions:
        if args.action != "enter_value":
            raise ValueError("La sustitución atómica solo acompaña a enter_value.")
        validation = dict(validation)
        validation["issues"] = [i for i in validation.get("issues", [])
                                if i.get("type") not in ("decision_obsoleta", "decision_duplicada")]

    entrada = validar(args, case, validation, rules)
    clave = clave_de(_con_defaults(args))

    path = Path(args.decisions)
    doc = {"schema_version": SCHEMA_VERSION, "decisions": {}}
    if path.is_file():
        doc = cargar(args.decisions, "decisiones")
        doc.setdefault("decisions", {})

    previa = doc["decisions"].get(clave)
    comparables = {k: v for k, v in entrada.items()}
    if previa and {k: v for k, v in previa.items() if k != "decided_at"} == comparables:

        entrada["decided_at"] = previa["decided_at"]
        cambio = False
    else:
        entrada["decided_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        cambio = True

    if args.replace_field_decisions and cambio:
        anteriores = [(k, v) for k, v in doc["decisions"].items() if v.get("field") == entrada["field"]]
        for key, decision in anteriores:
            doc.setdefault("retired_decisions", []).append({**decision, "previous_key": key,
                "retired_at": entrada["decided_at"], "retired_by": args.decided_by,
                "retired_reason": "Sustituida tras validar un nuevo valor manual"})
            del doc["decisions"][key]
    doc["decisions"][clave] = entrada
    path.parent.mkdir(parents=True, exist_ok=True)
    temporal = path.with_suffix(path.suffix + ".tmp")
    temporal.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    temporal.replace(path)
    log.info("%s %s en %s", "Escrita" if cambio else "Sin cambios,", clave, path)

    return {
        "ok": True,
        "decisions": str(path),
        "issue": args.issue,
        "clave": clave,
        "field": entrada["field"],
        "action": entrada["action"],
        "cambio": cambio,
        "decisiones_totales": len(doc["decisions"]),

        "siguiente_paso": "volver a correr validate_case.py con --decisions",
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
