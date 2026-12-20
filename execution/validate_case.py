"""Evalúa conflictos y requisitos para la política de revisión del expediente."""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

import _campos
from _case import project
from _scopes import ruta_canonica
from _rules import (BLOQUEAN_GUIADA, BLOQUEAN_IA, NOT_APPLICABLE, aplicar_decisiones,
                    copias_por_regla, evaluar, no_aplican, resolucion, tipo_de_tomador)
from _templates import grupos_de_plantillas, ruta_de_marcadores

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

POLITICAS = ("revision_ia", "revision_guiada")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--case", required=True, help="candidates.json de build_case.py")
    p.add_argument("--rules", required=True, help="Reglas versionadas (execution/rules/*.json)")
    p.add_argument("--policy", default=None, choices=POLITICAS,
                   help="Opcional: la politica sale del manifiesto. Si se pasa, tiene que"
                        " coincidir; para cambiarla, init_case.py --cambiar-politica.")
    p.add_argument("--tipo-tomador", choices=("persona_juridica", "persona_natural"),
                   default=None,
                   help="Por defecto se deriva del prefijo del RUC. Pasalo cuando no haya"
                        " un RUC unico en el expediente.")
    p.add_argument("--marcadores", action="append", default=[], metavar="RUTA",
                   help="Archivo de marcadores de una plantilla que este expediente va a"
                        " producir (execution/marcadores/<aseguradora>/<plantilla>.json)."
                        " Repetible. Con esto, solo bloquea un campo grave que ademas"
                        " alguna plantilla pide. Sin esto se exige el catalogo entero.")
    p.add_argument("--manifest", required=True,
                   help="case_manifest.json de init_case.py: da la politica de revision y"
                        " los marcadores de sus template_assignments.")
    p.add_argument("--marcadores-dir", default=str(Path(__file__).parent / "marcadores"),
                   help="Raiz de los marcadores, para --manifest.")
    p.add_argument("--decisions", default=None,
                   help="decisions.json escrito por apply_decisions.py. Nunca a mano.")
    p.add_argument("--out", required=True, help="Ruta del validation.json")
    p.add_argument("--review", default=None, help="Ruta del review.md legible")
    p.add_argument("--approved-out", default=None,
                   help="Escribe el JSON proyectado a la forma canonica de extracted.json")
    return p.parse_args()


def cargar(ruta: str, etiqueta: str) -> dict:
    path = Path(ruta)
    if not path.is_file():
        raise FileNotFoundError(f"No existe el JSON de {etiqueta}: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"El JSON de {etiqueta} no es valido ({path}): {exc}") from exc


def escribir_review(path: Path, case: dict, incidencias: list[dict], politica: str) -> None:
    lineas = [
        "# Revision del expediente",
        "",
        f"- Politica: `{politica}`",
        f"- Expediente: `{case.get('cliente_dir') or '?'}`",
        f"- Incidencias: {len(incidencias)}",
        "",
        "> Regenerado por `validate_case.py`. No editar a mano: las decisiones se guardan"
        " con `apply_decisions.py`.",
        "",
    ]
    if not incidencias:
        lineas.append("Sin incidencias. Todos los campos tienen un valor unico y valido.")
    for inc in incidencias:
        lineas.append(f"## {inc['field']} — {inc['type']}")
        lineas.append("")
        lineas.append(inc["message"])
        lineas.append("")
        campo = case.get("fields", {}).get(inc["field"]) or case.get("lists", {}).get(inc["field"], {})
        for i, cand in enumerate(campo.get("candidates", []), start=1):
            if "value" in cand:
                lineas.append(f"{i}. `{cand['value']}`  ({cand['id']})")
                for ev in cand.get("evidences", []):
                    pagina = f", pag. {ev['page']}" if ev.get("page") is not None else ""
                    lineas.append(f"   - {ev.get('source')}{pagina} — {ev.get('method')}")
                    if ev.get("evidence"):
                        lineas.append(f'     "{ev["evidence"]}"')
            else:
                lineas.append(f"{i}. lista de {cand.get('filas')} fila(s)"
                              f" via {cand.get('method')}  ({cand['id']})")
        lineas.append("")
        lineas.append("Acciones: elegir un candidato, ingresar otro valor, o marcar pendiente.")
        lineas.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    log.info("Escrito %s", path)


def politica_del_manifiesto(manifiesto: dict, policy_cli: str | None) -> str:
    politica = manifiesto.get("review_policy")
    if politica not in POLITICAS:
        raise ValueError(f"El manifiesto no trae una politica de revision valida"
                         f" (review_policy={politica!r}): rehazlo con init_case.py.")
    if policy_cli and policy_cli != politica:
        raise ValueError(f"--policy {policy_cli} no coincide con la del manifiesto ({politica});"
                         " la politica se cambia con init_case.py --cambiar-politica, que la"
                         " deja en policy_history.")
    return politica


def run(args: argparse.Namespace) -> dict:
    case = cargar(args.case, "expediente")
    rules = cargar(args.rules, "reglas")
    manifiesto = cargar(args.manifest, "manifiesto")
    args.policy = politica_del_manifiesto(manifiesto, args.policy)
    log.info("Politica: %s (la del manifiesto)", args.policy)

    tipo = args.tipo_tomador or tipo_de_tomador(case)
    if tipo is None:
        raise ValueError(
            "No se pudo derivar el tipo de tomador: no hay un `tomador.ruc` unico en el"
            " expediente. Pasa --tipo-tomador explicitamente, o resuelve antes el conflicto"
            " del RUC (que es probablemente lo que hay que mirar).")
    log.info("Tipo de tomador: %s%s", tipo, "" if args.tipo_tomador else " (derivado del RUC)")

    marcadores = [Path(m) for m in args.marcadores]
    for asig in manifiesto.get("template_assignments", []):
        marcadores.append(ruta_de_marcadores(args.marcadores_dir, asig["insurer"],
                                             asig["template"]))
    grupos = grupos_de_plantillas(marcadores) if marcadores else None
    if grupos is None:
        log.warning("El manifiesto no asigna ninguna plantilla: se exige el catalogo entero"
                    " de campos graves, no lo que piden las plantillas de este expediente.")
    else:
        log.info("%d plantilla(s), %d grupo(s) de campos pedidos", len(marcadores), len(grupos))

    estados, incidencias = evaluar(case, rules, tipo, grupos)

    manuales: dict = {}
    decisiones = por_campo = 0
    if args.decisions and Path(args.decisions).is_file():
        doc = cargar(args.decisions, "decisiones")
        decisiones = len(doc.get("decisions", {}))
        por_campo = sum(1 for d in doc.get("decisions", {}).values() if d.get("via") == "field")
        estados, incidencias, manuales = aplicar_decisiones(case, estados, incidencias, doc)
        log.info("Aplicadas %d decision(es) de %s", decisiones, args.decisions)
    elif args.decisions:
        log.info("Todavia no hay decisiones en %s", args.decisions)

    from _rules import validar_vigencia
    incidencias.extend(validar_vigencia(case, estados, manuales))

    automaticos = no_aplican(case, estados, rules, grupos, manuales, tipo_tomador=tipo)
    if automaticos:
        log.info("No aplican (salen en blanco): %s", ", ".join(sorted(automaticos)))

    derivados = copias_por_regla(case, estados, rules, grupos, manuales)
    if derivados:
        log.info("Copiados por regla del perfil: %s", ", ".join(sorted(derivados)))
        manuales = {**derivados, **manuales}

    resuelta = resolucion(estados, args.policy)

    en_blanco = {ruta: e.get("auto") or "decision humana: no aplica"
                 for ruta, e in estados.items() if e["status"] == NOT_APPLICABLE}

    bloq_ia = [i for i in incidencias if i["type"] in BLOQUEAN_IA]
    bloq_guiada = [i for i in incidencias if i["type"] in BLOQUEAN_GUIADA]

    validation = {
        "schema_version": 1,
        "cliente_dir": case.get("cliente_dir"),
        "rules_version": rules.get("version"),
        "policy": args.policy,
        "tipo_tomador": tipo,

        "plantillas": sorted(f"{m.parent.name}/{m.stem}" for m in marcadores) or None,

        "can_generate_ai_review_draft": True,
        "can_generate_reviewed_draft": len(bloq_guiada) == 0,
        "blocking_issues": len(bloq_guiada if args.policy == "revision_guiada" else bloq_ia),
        "decisiones_aplicadas": decisiones,

        "decisiones_por_campo": por_campo,
        "campos_que_saldran_falta": sorted(
            r for r, e in estados.items()
            if r not in resuelta and r not in manuales
            and e["status"] != "not_applicable" and not _campos.solo_decision(r)),

        "faltas_aceptadas": sorted(r for r, e in estados.items()
                                   if e["status"] == "accepted_missing"),

        "no_aplican": en_blanco,
        "estados": estados,
        "issues": incidencias,
        "resolucion": resuelta,
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(validation, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Escrito %s", out)

    if args.review:
        escribir_review(Path(args.review), case, incidencias, args.policy)

    puede = (validation["can_generate_reviewed_draft"]
             if args.policy == "revision_guiada" else True)

    aprobado = None
    if args.approved_out and puede:
        dudosas = {r: e["celdas_dudosas"] for r, e in estados.items() if e.get("celdas_dudosas")}

        defaults = rules.get("defaults_perfil") or {}
        aceptadas = {r: "decision humana: falta aceptada" for r, e in estados.items()
                     if e["status"] == "accepted_missing"
                     and (r.startswith("consorcio.") or ruta_canonica(r) in defaults)}
        proyectado = project(case, resuelta, manuales, en_blanco, dudosas, aceptadas)
        aprobado = Path(args.approved_out)
        aprobado.parent.mkdir(parents=True, exist_ok=True)
        aprobado.write_text(json.dumps(proyectado, ensure_ascii=False, indent=2),
                            encoding="utf-8")
        log.info("Escrito %s", aprobado)
    elif args.approved_out:
        log.error("No se escribe %s: en revision_guiada quedan %d incidencia(s) sin"
                  " resolver.", args.approved_out, len(bloq_guiada))

    return {
        "ok": puede,
        "policy": args.policy,
        "tipo_tomador": tipo,
        "out": str(out),
        "review": args.review,
        "approved": str(aprobado) if aprobado else None,
        "campos": len(estados),
        "escribibles": len(resuelta) + len(manuales),
        "decisiones_aplicadas": decisiones,
        "decisiones_por_campo": por_campo,
        "faltas": len(validation["campos_que_saldran_falta"]),
        "no_aplican": len(en_blanco),
        "issues": len(incidencias),
        "blocking_issues": validation["blocking_issues"],
        "can_generate_ai_review_draft": validation["can_generate_ai_review_draft"],
        "can_generate_reviewed_draft": validation["can_generate_reviewed_draft"],
    }


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception:
        log.exception("Fallo la validacion del expediente")
        return 1
    print(json.dumps(result, ensure_ascii=False))
    if not result["ok"]:
        log.error("revision_guiada: %d incidencia(s) bloqueante(s). Mira %s y resuelvelas"
                  " antes de llenar.", result["blocking_issues"], result["review"] or result["out"])
        return 2
    if result["faltas"]:

        log.warning("El borrador saldra con %d campo(s) en [FALTA].", result["faltas"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
