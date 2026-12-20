"""Evalúa qué experiencias cuentan con evidencias suficientes."""
import argparse
import datetime as dt
import json
import logging
import os
from pathlib import Path
import sys
import tempfile

import _decisiones_experiencia
import _listas

LISTAS = (_listas.EXPERIENCIA, _listas.EN_EJECUCION)


def revisar(case, validation, decisions, fecha):
    entradas = {k: v for k, v in case.get("lists", {}).items() if k.split(".")[-1] in LISTAS}
    por_lista = _decisiones_experiencia.por_lista(decisions)
    estados = validation.get("estados", {})
    salida = {}
    for prefijo in sorted({k.rsplit(".", 1)[0] + "." if "." in k else "" for k in entradas}):
        originales, elegidos, ambiguas, omitidas = {}, {}, [], {}
        for lista in LISTAS:
            ruta = prefijo + lista
            candidatos = entradas.get(ruta, {}).get("candidates", [])
            estado_lista = estados.get(ruta) or {}
            inactiva = estado_lista.get("status") in ("accepted_missing", "not_applicable")
            elegido = estado_lista.get("candidate_id")
            candidato = next((c for c in candidatos if c.get("id") == elegido), None)
            if candidato is None and len(candidatos) == 1:
                candidato = candidatos[0]
            if candidato is None and candidatos and not inactiva:
                ambiguas.append(ruta)
            if inactiva:

                visibles = candidato or (candidatos[0] if candidatos else {})
                omitidas[lista] = visibles.get("rows", [])
                candidato = None
            originales[lista] = (candidato or {}).get("rows", [])
            elegidos[ruta] = (candidato or {}).get("id")
        if ambiguas:
            for lista in LISTAS:
                salida[prefijo + lista] = {"determinada": False, "filas": [],
                    "motivo": "Resuelve primero los candidatos de la lista de obras: " + ", ".join(ambiguas)}
            continue
        mover, obsoletas = {}, {}
        for lista, filas in originales.items():
            mover[lista], huerfanas = _listas.decisiones_vigentes(filas, por_lista.get(prefijo + lista))
            obsoletas[lista] = {d["id"] for d in huerfanas}
        listas, _, _ = _listas.mover_entre_listas(originales, mover)
        for lista, filas in listas.items():
            ruta = prefijo + lista
            decisiones, huerfanas = _listas.decisiones_vigentes(filas,
                {i: d for i, d in por_lista.get(ruta, {}).items() if d.get("accion") not in _listas.MOVER})
            filas, _ = _listas.completar_plazo(filas)
            filas, _ = _listas.completar_ubicacion(filas)
            problema_manual = None
            try:
                manual = _decisiones_experiencia.seleccion_para(decisions, ruta, filas)
            except ValueError as ex:
                manual = None
                problema_manual = str(ex)
            admitidas, fuera, _ = _listas.filtrar_experiencia(filas, lista, fecha=fecha, decisiones=decisiones,
                                                           seleccion_manual=manual)
            incluidas = {_listas.id_fila(f): f for f in admitidas}
            excluidas = {_listas.id_fila(f["registro"]): f for f in fuera}
            resultado = []
            for fila in filas:
                ident = _listas.id_fila(fila)
                incluida = incluidas.get(ident)
                monto = _listas.monto_experiencia(fila)
                resultado.append({"id": ident,
                    "seleccionable": True,
                    "fecha_referencia": str(_listas._sustento.fecha_de_referencia(fila, _listas.parse_fecha) or ""),
                    "origen": prefijo + fila["_movida"]["de"] if fila.get("_movida") else ruta,
                    "decision_obsoleta": ident in obsoletas.get(lista, set()) or any(d["id"] == ident for d in huerfanas),
                    "estado": "sin_comprobar" if problema_manual else "provisional" if incluida is not None and incluida.get("_provisional")
                              else "seleccionada" if incluida is not None else "fuera",
                    "motivo": problema_manual or (excluidas.get(ident) or {}).get("motivo"),
                    "monto_atribuible": f"{monto[0]} {monto[1]:,.2f}" if monto else None,
                    "fuentes": {k: fila[k] for k in ("soporte_contrato", "soporte_culminacion",
                        "soporte_consorcio", "rol_consorcio", "pct_participacion", "monto_contrato") if k in fila}})
            for fila in omitidas.get(lista, []):
                ident = _listas.id_fila(fila)
                if any(r["id"] == ident for r in resultado):
                    continue
                resultado.append({"id": ident, "origen": ruta, "decision_obsoleta": False, "seleccionable": False,
                    "estado": "fuera", "motivo": "La lista quedó pendiente o no aplicable por decisión; estas filas no se imprimen",
                    "monto_atribuible": None, "fuentes": {k: fila[k] for k in ("soporte_contrato", "soporte_culminacion", "soporte_consorcio") if k in fila}})
            salida[ruta] = {"determinada": problema_manual is None, "motivo": problema_manual,
                            "huella": _decisiones_experiencia.huella_seleccion(filas),
                            "candidato": elegidos.get(ruta), "filas": resultado,
                            "decisiones_obsoletas": len(obsoletas.get(lista, set()) | {d["id"] for d in huerfanas})}
    for ruta in ((decisions.get("seleccion_manual") or {}).get("listas") or {}):
        if (decisions.get("seleccion_manual") or {}).get("activada") and ruta not in salida:
            salida[ruta] = {"determinada": False, "filas": [],
                            "motivo": "La lista elegida manualmente ya no está en el expediente; revisa la selección"}
    return {"ok": True, "formato": "revision-experiencias-1", "listas": salida,
            "seleccion_manual": (decisions.get("seleccion_manual") or {}).get("activada", False)}


def run(args):
    case = json.loads(Path(args.case).read_text(encoding="utf-8"))
    validation = json.loads(Path(args.validation).read_text(encoding="utf-8"))
    result = revisar(case, validation, _decisiones_experiencia.cargar(args.decisiones),
                     dt.date.fromisoformat(args.fecha) if args.fecha else dt.date.today())
    destino = Path(args.out)
    destino.parent.mkdir(parents=True, exist_ok=True)
    fd, temporal = tempfile.mkstemp(dir=destino.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        os.replace(temporal, destino)
    except BaseException:
        Path(temporal).unlink(missing_ok=True)
        raise
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--case", required=True)
    p.add_argument("--validation", required=True)
    p.add_argument("--decisiones")
    p.add_argument("--fecha", help="YYYY-MM-DD; por defecto, hoy")
    p.add_argument("--out", required=True)
    args = p.parse_args()
    try:
        print(json.dumps(run(args), ensure_ascii=False))
        return 0
    except Exception as ex:
        logging.exception("No se pudo previsualizar la selección de experiencias")
        print(json.dumps({"ok": False, "error": str(ex)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
