"""Ejecuta analizadores sobre textos guardados y compara dos ejecuciones."""
import argparse
import glob
import hashlib
import json
import logging
import os
import re
import sys
from pathlib import Path

from dump_client_text import SEPARADOR_CAPA
from extract_client_data import classify
from _parse_dni import parse_dni
from _parse_experiencia import parse_experiencia, parse_relacion_experiencia
from _parse_ficha_ruc import parse_ficha_ruc
from _parse_identidad_legal import parse_constancia_0710, parse_vigencia
from _parse_financiero import parse_estado_situacion_financiera, parse_pdt_621
from _parse_licitacion import (parse_acta_buena_pro, parse_bases_integradas,
                               parse_reporte_otorgamiento)

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

RAIZ = Path(__file__).resolve().parent.parent


PARSERS = {
    "ficha_ruc": parse_ficha_ruc,
    "vigencia_poder": parse_vigencia,
    "constancia_0710": parse_constancia_0710,
    "dni": parse_dni,
    "experiencia": lambda p, s, m: parse_experiencia(p, s),
    "relacion_experiencia": lambda p, s, m: parse_relacion_experiencia(p, s),
    "acta_buena_pro": lambda p, s, m: parse_acta_buena_pro(p, s),
    "reporte_otorgamiento": lambda p, s, m: parse_reporte_otorgamiento(p, s),
    "bases_integradas": lambda p, s, m: parse_bases_integradas(p, s),
    "pdt_621": lambda p, s, m: parse_pdt_621(p, s),
    "estado_situacion_financiera": lambda p, s, m: parse_estado_situacion_financiera(p, s),
}
SEPARADOR_PAGINA = re.compile(r"^=== PAGINA \d+ ===\n?", re.MULTILINE)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--volcados", action="append", default=None, metavar="GLOB",
                   help="Carpetas de volcado de dump_client_text.py (con index.json). Acepta"
                        " comodines y se repite. Default: .tmp/*/texto")
    p.add_argument("--foto", required=True, help="Donde escribir la foto; dentro de .tmp/")
    p.add_argument("--antes", help="Foto anterior contra la que comparar")
    return p.parse_args()


def paginas_como_las_ve_el_extractor(texto: str) -> list[str]:
    paginas = [p for p in SEPARADOR_PAGINA.split(texto) if p.strip()]
    return [p.split(SEPARADOR_CAPA, 1)[1] if SEPARADOR_CAPA in p else p for p in paginas]


def fotografiar(carpetas: list[Path]) -> dict:
    documentos = {}
    for carpeta in carpetas:
        index = json.loads((carpeta / "index.json").read_text(encoding="utf-8"))
        for doc in index.get("documentos", []):
            tipo = classify(Path(doc["file"]).name)
            if doc.get("unidad", "pagina") != "pagina" or tipo not in PARSERS:
                continue
            txt = carpeta / doc["txt"]

            origen = f"{carpeta.parent.name}/{doc['file']}".replace("\\", "/")
            clave = "d_" + hashlib.sha1(origen.encode("utf-8")).hexdigest()[:10]
            paginas = paginas_como_las_ve_el_extractor(txt.read_text(encoding="utf-8"))
            metodo = "text" if doc.get("method") == "text" else "ocr"
            entrada = {"txt": str(txt), "tipo": tipo}
            try:
                entrada["salida"] = PARSERS[tipo](paginas, clave, metodo)
            except Exception as exc:
                log.exception("El parser de %s lanzo una excepcion con %s", tipo, clave)
                entrada["error"] = f"{type(exc).__name__}: {exc}"
            documentos[clave] = entrada
    return {"version": 1, "documentos": documentos}


def hojas(nodo, ruta: str = ""):
    if isinstance(nodo, dict) and "value" in nodo:
        yield ruta, str(nodo["value"])
    elif isinstance(nodo, dict):
        for k, v in nodo.items():
            yield from hojas(v, f"{ruta}.{k}" if ruta else k)
    elif isinstance(nodo, list):
        for i, v in enumerate(nodo):
            yield from hojas(v, f"{ruta}[{i}]")
    elif nodo is not None:
        yield ruta, str(nodo)


def clase_de_cambio(a: str | None, b: str | None) -> str:
    if a is None:
        return "aparece"
    if b is None:
        return "desaparece"
    if b == a + ".":
        return "+ punto final"
    if a == b + ".":
        return "- punto final"
    prefijo = len(os.path.commonprefix([a, b]))
    sufijo = len(os.path.commonprefix([a[prefijo:][::-1], b[prefijo:][::-1]]))
    if prefijo + sufijo == len(a):
        return f"+{len(b) - len(a)} caracteres insertados"
    if prefijo + sufijo == len(b):
        return f"-{len(a) - len(b)} caracteres quitados"
    return f"cambia ({len(a)} -> {len(b)} caracteres)"


def comparar(antes: dict, despues: dict) -> dict:
    da, dd = antes["documentos"], despues["documentos"]
    cambios = []
    for clave in sorted(set(da) & set(dd)):
        ha, hd = dict(hojas(da[clave].get("salida"))), dict(hojas(dd[clave].get("salida")))
        for campo in sorted(set(ha) | set(hd)):
            if ha.get(campo) != hd.get(campo):
                cambios.append({"doc": clave, "tipo": dd[clave]["tipo"], "campo": campo,
                                "cambio": clase_de_cambio(ha.get(campo), hd.get(campo))})
    return {"cambios": cambios, "campos_cambiados": len(cambios),
            "documentos_nuevos": len(set(dd) - set(da)),
            "documentos_quitados": len(set(da) - set(dd))}


def exigir_en_tmp(ruta: Path, raiz: Path = RAIZ) -> Path:
    destino = ruta.resolve()
    if not destino.is_relative_to((raiz / ".tmp").resolve()):
        raise ValueError(f"La foto guarda datos de clientes: tiene que ir dentro de"
                         f" {raiz / '.tmp'}, no en {ruta}")
    return destino


def run(args: argparse.Namespace) -> dict:
    destino = exigir_en_tmp(Path(args.foto))
    carpetas = sorted({Path(c) for patron in (args.volcados or [".tmp/*/texto"])
                       for c in glob.glob(patron) if (Path(c) / "index.json").is_file()})
    if not carpetas:
        raise FileNotFoundError("Ninguna carpeta de --volcados tiene index.json: vuelca"
                                " primero con dump_client_text.py")
    foto = fotografiar(carpetas)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(foto, ensure_ascii=False, indent=1), encoding="utf-8")
    docs = foto["documentos"].values()
    resultado = {
        "ok": True, "foto": str(args.foto), "carpetas": len(carpetas), "documentos": len(docs),
        "por_tipo": {t: sum(d["tipo"] == t for d in docs) for t in sorted({d["tipo"] for d in docs})},
        "errores": [{"doc": k, "tipo": d["tipo"], "error": d["error"].split(":")[0]}
                    for k, d in foto["documentos"].items() if "error" in d],
    }
    if args.antes:
        resultado["comparado_con"] = args.antes
        resultado.update(comparar(json.loads(Path(args.antes).read_text(encoding="utf-8")), foto))
    return resultado


def main() -> int:
    args = parse_args()
    try:
        resultado = run(args)
    except Exception as exc:
        log.exception("Fallo la comparacion de parsers")
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    if resultado["errores"]:
        log.error("%d documento(s) hicieron fallar a su parser: mira el log de arriba",
                  len(resultado["errores"]))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
