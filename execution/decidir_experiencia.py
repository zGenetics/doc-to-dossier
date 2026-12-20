"""Registra la inclusión o exclusión de una experiencia documentada."""
import argparse
import datetime as dt
import json
import logging
import os
import sys
from pathlib import Path

import _decisiones_experiencia
from _listas import MOVER, OTRA_LISTA
from _sustento import EN_EJECUCION, EXPERIENCIA

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

ACCIONES = ("incluir", "dejar_fuera", "pedir", "provisional", "a_experiencia", "a_en_ejecucion",
            "quitar")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--case", required=True, help="candidates.json de build_case.py")
    p.add_argument("--decisiones", required=True,
                   help="experiencias.json a crear o actualizar. Es una ENTRADA del pipeline:"
                        " va junto al expediente, no en .tmp/")
    p.add_argument("--lista",
                   help="Ruta de la lista en el expediente (experiencia_ejecutadas,"
                        " participants.02.experiencia_ejecutadas)")
    p.add_argument("--fila", help="`id` de la obra en revision.filas (su `_id`)")
    p.add_argument("--accion", choices=ACCIONES)
    p.add_argument("--seleccion-manual", help="JSON con activada y listas de ids/huella; conserva las decisiones de sustento")
    p.add_argument("--validation", help="Validación actual, necesaria para cambiar de modo de selección")
    p.add_argument("--decided-by", required=True,
                   help="Quien decide. Un identificador local; no se asume el del sistema.")
    p.add_argument("--reason", required=True, help="Por que. Se imprime en el reporte.")
    return p.parse_args()


def _filas(case: dict, lista: str) -> list[dict]:
    entrada = case.get("lists", {}).get(lista) or {}
    return [f for c in entrada.get("candidates", []) for f in (c.get("revision") or {}).get("filas", [])]


def lista_hermana(lista: str) -> str:
    base = lista.split(".")[-1]
    return lista[: -len(base)] + OTRA_LISTA[base]


def fila_de_revision(case: dict, lista: str, fila_id: str, datos: dict) -> tuple[dict, bool]:
    base = lista.split(".")[-1]
    if base not in (EXPERIENCIA, EN_EJECUCION):
        raise ValueError(f"Solo se decide sobre {EXPERIENCIA} u {EN_EJECUCION}; vino {lista!r}")
    hermana = lista_hermana(lista)
    if lista not in case.get("lists", {}) and hermana not in case.get("lists", {}):
        raise ValueError(f"El expediente no tiene la lista {lista!r}."
                         f" Hay: {', '.join(sorted(case.get('lists', {}))) or 'ninguna'}")
    for fila in _filas(case, lista):
        if fila.get("id") == fila_id:
            return fila, False
    movida = (datos["filas"].get(_decisiones_experiencia.clave(hermana, fila_id)) or {}).get("accion")
    if movida in MOVER and MOVER[movida][1] == base:
        for fila in _filas(case, hermana):
            if fila.get("id") == fila_id:
                return {**fila, **(fila.get("como_otra") or {}), "lista": base}, True
    raise ValueError(f"La obra {fila_id!r} no esta en {lista}. Vuelve a construir el expediente"
                     " (build_case.py) si la lectura cambio.")


def validar(fila: dict, accion: str, base: str, movida: bool) -> None:
    if accion in MOVER:
        if MOVER[accion][0] != base:
            raise ValueError(f"«{accion}» no corresponde a una obra de {base}")
        if movida:
            raise ValueError("esta obra ya se movio a esta lista: para devolverla, quita esa decision")
    if accion in ("pedir", "provisional") and not fila.get("arreglable"):
        raise ValueError(f"«{accion}» no corresponde a esta obra:"
                         f" {fila.get('motivo') or 'ya tiene su sustento'}")
    if accion == "incluir" and fila.get("estado") != "admitida":
        raise ValueError(f"«incluir» no corresponde a una obra sin sustento ({fila.get('motivo')});"
                         " usa «provisional» para imprimirla mientras llegan sus documentos")


def obra(fila: dict) -> str:
    return " · ".join(str(x) for x in (fila.get("entidad"), fila.get("licitacion_objeto")) if x)


def run(args: argparse.Namespace) -> dict:
    case_path = Path(args.case)
    if not case_path.is_file():
        raise FileNotFoundError(f"No existe el expediente: {case_path}")
    if not args.reason.strip():
        raise ValueError("--reason no puede ir vacio")
    case = json.loads(case_path.read_text(encoding="utf-8"))
    datos = _decisiones_experiencia.cargar(args.decisiones)
    if getattr(args, "seleccion_manual", None):
        if args.lista or args.fila or args.accion:
            raise ValueError("No mezcles una decisión de sustento y una selección manual")
        if not args.validation:
            raise ValueError("Cambiar la selección requiere --validation")
        import revisar_experiencias
        import _sustento
        propuesta = json.loads(Path(args.seleccion_manual).read_text(encoding="utf-8"))
        if not isinstance(propuesta.get("activada"), bool):
            raise ValueError("La selección debe indicar activada: true o false")
        if propuesta["activada"]:
            vista = revisar_experiencias.revisar(case, json.loads(Path(args.validation).read_text(encoding="utf-8")),
                {k: v for k, v in datos.items() if k != "seleccion_manual"}, dt.date.today())
            actuales = {k: v for k, v in vista["listas"].items() if k.endswith(EXPERIENCIA) and v.get("filas")}
            listas = propuesta.get("listas") or {}
            if set(listas) != set(actuales):
                raise ValueError("Revisa la selección de cada participante; las listas de obras cambiaron")
            for ruta, actual in actuales.items():
                seleccion = listas[ruta]
                ids = seleccion.get("ids")
                if not actual.get("determinada") or seleccion.get("huella") != actual.get("huella"):
                    raise ValueError(f"Resuelve o actualiza la lista {ruta} antes de seleccionarla manualmente")
                if not isinstance(ids, list) or any(not isinstance(i, str) for i in ids) or len(ids) != len(set(ids)):
                    raise ValueError("La selección contiene ids repetidos o inválidos")
                if set(ids) - {f["id"] for f in actual["filas"] if f.get("seleccionable", True)}:
                    raise ValueError("La lista de experiencias está pendiente o cambió: resuélvela en Datos antes de elegir obras")
                if len(ids) > int(_sustento.cargar_reglas()["max_experiencias"]):
                    raise ValueError("Selecciona como máximo tres experiencias por participante")
        else:
            propuesta = {"activada": False, "listas": {}}
        nueva = {**propuesta, "por": args.decided_by, "motivo": args.reason.strip()}
        previa = datos.get("seleccion_manual") or {}
        nueva["en"] = previa.get("en") if all(previa.get(k) == v for k, v in nueva.items()) else dt.datetime.now().isoformat(timespec="seconds")
        datos["seleccion_manual"] = nueva
        _decisiones_experiencia.guardar(args.decisiones, datos)
        return {"ok": True, "seleccion_manual": nueva}
    if not args.lista or not args.fila or not args.accion:
        raise ValueError("Una decisión de sustento requiere --lista, --fila y --accion")
    fila, movida = fila_de_revision(case, args.lista, args.fila, datos)
    clave = _decisiones_experiencia.clave(args.lista, args.fila)

    if (datos["filas"].get(clave) or {}).get("accion") in MOVER and args.accion not in MOVER:
        datos["filas"].pop(_decisiones_experiencia.clave(lista_hermana(args.lista), args.fila), None)

    if args.accion == "quitar":
        anterior = datos["filas"].pop(clave, None)
        _decisiones_experiencia.guardar(args.decisiones, datos)
        log.info("Decision %s de %s", "quitada" if anterior else "inexistente", obra(fila))
        return {"ok": True, "decisiones": str(args.decisiones), "clave": clave,
                "accion": "quitar", "habia": anterior is not None}

    validar(fila, args.accion, args.lista.split(".")[-1], movida)
    previa = datos["filas"].get(clave) or {}
    entrada = {"lista": args.lista, "id": args.fila, "accion": args.accion,
               "por": args.decided_by, "motivo": args.reason.strip(), "obra": obra(fila),

               "entidad": fila.get("entidad"), "faltan": fila.get("faltan") or []}

    mismo = all(previa.get(k) == v for k, v in entrada.items())
    entrada["en"] = previa["en"] if mismo and previa.get("en") else dt.datetime.now().isoformat(timespec="seconds")
    datos["filas"][clave] = entrada
    datos["version"] = _decisiones_experiencia.VERSION
    _decisiones_experiencia.guardar(args.decisiones, datos)
    log.info("%s: %s (%s)", args.accion, obra(fila), args.reason.strip())
    return {"ok": True, "decisiones": str(args.decisiones), "clave": clave, "decision": entrada}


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
