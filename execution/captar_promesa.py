"""Localiza la promesa de consorcio y contrasta sus participantes con el anexo."""
import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _promesa as PR
from _anexo1 import nombre_postor
from _archivos import escribir_json, leer_json_o_nada, progreso
from _pdf_text import comprobar_ruta_poppler, resolve_tools

logging.basicConfig(stream=sys.stderr, level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(Path(__file__).stem)

NOMBRE_RECORTE = "PROMESA DE CONSORCIO.pdf"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pdf", required=True, help="Oferta del postor (PDF)")
    p.add_argument("--out-dir", required=True, help="Carpeta de la captación (la de anexo1.json)")
    p.add_argument("--leer-todo", action="store_true",
                   help="Si no aparece, leer el tercio superior de TODAS las páginas (lento: ~1,5 s/pág.)")
    p.add_argument("--max-paginas-promesa", type=int, default=8,
                   help="Páginas máximas de una promesa si no aparece «TOTAL OBLIGACIONES» (default 8)")
    p.add_argument("--pdftotext-cmd", help="Ruta a pdftotext.exe (para ubicar Poppler)")
    p.add_argument("--tesseract-cmd", help="(no se usa; lo pide resolve_tools)")
    p.add_argument("--poppler-bin", help="Carpeta bin de Poppler")
    return p.parse_args()


class Lector:

    def __init__(self, pdf: Path, poppler_bin: str, out: Path):
        self.pdf, self.poppler_bin = pdf, poppler_bin
        self.ruta = out / "_ocr_promesa.json"
        huella = f"{pdf.stat().st_size}-{int(pdf.stat().st_mtime)}"
        cache = leer_json_o_nada(self.ruta, log)
        if not isinstance(cache, dict) or cache.get("huella") != huella:
            cache = {"huella": huella, "tercio": {}, "completa": {}}
        self.cache = cache

    def _imagen(self, n: int, dpi: int):
        from pdf2image import convert_from_path
        return convert_from_path(str(self.pdf), first_page=n, last_page=n, dpi=dpi,
                                 poppler_path=self.poppler_bin)[0].convert("RGB")

    def tercio(self, n: int) -> list[str]:
        if str(n) not in self.cache["tercio"]:
            from separar_oferta import a_lineas, leer
            im = self._imagen(n, 100)
            cajas, alto, _ = leer(im.crop((0, 0, im.size[0], int(im.size[1] * 0.35))))
            self.cache["tercio"][str(n)] = [x["t"] for x in a_lineas(cajas, alto)]
            escribir_json(self.ruta, self.cache)
        return self.cache["tercio"][str(n)]

    def completa(self, n: int) -> str:
        if str(n) not in self.cache["completa"]:
            import _ocr_ppocr
            self.cache["completa"][str(n)] = _ocr_ppocr.reconocer(self._imagen(n, 300))
            escribir_json(self.ruta, self.cache)
        return self.cache["completa"][str(n)]


def recortar(pdf: Path, paginas: list[int], destino: Path) -> None:
    from pypdf import PdfReader, PdfWriter
    lector, escritor = PdfReader(str(pdf)), PdfWriter()
    for n in paginas:
        escritor.add_page(lector.pages[n - 1])
    with open(destino, "wb") as f:
        escritor.write(f)


def buscar(lector: Lector, paginas: list[int], anexo: dict, total: int, maximo: int,
           etapa: str) -> tuple[list[dict], list[dict]]:

    propias, otras, cubiertas = [], [], set()
    for i, n in enumerate(paginas, 1):
        progreso(log, etapa, i, len(paginas))
        if n in cubiertas or not PR.es_titulo(lector.tercio(n)) or not PR.es_promesa(lector.completa(n)):
            continue
        rango = PR.leer_promesa(n, lector.completa, total, maximo)
        cubiertas.update(rango)
        textos = [lector.completa(p) for p in rango]
        coincide = PR.mismo_proceso(textos[0], anexo["proceso"])
        if coincide is not False:
            propias.append({"paginas": rango, "proceso_coincide": coincide, "textos": textos})
            log.info("Promesa de este proceso: págs. %d-%d", rango[0], rango[-1])
        else:
            m = PR.CODIGO.search(textos[0])
            otras.append({"paginas": rango, "proceso": " ".join(m.group(0).split()) if m else ""})
            log.info("Promesa de otro proceso (págs. %d-%d): se anota, no se usa", rango[0], rango[-1])
    return propias, otras


def elegir(propias: list[dict]) -> dict | None:
    completas = [p for p in propias if any(PR.TOTAL.search(PR.clave(t)) for t in p["textos"])]
    return (completas or propias or [None])[0]


def run(args: argparse.Namespace) -> tuple[int, dict]:
    t0 = time.time()
    pdf, out = Path(args.pdf), Path(args.out_dir)
    if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        raise FileNotFoundError(f"No existe o no es PDF: {pdf}")
    if args.max_paginas_promesa < 1:
        raise ValueError("--max-paginas-promesa debe ser >= 1")
    anexo = json.loads((out / "anexo1.json").read_text(encoding="utf-8")) if (out / "anexo1.json").is_file() \
        else None
    if not anexo or not anexo.get("ok"):
        raise FileNotFoundError(f"Falta un anexo1.json válido en {out}: corre antes captar_anexo1.py")
    nombre = nombre_postor(anexo)
    recorte = f"{nombre} - {NOMBRE_RECORTE}" if nombre else NOMBRE_RECORTE
    for viejo in out.glob(f"*{NOMBRE_RECORTE}"):
        if viejo.name != recorte or anexo["tipo"] != "CONSORCIO":
            viejo.unlink()
    if anexo["tipo"] != "CONSORCIO":
        resultado = {"ok": True, "aplica": False, "tipo": anexo["tipo"]}
        escribir_json(out / "promesa.json", resultado, indent=1)
        return 0, resultado

    comprobar_ruta_poppler(pdf)
    pdftotext, _ = resolve_tools(args)
    poppler_bin = args.poppler_bin or str(Path(pdftotext).parent)
    from pypdf import PdfReader
    total = len(PdfReader(str(pdf)).pages)
    lector = Lector(pdf, poppler_bin, out)
    cache = leer_json_o_nada(out / "_ocr_cache.json", log)
    huella = f"{pdf.stat().st_size}-{int(pdf.stat().st_mtime)}"
    if isinstance(cache, dict) and cache.get("huella") != huella:
        log.warning("_ocr_cache.json es de otro PDF: no se usa")
        cache = None
    separacion = leer_json_o_nada(out / "secciones.json", log)
    if cache is None and separacion is None and not args.leer_todo:
        log.warning("Sin separar_oferta.py no hay candidatas: corre antes la separación o usa --leer-todo")
    for n, lineas in ((cache or {}).get("tercio") or {}).items():
        lector.cache["tercio"].setdefault(n, [x["t"] for x in lineas])
    directas, por_seccion = PR.candidatas(cache, (separacion or {}).get("secciones"))
    propias, otras = buscar(lector, directas + [n for n in por_seccion if n not in directas], anexo, total,
                            args.max_paginas_promesa, "promesa")
    if not propias and args.leer_todo:
        resto = [n for n in range(1, total + 1) if n not in set(directas) | set(por_seccion)]
        propias, mas = buscar(lector, resto, anexo, total, args.max_paginas_promesa, "promesa_todo")
        otras += mas
    propia = elegir(propias)

    base = {"ok": True, "aplica": True, "proceso": anexo["proceso"], "otras_promesas": otras,
            "copias": [p["paginas"] for p in propias if p is not propia],
            "candidatas": len(directas) + len(por_seccion), "segundos": round(time.time() - t0)}
    if propia is None:
        aviso = ("sin promesa de consorcio de este proceso" + (" (hay promesas de otros procesos)" if otras else "")
                 + ("" if args.leer_todo else "; si la oferta la trae, repetir con --leer-todo"))
        (out / recorte).unlink(missing_ok=True)
        resultado = {**base, "encontrada": False, "avisos": [aviso], "integrantes": [], "recorte": None}
        escribir_json(out / "promesa.json", resultado, indent=1)
        return 2, resultado

    datos = PR.parsear(propia["textos"], anexo["empresas"])
    avisos = list(datos["avisos"])
    es_legal = PR.legalizada(propia["textos"])
    if not es_legal:
        avisos.append("No se ve la certificación notarial de firmas.")
    if propia["proceso_coincide"] is None:
        avisos.append("el Anexo 1 no trae un código de proceso legible: confirmar que la promesa es de este proceso")
    recortar(pdf, propia["paginas"], out / recorte)
    resultado = {**base, "encontrada": True, "paginas": propia["paginas"], "legalizada": es_legal,
                 "representante_comun": datos["representante_comun"], "total_pct": datos["total_pct"],
                 "integrantes": datos["integrantes"], "avisos": avisos, "recorte": recorte}
    escribir_json(out / "promesa.json", resultado, indent=1)
    return 0, {**{k: v for k, v in resultado.items() if k != "integrantes"},
               "integrantes": [{k: it[k] for k in ("razon_social", "pct", "roles", "ejecuta")}
                               for it in datos["integrantes"]]}


def main() -> int:
    args = parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        codigo, resultado = run(args)
    except Exception as exc:
        log.exception("Falló la búsqueda de la promesa de consorcio")
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(resultado, ensure_ascii=False))
    return codigo


if __name__ == "__main__":
    sys.exit(main())
