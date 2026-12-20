"""Lee la identificación de participantes en el anexo de una oferta."""
import argparse
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _anexo1 import (cruzar, detectar_cierre, detectar_inicio, es_plantilla_en_blanco,
                     nombre_postor, parsear_anexo)
from _archivos import escribir_json, progreso
from _pdf_text import (MIN_CHARS_DENSIDAD, comprobar_ruta_poppler, ocr_page, resolve_tessdata,
                       resolve_tools)

logging.basicConfig(stream=sys.stderr, level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(Path(__file__).stem)

NOMBRE_RECORTE = "ANEXO 1 - datos del postor.pdf"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pdf", required=True, help="Oferta del postor (PDF)")
    p.add_argument("--out-dir", required=True, help="Carpeta de la captación, p.ej. captacion/<oferta>")
    p.add_argument("--max-paginas", type=int, default=15,
                   help="Páginas a revisar buscando el inicio (default 15; en 5 ofertas reales cayó en la 2-4)")
    p.add_argument("--max-paginas-anexo", type=int, default=3,
                   help="Páginas máximas del formulario si no aparece su cierre (default 3)")
    p.add_argument("--pdftotext-cmd", help="Ruta a pdftotext.exe (si no se detecta sola)")
    p.add_argument("--tesseract-cmd", help="Ruta a tesseract.exe (si no se detecta sola)")
    p.add_argument("--poppler-bin", help="Carpeta bin de Poppler")
    p.add_argument("--tessdata-dir", help="Carpeta de .traineddata")
    p.add_argument("--ocr-lang", default="spa")
    return p.parse_args()


def capa_de_texto(pdf: Path, n: int, pdftotext: str) -> str:
    r = subprocess.run([pdftotext, "-f", str(n), "-l", str(n), "-layout", str(pdf), "-"],
                       capture_output=True, timeout=60)
    return r.stdout.decode("utf-8", errors="replace") if r.returncode == 0 else ""


def leer_ppocr(pdf: Path, paginas: list[int], poppler_bin: str) -> str | None:
    import _ocr_ppocr
    ok, motivo = _ocr_ppocr.disponible()
    if not ok:
        log.warning("Sin PP-OCRv6 (%s): la lectura principal será la de control.", motivo)
        return None
    from pdf2image import convert_from_path
    partes = []
    for i, n in enumerate(paginas, 1):
        imagen = convert_from_path(str(pdf), first_page=n, last_page=n, dpi=300, poppler_path=poppler_bin)[0]
        partes.append(f"=== PAGINA {n} ===\n{_ocr_ppocr.reconocer(imagen)}")
        progreso(log, "ppocr", i, len(paginas))
    return "\n".join(partes)


def recortar(pdf: Path, paginas: list[int], destino: Path) -> None:
    from pypdf import PdfReader, PdfWriter
    lector, escritor = PdfReader(str(pdf)), PdfWriter()
    for n in paginas:
        escritor.add_page(lector.pages[n - 1])
    with open(destino, "wb") as f:
        escritor.write(f)


def run(args: argparse.Namespace) -> tuple[int, dict]:
    t0 = time.time()
    pdf = Path(args.pdf)
    if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        raise FileNotFoundError(f"No existe o no es PDF: {pdf}")
    if args.max_paginas < 1 or args.max_paginas_anexo < 1:
        raise ValueError("--max-paginas y --max-paginas-anexo deben ser >= 1")
    comprobar_ruta_poppler(pdf)
    pdftotext, tesseract = resolve_tools(args)
    poppler_bin = args.poppler_bin or str(Path(pdftotext).parent)
    tessdata = resolve_tessdata(args.tessdata_dir)
    from pypdf import PdfReader
    total = len(PdfReader(str(pdf)).pages)

    anexo, leidas, sin_leer = [], [], []
    tope = min(args.max_paginas, total)
    for n in range(1, tope + 1):
        progreso(log, "anexo", n, tope)
        texto, via = capa_de_texto(pdf, n, pdftotext), "capa"
        if len(texto.strip()) < MIN_CHARS_DENSIDAD:
            if tesseract:
                texto, via = ocr_page(pdf, n, tesseract, poppler_bin, args.ocr_lang, tessdata), "ocr"
            elif not texto.strip():
                sin_leer.append(n)
        leidas.append({"pagina": n, "via": via, "chars": len(texto.strip())})
        if anexo or detectar_inicio(texto):
            anexo.append((n, texto))
            log.info("Página %d: %s del Anexo 1", n, "inicio" if len(anexo) == 1 else "continuación")
            if detectar_cierre(texto) or len(anexo) >= args.max_paginas_anexo:
                break

    base = {"pdf": str(pdf), "paginas_total": total, "paginas_leidas": len(leidas), "lectura": leidas}
    if not anexo:
        motivo = (f"No se encontró el Anexo 1 en las primeras {len(leidas)} páginas"
                  + (f"; {len(sin_leer)} sin texto ni Tesseract para leerlas" if sin_leer else ""))
        return 2, {"ok": False, "motivo": motivo, **base}
    control = "\n".join(f"=== PAGINA {n} ===\n{t}" for n, t in anexo)
    paginas = [n for n, _ in anexo]
    if es_plantilla_en_blanco(control):
        return 3, {"ok": False, "motivo": "Solo está la plantilla en blanco del Anexo 1 (¿se subieron "
                                          "las Bases en vez de la oferta?)", "paginas_anexo": paginas, **base}

    principal = leer_ppocr(pdf, paginas, poppler_bin)
    datos = parsear_anexo(principal if principal is not None else control)
    if principal is not None:
        cruzar(datos, parsear_anexo(control))
    else:
        datos["avisos"].append("sin segundo motor de OCR: datos sin lectura de control")

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    nombre = nombre_postor(datos)
    recorte = f"{nombre} - {NOMBRE_RECORTE}" if nombre else NOMBRE_RECORTE
    for viejo in out.glob(f"*{NOMBRE_RECORTE}"):
        if viejo.name != recorte:
            viejo.unlink()
    recortar(pdf, paginas, out / recorte)
    resultado = {"ok": True, "archivo": pdf.name, "paginas_anexo": paginas,
                 "recorte": recorte, "motor_principal": "ppocrv6" if principal is not None else "control",
                 **datos, "avisos_total": len(datos["avisos"]) + sum(len(e["avisos"]) for e in datos["empresas"]),
                 "segundos": round(time.time() - t0), "paginas_total": total, "paginas_leidas": len(leidas),
                 "texto_principal": principal, "texto_control": control}
    escribir_json(out / "anexo1.json", resultado, indent=1)
    resumen = {k: v for k, v in resultado.items() if not k.startswith("texto_")}
    resumen["out"] = str(out / "anexo1.json")
    return 0, resumen


def main() -> int:
    args = parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        codigo, resultado = run(args)
    except Exception as exc:
        log.exception("Falló la captación del Anexo 1")
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(resultado, ensure_ascii=False))
    return codigo


if __name__ == "__main__":
    sys.exit(main())
