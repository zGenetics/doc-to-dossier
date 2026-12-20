"""Selecciona páginas relevantes para revisar campos bajo un límite de caracteres."""
import argparse
import json
import logging
from pathlib import Path
import re
import sys
import unicodedata

log = logging.getLogger(__name__)
SEPARADOR = re.compile(r"^=== PAGINA (\d+) ===\s*$", re.M)
ANCLAS = {
    "experiencia": ["experiencia", "conformidad", "recepcion", "culmin", "liquidacion",
                    "constancia", "contrato", "anexo", "ejecutad"],
    "identidad": ["ruc", "dni", "representante", "accionista", "titular", "conyuge",
                  "constitucion", "escritura", "domicilio", "correo"],
    "obra": ["objeto", "adjudic", "buena pro", "nomenclatura", "plazo", "entidad", "monto"],
    "finanzas": ["balance", "patrimonio", "activo", "pasivo", "ingreso", "ventas", "periodo"],
}


def normal(texto):
    return "".join(c for c in unicodedata.normalize("NFKD", texto.lower())
                   if not unicodedata.combining(c))


def es_dni(nombre, texto):
    return (re.search(r"(?<![a-z])dni(?![a-z])", normal(nombre)) is not None
            or any(s in normal(texto) for s in ("documento nacional de identidad", "reniec")))


def seleccionar(dump_dir, campos, max_chars=60000, cortos=4):
    raiz = Path(dump_dir).resolve()
    index = json.loads((raiz / "index.json").read_text(encoding="utf-8-sig"))
    grupos = {"identidad"}
    for campo in campos:
        if any(s in campo for s in ("experiencia", "ejecucion", "fianza")):
            grupos.add("experiencia")
        elif campo.startswith(("obra", "beneficiario", "cobertura")):
            grupos.add("obra")
        elif any(s in campo for s in ("patrimonio", "ingreso", "laboral")):
            grupos.add("finanzas")
    anclas = sorted({a for g in grupos for a in ANCLAS[g]})
    documentos, candidatos = [], []
    for d in index["documentos"]:
        if not d.get("txt"):
            continue
        ruta = (raiz / d["txt"]).resolve()
        if not ruta.is_relative_to(raiz):
            raise ValueError("El índice apunta fuera del volcado")
        texto = ruta.read_text(encoding="utf-8-sig")
        marcas = list(SEPARADOR.finditer(texto))
        paginas = [(int(m[1]), texto[m.end():marcas[i + 1].start() if i + 1 < len(marcas) else len(texto)])
                   for i, m in enumerate(marcas)] or [(1, texto)]
        total = max(d.get("pages_total") or 1, max(n for n, _ in paginas))
        info = {"file": d["file"], "paginas": [], "paginas_total": total,
                "indice_paginas": [], "motivo": "selección por anclas y páginas vecinas"}
        documentos.append(info)
        hits = {}
        for n, pagina in paginas:
            hits[n] = [a for a in anclas if a in normal(pagina)]

            info["indice_paginas"].append({"pagina": n, "anclas": hits[n],
                                           "inicio": " ".join(pagina.split())[:120]})
        dni = es_dni(d["file"], texto)
        if dni or total <= cortos:

            info["entero"] = True
            candidatos.append((0 if dni else 1, -(20 + 10 * max(len(h) for h in hits.values())),
                               sum(len(p) for _, p in paginas), d["file"],
                               [n for n, _ in paginas], info))
            continue
        for n, pagina in paginas:
            score = 10 * len(hits[n])
            score += 5 if hits.get(n - 1) or hits.get(n + 1) else 0
            score += 1 if n == 1 else 0
            if score:
                candidatos.append((1, -score, len(pagina), d["file"], [n], info))
    usados = 0
    for _, _, chars, _, numeros, info in sorted(candidatos, key=lambda c: c[:5]):
        if usados + chars > max_chars:
            if info.pop("entero", False):
                info["motivo"] += "; documento corto no incluido entero por presupuesto"
            continue
        info["paginas"].extend(numeros)
        info.pop("entero", None)
        usados += chars
    for info in documentos:
        info.pop("entero", None)
        info["paginas"].sort()
        info["motivo"] += f"; {info['paginas_total'] - len(info['paginas'])} página(s) no incluidas"
    return {"ok": True, "version": "seleccion-1", "caracteres": usados,
            "presupuesto": max_chars, "documentos": documentos}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dump-dir", required=True)
    p.add_argument("--campos", default="")
    p.add_argument("--max-chars", type=int, default=60000)
    p.add_argument("--cortos", type=int, default=4)
    args = p.parse_args()
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    try:
        if args.max_chars < 1 or args.cortos < 0:
            raise ValueError("Presupuesto positivo y umbral de documentos cortos no negativo")
        resultado = seleccionar(args.dump_dir, args.campos.split(","), args.max_chars, args.cortos)
        print(json.dumps(resultado, ensure_ascii=False))
        return 0
    except Exception as exc:
        log.exception("No se pudo seleccionar páginas")
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
