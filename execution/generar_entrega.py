"""Genera las salidas de un manifiesto con los datos aprobados para cada formato."""
import argparse
import datetime as dt
import hashlib
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import _entregables
import _scopes
import _seleccion_formatos
import _nombres_cortos
from _fill_common import MODOS_FALTANTE
from _templates import archivo_plantilla, nombre_corto, ruta_de_marcadores

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

SUBCARPETA_MARCADAS = "con_marcadores"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--manifest", required=True, help="case_manifest.json del expediente")
    p.add_argument("--validation", required=True, help="validation.json de validate_case.py")
    p.add_argument("--approved-dir", required=True,
                   help="Carpeta con los JSON por asignacion de compile_assignment.py")
    p.add_argument("--assignment", action="append", default=[], metavar="ID",
                   help="Solo esta asignacion. Repetible. Sin el flag, todas.")
    p.add_argument("--cliente",
                   help="Token del cliente para el nombre del archivo. Por defecto se"
                        " deriva de la carpeta del cliente; pasalo cuando la carpeta no"
                        " lleve el nombre real (p.ej. 'cliente07.08.26').")
    p.add_argument("--fecha", default=dt.date.today().isoformat(),
                   help="Fecha del entregable en AAAA-MM-DD (default: hoy). Es la fecha en"
                        " que se genero, no la del expediente.")
    p.add_argument("--entregas-dir", default=_entregables.RAIZ,
                   help=f"Raiz de las entregas (default: {_entregables.RAIZ})")
    p.add_argument("--plantillas-dir", default="plantillas",
                   help="Raiz de las plantillas (default: plantillas)")
    p.add_argument("--marcadores-dir", default="execution/marcadores",
                   help="Raiz de las recetas de marcadores (default: execution/marcadores)")
    p.add_argument("--faltantes", choices=tuple(MODOS_FALTANTE), default="blanco",
                   help="Que se escribe en un hueco sin dato: [FALTA] (marca) o nada"
                        " (blanco), para el cliente que pide los borradores sin la marca. El"
                        " conteo sigue en marcadores_en_falta.")
    p.add_argument("--procedencia", default=None,
                   help="JSON donde dejar el registro de procedencia de esta entrega (P3b): huellas"
                        " de plantilla, receta, datos y salida de cada documento, y los campos impresos"
                        " que no se leyeron de texto (ocr, llm, decision, derivado...). Opcional.")
    p.add_argument("--firmas-dir", default=None,
                   help="Carpeta con <documento>.png de cada firmante (preparar_firma.py). Sin"
                        " ella, o sin la imagen de alguien, su hueco de firma queda en blanco")
    p.add_argument("--dry-run", action="store_true",
                   help="Solo calcula y muestra las rutas; no llena nada.")
    p.add_argument("--nombres-cortos", action=argparse.BooleanOptionalAction, default=True,
                   help="Nombres de escritorio: Formato - IDENTIDAD, conservando estado y pendientes como borradores.")
    return p.parse_args()


def cargar(ruta: str, etiqueta: str) -> dict:
    path = Path(ruta)
    if not path.is_file():
        raise FileNotFoundError(f"No existe el JSON de {etiqueta}: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"El JSON de {etiqueta} no es valido ({path}): {exc}") from exc


def asignaciones_de(manifest: dict, pedidas: list[str]) -> list[dict]:
    todas = manifest.get("template_assignments") or []
    if not todas:
        raise ValueError(
            "El manifiesto no declara ninguna template_assignment. Correlo con"
            " init_case.py --assignment.")
    if not pedidas:
        return todas
    conocidas = {a["id"] for a in todas}
    desconocidas = [i for i in pedidas if i not in conocidas]
    if desconocidas:
        raise ValueError(f"El manifiesto no tiene la asignacion {desconocidas[0]!r}."
                         f" Hay: {', '.join(sorted(conocidas))}")
    return [a for a in todas if a["id"] in pedidas]


def _con_nombre_corto(manifest_asignaciones: list[dict], pedidas_ids: list[str],
                      marcadores_dir: str) -> list[dict]:

    salida = []
    for a in manifest_asignaciones:
        try:
            receta = ruta_de_marcadores(marcadores_dir, a["insurer"], a["template"])
        except (FileNotFoundError, ValueError) as exc:
            if a["id"] in pedidas_ids:
                raise
            log.warning("%s no se pidio y no tiene receta en %s; se usa su template para"
                        " detectar parejas (%s)", a["id"], marcadores_dir, exc)
            salida.append(dict(a))
            continue
        salida.append({**a, "nombre_corto": nombre_corto(receta)})
    return salida


def nombres_visibles(asignaciones: list[dict], approved_dir: str | Path) -> dict[str, str]:
    nombres: dict[str, str] = {}
    for a in asignaciones:
        p = _scopes.partes(a["scope"])
        clave = p["persona"] or (p["participante"] if p["participante"] != _scopes.TOMADOR else None)
        if not clave or clave in nombres:
            continue
        datos = Path(approved_dir) / f"{a['id']}.json"
        if not datos.is_file():
            continue
        try:
            compilado = json.loads(datos.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rutas = (("representante", "nombre"),) if p["persona"] else (
            ("tomador", "razon_social"), ("tomador", "nombre_natural"))
        for ns, campo in rutas:
            hoja = (compilado.get(ns) or {}).get(campo)
            valor = hoja.get("value") if isinstance(hoja, dict) and not hoja.get("no_aplica") else None
            if valor and str(valor).strip():
                nombres[clave] = str(valor).strip()
                break
    return nombres


def resolver(asignacion: dict, args: argparse.Namespace, cliente: str,
             cliente_dir: str, parejas: frozenset = frozenset(),
             nombres: dict | None = None) -> dict:

    receta = ruta_de_marcadores(args.marcadores_dir, asignacion["insurer"],
                                asignacion["template"])
    plantilla = (Path(args.plantillas_dir) / asignacion["insurer"] / SUBCARPETA_MARCADAS
                 / archivo_plantilla(receta))
    if not plantilla.is_file():
        raise FileNotFoundError(
            f"{asignacion['id']}: la receta {receta.name} apunta a {plantilla}, que no"
            f" existe. Marcala con insert_markers.py.")

    datos = Path(args.approved_dir) / f"{asignacion['id']}.json"
    salida = _entregables.ruta_de_entrega(
        {**asignacion, "nombre_corto": nombre_corto(receta)},
        plantilla.suffix, args.fecha, cliente=cliente, raiz=args.entregas_dir,
        cliente_dir=cliente_dir)
    if getattr(args, "nombres_cortos", False):
        salida = _nombres_cortos.ruta_de_entrega(
            {**asignacion, "nombre_corto": nombre_corto(receta)}, plantilla.suffix,
            cliente=cliente, raiz=args.entregas_dir, cliente_dir=cliente_dir, parejas=parejas,
            nombres=nombres)
    return {"receta": receta, "plantilla": plantilla, "datos": datos, "salida": salida}


def avisar_fecha_distinta(datos: Path, fecha_iso: str, id_asignacion: str) -> None:
    try:
        compilada = (json.loads(datos.read_text(encoding="utf-8"))
                     .get("entrega", {}).get("fecha", {}).get("value"))
    except (OSError, ValueError):
        return
    if not compilada:
        return
    esperada = dt.date.fromisoformat(fecha_iso).strftime("%d/%m/%Y")
    if compilada != esperada:
        log.warning("%s: compilado con fecha %s y entregado el %s. Vuelve a correr"
                    " compile_assignment.py --fecha %s o los pies saldran con la fecha"
                    " vieja.", id_asignacion, compilada, esperada, fecha_iso)


def llenar(pieza: dict, args: argparse.Namespace) -> dict:
    pieza["salida"].parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(Path(__file__).parent / "fill_approved.py"),
           "--validation", args.validation,
           "--approved", str(pieza["datos"]),
           "--template", str(pieza["plantilla"]),
           "--receta", str(pieza["receta"]),
           "--out", str(pieza["salida"]),
           "--faltantes", args.faltantes]
    if getattr(args, "nombres_cortos", False):
        cmd.append("--permitir-sin-borrador")
    if getattr(args, "firmas_dir", None):
        cmd += ["--firmas-dir", args.firmas_dir]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if proc.stderr:
        sys.stderr.write(proc.stderr)
    if proc.returncode != 0:
        return {"ok": False, "motivo": f"fill_approved.py salio con {proc.returncode}"}
    return {"ok": True, **json.loads(proc.stdout)}


FORMATO_PROCEDENCIA = "procedencia-entrega-1"


def _sha(path: Path) -> str | None:
    if not path or not Path(path).is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def no_leidos_de_texto(nodo, prefijo: str = "") -> list[dict]:
    salida = []
    if isinstance(nodo, dict):
        if "value" in nodo and "method" in nodo:
            if nodo.get("method") != "text" and nodo.get("value") not in (None, "") and not nodo.get("no_aplica"):
                salida.append({"campo": prefijo, "method": nodo.get("method"), "source": nodo.get("source"),
                               "page": nodo.get("page")})
            return salida
        for clave, valor in nodo.items():
            if clave.startswith("_"):
                continue
            salida += no_leidos_de_texto(valor, f"{prefijo}.{clave}" if prefijo else clave)
    elif isinstance(nodo, list):
        for i, fila in enumerate(nodo, start=1):
            salida += no_leidos_de_texto(fila, f"{prefijo}[{i}]")
    return salida


def procedencia(args: argparse.Namespace, piezas: dict, resultados: list[dict]) -> dict:
    sin_dato = {}
    compilacion = Path(args.approved_dir) / "_compilacion.json"
    if compilacion.is_file():
        for a in json.loads(compilacion.read_text(encoding="utf-8")).get("asignaciones", []):
            sin_dato[a.get("id")] = a.get("marcadores_sin_dato") or []
    documentos = []
    for fila in resultados:
        pieza = piezas.get(fila["id"])
        if pieza is None:
            continue
        datos = None
        if pieza["datos"].is_file():
            datos = json.loads(pieza["datos"].read_text(encoding="utf-8"))
        documentos.append({
            "id": fila["id"], "scope": fila["scope"], "estado": fila["estado"],
            "plantilla": {"ruta": str(pieza["plantilla"]), "sha256": _sha(pieza["plantilla"])},
            "receta": {"ruta": str(pieza["receta"]), "sha256": _sha(pieza["receta"])},
            "datos": {"ruta": str(pieza["datos"]), "sha256": _sha(pieza["datos"])},
            "salida": {"ruta": str(pieza["salida"]),
                       "sha256": _sha(pieza["salida"]) if fila["estado"] == "generado" else None},
            "marcadores_en_falta": fila.get("marcadores_en_falta"),
            "marcadores_sin_dato": sin_dato.get(fila["id"], []),
            "no_leidos_de_texto": no_leidos_de_texto(datos) if datos else [],

            "firmas": [{**f, "sha256": _sha(Path(args.firmas_dir) / f["imagen"])
                        if getattr(args, "firmas_dir", None) else None}
                       for f in (fila.get("firmas") or {}).get("imagenes", [])],
        })
    return {"formato": FORMATO_PROCEDENCIA, "fecha": args.fecha, "faltantes": args.faltantes,
            "generado_el": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "documentos": documentos}


def escribir_procedencia(ruta: Path, registro: dict) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_name(ruta.name + ".tmp")
    tmp.write_text(json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, ruta)


def run(args: argparse.Namespace) -> dict:
    manifest = cargar(args.manifest, "manifiesto")
    cargar(args.validation, "validacion")
    cliente_dir = manifest.get("cliente_dir")
    if not cliente_dir:
        raise ValueError(f"El manifiesto no declara `cliente_dir`: {args.manifest}")
    cliente = args.cliente or _entregables.cliente_token(cliente_dir)

    asignaciones = asignaciones_de(manifest, args.assignment)
    _seleccion_formatos.comprobar(asignaciones, Path(args.marcadores_dir),
                                 manifest["template_assignments"])
    resultados, pendientes = [], []
    parejas = frozenset()
    nombres = None
    if getattr(args, "nombres_cortos", False):
        todas = _con_nombre_corto(manifest["template_assignments"],
                                  [a["id"] for a in asignaciones], args.marcadores_dir)
        nombres = nombres_visibles(todas, args.approved_dir)
        parejas = _nombres_cortos.parejas_pj_pn(todas, cliente, nombres)
    piezas = {a["id"]: resolver(a, args, cliente, cliente_dir, parejas, nombres) for a in asignaciones}
    destinos = [str(p["salida"]).casefold() for p in piezas.values()]
    if len(destinos) != len(set(destinos)):
        raise ValueError("Dos asignaciones producen el mismo nombre de salida; no se escribió ningún formato.")
    for asignacion in asignaciones:
        pieza = piezas[asignacion["id"]]
        fila = {"id": asignacion["id"], "scope": asignacion["scope"],
                "template": pieza["plantilla"].name, "out": str(pieza["salida"])}

        if not pieza["datos"].is_file():

            fila["estado"] = "pendiente"
            fila["motivo"] = (f"no existe {pieza['datos']}: compila la asignacion con"
                              " compile_assignment.py")
            log.warning("%s: sin datos compilados, se salta", asignacion["id"])
            pendientes.append(fila)
            resultados.append(fila)
            continue
        avisar_fecha_distinta(pieza["datos"], args.fecha, asignacion["id"])

        if args.dry_run:
            fila["estado"] = "calculado"
            log.info("%s (%s) -> %s", asignacion["id"], asignacion["scope"], pieza["salida"])
            resultados.append(fila)
            continue

        salida = llenar(pieza, args)
        if not salida["ok"]:
            fila["estado"] = "fallido"
            fila["motivo"] = salida["motivo"]
            pendientes.append(fila)
        else:
            fila["estado"] = "generado"
            fila["marcadores_en_falta"] = salida.get("marcadores_en_falta", 0)
            if salida.get("casillas"):
                fila["casillas"] = salida["casillas"]
            if salida.get("firmas", {}).get("puestas") or salida.get("firmas", {}).get("sin_imagen"):
                fila["firmas"] = salida["firmas"]
            if salida.get("listas"):
                fila["listas"] = salida["listas"]
                fila["listas_omitidas"] = sum(v.get("omitidos", 0)
                                              for v in salida["listas"].values())
            log.info("%s -> %s (%d en [FALTA])", asignacion["id"], pieza["salida"],
                     fila["marcadores_en_falta"])
        resultados.append(fila)

    generados = [r for r in resultados if r["estado"] == "generado"]
    ruta_procedencia = None
    if args.procedencia and not args.dry_run:
        ruta_procedencia = Path(args.procedencia)
        escribir_procedencia(ruta_procedencia, procedencia(args, piezas, resultados))
    return {
        "ok": not pendientes,
        "cliente": cliente,
        "fecha": args.fecha,
        "dry_run": args.dry_run,
        "documentos": resultados,
        "generados": len(generados),

        "marcadores_en_falta": sum(r.get("marcadores_en_falta", 0) for r in generados),

        "faltantes": args.faltantes,

        "listas_omitidas": sum(r.get("listas_omitidas", 0) for r in generados),

        "firmas_puestas": sum((r.get("firmas") or {}).get("puestas", 0) for r in generados),
        "firmas_sin_imagen": [{"id": r["id"], **s} for r in generados
                              for s in (r.get("firmas") or {}).get("sin_imagen", [])],
        "pendientes": pendientes,
        "procedencia": str(ruta_procedencia) if ruta_procedencia else None,
    }


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception as exc:

        log.exception("Traza del fallo")
        log.error("%s", exc)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["pendientes"]:
        for p in result["pendientes"]:
            log.error("%s: %s (%s)", p["id"], p["estado"], p.get("motivo", ""))
        log.error("%d de %d documento(s) no se produjeron.",
                  len(result["pendientes"]), len(result["documentos"]))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
