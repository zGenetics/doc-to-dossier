"""Divide un PDF de oferta en secciones a partir de sus portadas."""
import argparse
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _indice_oferta
import _secciones as S
from _archivos import escribir_json, leer_json_o_nada, progreso
from _pdf_text import comprobar_ruta_poppler, legibilidad, resolve_tools

logging.basicConfig(stream=sys.stderr, level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(Path(__file__).stem)


SEG_TERCIO, SEG_PAGINA_ENTERA, SEG_CARATULA = 1.5, 3.0, 2.0
LOTE = 50


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pdf", required=True)
    p.add_argument("--out-dir", required=True, help="Carpeta de la captación, p.ej. captacion/<oferta>")
    p.add_argument("--solo-contar", action="store_true",
                   help="Solo mide y estima el tiempo de OCR; no lee ni corta nada")
    p.add_argument("--familia", choices=("auto", "color", "tercio"), default="auto",
                   help="auto: color si hay carátulas de color, si no tercio superior")
    p.add_argument("--pdftotext-cmd", help="Ruta a pdftotext.exe (para ubicar Poppler)")
    p.add_argument("--tesseract-cmd", help="(no se usa; lo pide resolve_tools)")
    p.add_argument("--poppler-bin", help="Carpeta bin de Poppler")
    return p.parse_args()


def renderizar(pdf: Path, poppler_bin: str, dpi: int, desde: int, hasta: int, carpeta: str) -> list[Path]:
    subprocess.run([str(Path(poppler_bin) / "pdftoppm"), "-r", str(dpi), "-f", str(desde), "-l", str(hasta),
                    "-png", str(pdf), str(Path(carpeta) / "p")], check=True, capture_output=True, timeout=1800)
    return sorted(Path(carpeta).glob("p-*.png"), key=lambda f: int(f.stem.split("-")[-1]))


def medir(pdf: Path, poppler_bin: str, total: int) -> list[dict]:
    import numpy as np
    from PIL import Image
    medidas = []
    for desde in range(1, total + 1, 200):
        with tempfile.TemporaryDirectory() as td:
            for f in renderizar(pdf, poppler_bin, 20, desde, min(desde + 199, total), td):
                with Image.open(f) as im:
                    hsv = np.asarray(im.convert("HSV")).astype(int)
                    gris = np.asarray(im.convert("L"))
                papel = (hsv[..., 1] > 25) & (hsv[..., 2] > 170)
                h, w = gris.shape
                m = int(0.06 * w)
                filas = ((gris[m:h - m, m:w - m] < 140).sum(axis=1) > 2).mean()
                medidas.append({"pagina": int(f.stem.split("-")[-1]), "color": round(float(papel.mean()), 3),
                                "tono": int(np.median(hsv[..., 0][papel])) if papel.any() else -1,
                                "filas": round(float(filas), 3)})
        progreso(log, "medir", min(desde + 199, total), total)
    return medidas


def leer(imagen) -> tuple[list, int, int]:
    import numpy as np
    import _ocr_ppocr
    s = _ocr_ppocr.motor()(np.asarray(imagen.convert("RGB"))[:, :, ::-1])
    cajas = [[b.tolist() if hasattr(b, "tolist") else b, t] for b, t in
             zip(s.boxes if s.boxes is not None else [], s.txts if s.txts is not None else [])]
    return cajas, imagen.size[1], imagen.size[0]


def a_lineas(cajas: list, alto: int, hasta: float = 1.0, *, ancho: int | None = None, **extra) -> list[dict]:
    sel = [(c, t) for c, t in cajas if min(p[1] for p in c) < hasta * alto]
    sel.sort(key=lambda ct: (round(min(p[1] for p in ct[0]) / (0.012 * alto)), min(p[0] for p in ct[0])))
    return [{"t": t, "alto": round((max(p[1] for p in c) - min(p[1] for p in c)) / alto, 4),
             **({"x0": min(p[0] for p in c) / ancho, "x1": max(p[0] for p in c) / ancho,
                 "y0": min(p[1] for p in c) / alto, "y1": max(p[1] for p in c) / alto} if ancho else {}), **extra}
            for c, t in sel]


def texto_de(cajas: list) -> str:
    import _ocr_ppocr
    return "\n".join(_ocr_ppocr.ordenar_cajas([(c, t) for c, t in cajas]))


def por_color(pdf, poppler_bin, caratulas, cache, guardar):
    from pdf2image import convert_from_path
    import _ocr_ppocr
    for i, n in enumerate(caratulas, 1):
        if str(n) not in cache["caratula"]:
            cajas, alto, ancho = leer(convert_from_path(str(pdf), first_page=n, last_page=n, dpi=150,
                                                        poppler_path=poppler_bin)[0])
            cache["caratula"][str(n)] = {"cajas": cajas, "alto": alto, "ancho": ancho}
            guardar()
        progreso(log, "caratulas", i, len(caratulas))
    titulos = S.titulos_caratulas({n: cache["caratula"][str(n)] for n in caratulas}, _ocr_ppocr.ordenar_cajas)
    return [{"desde": n, "motivo": "caratula_color", "titulo": titulos[n] or "[sin título legible]"}
            for n in caratulas]


def por_tercio(pdf, poppler_bin, total, filas, cache, guardar):
    from PIL import Image
    for desde in range(1, total + 1, LOTE):
        pendientes = [n for n in range(desde, min(desde + LOTE - 1, total) + 1) if str(n) not in cache["tercio"]]
        if not pendientes:
            continue
        with tempfile.TemporaryDirectory() as td:
            for f in renderizar(pdf, poppler_bin, 100, pendientes[0], pendientes[-1], td):
                n = int(f.stem.split("-")[-1])
                if n not in pendientes:
                    continue
                with Image.open(f) as im:
                    im = im.convert("RGB")
                    ancho, alto = im.size
                    cajas, _, _ = leer(im.crop((0, 0, ancho, int(alto * 0.35))))
                    tercio = a_lineas(cajas, alto, ancho=ancho)
                    if tercio and max(x["alto"] for x in tercio) > S.ALTO_GIRADA:
                        lecturas = {g: leer(im.rotate(g, expand=True)) for g in S.GIROS}
                        g = S.elegir_rotacion({g: texto_de(v[0]) for g, v in lecturas.items()}, legibilidad)
                        cajas_g, alto_g, ancho_g = lecturas[g]
                        tercio = a_lineas(cajas_g, alto_g, 0.35, ancho=ancho_g, girada=g)
                    palabras = sum(len(x["t"].split()) for x in tercio)
                    if n == 1 or (S.es_candidata_blanca(filas[n]) and palabras <= 15):
                        cajas_p, alto_p, ancho_p = leer(im)
                        cache["completa"][str(n)] = a_lineas(cajas_p, alto_p, ancho=ancho_p)
                cache["tercio"][str(n)] = tercio
                progreso(log, "tercio", n, total)
            guardar()
    actualizar_posiciones(pdf, poppler_bin, cache, guardar)
    tercios = {int(n): v for n, v in cache["tercio"].items()}
    completas = {int(n): v for n, v in cache["completa"].items() if int(n) != 1}
    return S.segmentar(tercios, filas, S.caratulas_blancas(tercios, completas))


def actualizar_posiciones(pdf, poppler_bin, cache, guardar):
    from PIL import Image
    pendientes = [int(n) for n, ls in cache["completa"].items() if int(n) != 1
                  and any(not all(k in l for k in ("x0", "x1", "y0", "y1")) for l in ls)]
    for i, n in enumerate(sorted(pendientes), 1):
        with tempfile.TemporaryDirectory() as td:
            [f] = renderizar(pdf, poppler_bin, 100, n, n, td)
            with Image.open(f) as im:
                cajas, alto, ancho = leer(im.convert("RGB"))
                cache["completa"][str(n)] = a_lineas(cajas, alto, ancho=ancho)
        guardar()
        progreso(log, "caratulas", i, len(pendientes))


def run(args: argparse.Namespace) -> dict:
    t0 = time.time()
    pdf = Path(args.pdf)
    if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        raise FileNotFoundError(f"No existe o no es PDF: {pdf}")
    comprobar_ruta_poppler(pdf)
    pdftotext, _ = resolve_tools(args)
    poppler_bin = args.poppler_bin or str(Path(pdftotext).parent)
    from pypdf import PdfReader, PdfWriter
    lector = PdfReader(str(pdf))
    total = len(lector.pages)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cache_path = out / "_ocr_cache.json"
    huella = f"{pdf.stat().st_size}-{int(pdf.stat().st_mtime)}"
    cache = leer_json_o_nada(cache_path, log)
    if not isinstance(cache, dict) or cache.get("huella") != huella:
        cache = {"huella": huella, "medidas": None, "caratula": {}, "tercio": {}, "completa": {}}

    def guardar():
        escribir_json(cache_path, cache)

    if cache["medidas"] is None:
        cache["medidas"] = medir(pdf, poppler_bin, total)
        guardar()
    medidas = cache["medidas"]
    filas = {m["pagina"]: m["filas"] for m in medidas}
    caratulas, descartadas, tono = S.caratulas_por_color(medidas)
    familia = args.familia if args.familia != "auto" else ("color" if caratulas else "tercio")
    if familia == "color" and not caratulas:
        raise ValueError("--familia color, pero no hay carátulas de color en el documento")
    candidatas = sum(1 for m in medidas if S.es_candidata_blanca(m["filas"]))
    estimado = (len(caratulas) * SEG_CARATULA if familia == "color"
                else total * SEG_TERCIO + candidatas * SEG_PAGINA_ENTERA)
    base = {"pdf": str(pdf), "paginas_total": total, "familia": familia, "caratulas_color": len(caratulas),
            "descartadas_por_tono": descartadas, "tono": tono, "candidatas_blancas": candidatas}
    if args.solo_contar:
        return {"ok": True, "solo_contar": True, **base, "segundos_estimados": round(estimado),
                "segundos_medicion": round(time.time() - t0)}

    palabras = {}
    if familia == "color":
        secciones = por_color(pdf, poppler_bin, caratulas, cache, guardar)
        palabras = S.palabras_caratulas({n: cache["caratula"][str(n)] for n in caratulas})
    else:
        secciones = por_tercio(pdf, poppler_bin, total, filas, cache, guardar)
    secciones = S.cerrar(S.unir_capitulos(S.cerrar(secciones, total), palabras), total)

    indice = []
    if "1" in cache["completa"] or familia == "color":
        if "1" not in cache["completa"]:
            from pdf2image import convert_from_path
            cajas, alto, ancho = leer(convert_from_path(str(pdf), first_page=1, last_page=1, dpi=100,
                                                    poppler_path=poppler_bin)[0])
            cache["completa"]["1"] = a_lineas(cajas, alto, ancho=ancho)
            guardar()
        texto_1 = "\n".join(x["t"] for x in cache["completa"]["1"])
        if _indice_oferta.es_indice(texto_1):
            indice = _indice_oferta.cruzar(_indice_oferta.entradas(texto_1), secciones)

    carpeta = out / "secciones"
    carpeta.mkdir(exist_ok=True)
    for viejo in carpeta.glob("*.pdf"):
        viejo.unlink()
    for i, s in enumerate(secciones, 1):
        s["archivo"] = S.nombre_archivo(i, s)
        escritor = PdfWriter()
        for n in range(s["desde"], s["hasta"] + 1):
            escritor.add_page(lector.pages[n - 1])
        with open(carpeta / s["archivo"], "wb") as f:
            escritor.write(f)
        progreso(log, "cortar", i, len(secciones))
    escritas = sum(len(PdfReader(str(carpeta / s["archivo"])).pages) for s in secciones)
    if escritas != total:
        raise RuntimeError(f"Las secciones suman {escritas} páginas y la oferta tiene {total}")

    resultado = {"ok": True, **base, "secciones": secciones, "indice": indice,
                 "indice_localizadas": sum(1 for e in indice if e["pagina"]),
                 "segundos": round(time.time() - t0)}
    escribir_json(out / "secciones.json", resultado, indent=1)
    return {**{k: v for k, v in resultado.items() if k not in ("secciones", "indice")},
            "n_secciones": len(secciones), "indice_entradas": len(indice), "out": str(out / "secciones.json")}


def main() -> int:
    args = parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        resultado = run(args)
    except Exception as exc:
        log.exception("Falló la separación de la oferta")
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(resultado, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
