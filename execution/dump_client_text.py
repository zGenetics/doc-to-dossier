"""Extrae el texto por página o bloque y guarda un índice de lectura."""
import argparse
import json
import logging
import os
import re
import sys
from pathlib import Path
from _document_text import (SEPARADOR_CAPA, documentos as listar_documentos, paginas, imagenes_ocr,
                            ocr_unidad)
from _ocr_cache import CacheOcr

from _pdf_text import (MIN_CHARS_DENSIDAD, MIN_CHARS_PAGINA, ocr_page, pdftotext_pages,
                       resolve_tessdata, resolve_tools)

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)


sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--client-dir", required=True, help="Carpeta del cliente (recorrida recursivamente)")
    p.add_argument("--out-dir", required=True, help="Carpeta de salida para los .txt y el index.json")
    p.add_argument("--ocr-max-pages", type=int, default=10,
                   help="Maximo de paginas a pasar por OCR por documento sin capa de texto (default: 10)")
    p.add_argument("--solo-contar", action="store_true",
                   help="No volcar nada: solo la pasada de pdftotext, y devolver cuantas paginas"
                        " de cada documento irian a OCR. Sirve para elegir --ocr-max-pages con"
                        " el expediente delante en vez de descubrir el tope a los 6 minutos.")
    p.add_argument("--permitir-paginas-sin-ocr", action="store_true",
                   help="No fallar aunque queden paginas sin leer por el tope de --ocr-max-pages"
                        " o por falta de Tesseract. Usalo solo cuando ya miraste que documento"
                        " es y decidiste que no aporta (p.ej. un presupuesto de 60 paginas).")
    p.add_argument("--min-chars-densidad", type=int, default=MIN_CHARS_DENSIDAD,
                   help="Una pagina CON capa de texto pero por debajo de esto se manda"
                        f" igualmente a OCR (default: {MIN_CHARS_DENSIDAD}). Es el caso del"
                        " escaneo con cajas de texto encima: pdftotext solo recupera las"
                        " cajas y el resto de la pagina se pierde sin que nada lo note."
                        " Con 0 se desactiva la comprobacion.")
    p.add_argument("--ocr-reintento-min-chars", type=int, default=MIN_CHARS_DENSIDAD,
                   help="Si Tesseract deja una pagina por debajo de esto, se reintenta con el"
                        f" segundo motor de OCR (PP-OCRv6, default: {MIN_CHARS_DENSIDAD}) y se"
                        " queda el texto mas largo. Es lo que lee las fotos de DNI. Con 0 se"
                        " desactiva; si el motor no esta instalado, se avisa y se sigue.")
    p.add_argument("--ocr-cache", default=None, metavar="DIR",
                   help="Carpeta donde guardar lo leido por OCR, por contenido del documento y"
                        " pagina. La misma en el paso 2 (extract_client_data.py) y en una segunda"
                        " corrida evita repetir el OCR. Sin ella, no se guarda nada.")
    p.add_argument("--ocr-lang", default="spa", help="Idioma para Tesseract (default: spa)")
    p.add_argument("--tessdata-dir", default=None,
                   help="Carpeta con los .traineddata (default: vendor/tessdata si existe, si no la del sistema)")
    p.add_argument("--pdftotext-cmd", help="Ruta a pdftotext.exe (si no se detecta sola)")
    p.add_argument("--tesseract-cmd", help="Ruta a tesseract.exe (si no se detecta sola)")
    p.add_argument("--poppler-bin", help="Carpeta bin de Poppler, para el OCR via pdf2image")
    return p.parse_args()


def txt_name(rel: str) -> str:
    plano = rel.replace("\\", "__").replace("/", "__")
    return re.sub(r"\.pdf$", "", plano, flags=re.IGNORECASE) + ".txt"


def dump_text(pages: list[str], destino: Path, capas: dict[int, str] | None = None) -> int:
    capas = capas or {}
    partes = []
    for i, pagina in enumerate(pages, start=1):
        cuerpo = pagina.rstrip()
        capa = (capas.get(i - 1) or "").strip()
        if capa:
            cuerpo = f"{cuerpo}\n\n{SEPARADOR_CAPA}\n{capa}"
        partes.append(f"=== PAGINA {i} ===\n{cuerpo}\n")
    contenido = "\n".join(partes)
    destino.write_text(contenido, encoding="utf-8")
    return len(contenido)


SEGUNDOS_POR_PAGINA_OCR = 13


def clasificar_paginas(pages: list[str], umbral: int) -> tuple[list[int], list[int]]:
    vacias = [i for i, pg in enumerate(pages) if len(pg.strip()) <= MIN_CHARS_PAGINA]
    dispersas = [i for i, pg in enumerate(pages)
                 if umbral and i not in set(vacias) and len(pg.strip()) < umbral] if umbral else []
    return vacias, dispersas


def plan_ocr(documentos: list[tuple[str, list[str]]], umbral: int) -> dict:
    filas = []
    for rel, pages in documentos:
        vacias, dispersas = clasificar_paginas(pages, umbral)
        filas.append({"file": rel, "pages_total": len(pages),
                      "paginas_a_ocr": len(vacias) + len(dispersas),
                      "sin_texto": len(vacias), "dispersas": len(dispersas)})
    total = sum(f["paginas_a_ocr"] for f in filas)
    return {
        "documentos": filas,
        "paginas": sum(f["pages_total"] for f in filas),
        "paginas_a_ocr": total,
        "tope_necesario": max((f["paginas_a_ocr"] for f in filas), default=0),
        "segundos_estimados": total * SEGUNDOS_POR_PAGINA_OCR,
    }


def alerta_dni_sin_texto(rel: str, pages: list[str]) -> dict | None:
    nombre = Path(rel).stem.upper()
    es_dni = bool(re.search(r"\bDNI\b|DOCUMENTO\s+(?:NACIONAL\s+)?DE\s+IDENTIDAD", nombre))
    if not es_dni or not 1 <= len(pages) <= 2 or any(p.strip() for p in pages):
        return None
    return {
        "tipo": "dni_sin_texto",
        "file": rel,
        "pages_total": len(pages),
        "mensaje": ("DNI de 1-2 paginas quedo con 0 caracteres despues del intento de OCR. "
                    "Revisa visualmente anverso y reverso y consigue otra imagen o "
                    "transcripcion respaldada antes de llenar la identidad."),
    }


def limpiar_volcado_previo(out_dir: Path) -> int:
    if not out_dir.is_dir():
        return 0
    borrados = 0
    for viejo in out_dir.glob("*.txt"):
        viejo.unlink()
        borrados += 1
    return borrados


def run(args: argparse.Namespace) -> dict:
    client_dir = Path(args.client_dir)
    if not client_dir.is_dir():
        raise FileNotFoundError(f"No existe la carpeta del cliente: {client_dir}")

    pdftotext_cmd, tesseract_cmd = resolve_tools(args)
    if not args.poppler_bin:
        args.poppler_bin = str(Path(pdftotext_cmd).parent)
    args.tessdata_dir = resolve_tessdata(args.tessdata_dir)
    cache = CacheOcr.desde_args(args, tesseract_cmd)

    pdf_files, copias = listar_documentos(client_dir)
    duplicados = [{"file": str(c.relative_to(client_dir)), "duplicado_de": str(o.relative_to(client_dir))}
                  for c, o in copias]
    for d in duplicados:
        log.warning("%s es idéntico a %s: no se vuelve a leer", d["file"], d["duplicado_de"])
    if args.solo_contar:
        return {**contar(args, client_dir, pdf_files, pdftotext_cmd, cache), "duplicados": duplicados}

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    borrados = limpiar_volcado_previo(out_dir)
    if borrados:
        log.info("Borrados %d .txt de una corrida anterior", borrados)

    documentos: list[dict] = []
    warnings: list[str] = []
    alertas_criticas: list[dict] = []

    sin_leer: list[dict] = []

    if not pdf_files:
        warnings.append("No se encontraron documentos compatibles en la carpeta del cliente.")
        log.warning("No se encontraron documentos compatibles en %s", client_dir)

    for pdf_path in pdf_files:
        rel = str(pdf_path.relative_to(client_dir))
        log.info("Volcando %s", rel)
        try:
            pages = pdftotext_pages(pdf_path, pdftotext_cmd) if pdf_path.suffix.lower() == ".pdf" else paginas(pdf_path, pdftotext_cmd)
        except Exception as exc:
            log.exception("No se pudo leer %s", rel)
            warnings.append(f"{rel}: fallo de lectura ({exc})")
            sin_leer.append({"file": rel, "paginas": 1, "motivo": str(exc)})
            continue

        pages_total = len(pages)
        vacias, dispersas = clasificar_paginas(pages, args.min_chars_densidad)
        if pdf_path.suffix.lower() != ".pdf":
            vacias, dispersas = imagenes_ocr(pdf_path), []
        a_leer = sorted(vacias + dispersas)
        paginas_ocr = 0
        capas: dict[int, str] = {}
        rotaciones: dict[int, int] = {}

        motores: dict[int, str] = {}

        if a_leer and tesseract_cmd:
            hechas = a_leer[:args.ocr_max_pages]
            log.info("  %d de %d pagina(s) a OCR (%d sin texto, %d con capa dispersa):"
                     " se hacen %d", len(a_leer), pages_total, len(vacias), len(dispersas),
                     len(hechas))
            for idx in hechas:
                detalles: dict = {}
                try:
                    if pdf_path.suffix.lower() == ".pdf":
                        texto = cache.leer(pdf_path, idx + 1, detalles, lambda d: ocr_page(
                            pdf_path, idx + 1, tesseract_cmd, args.poppler_bin, args.ocr_lang,
                            args.tessdata_dir, d, args.ocr_reintento_min_chars))
                    else:
                        texto = cache.leer(pdf_path, idx + 1, detalles, lambda d: ocr_unidad(
                            pdf_path, idx + 1, tesseract_cmd, args.poppler_bin, args.ocr_lang,
                            args.tessdata_dir, d, args.ocr_reintento_min_chars, out_dir))
                except Exception as exc:
                    log.exception("  OCR fallo en pagina %d de %s", idx + 1, rel)
                    warnings.append(f"{rel} pagina {idx + 1}: fallo OCR ({exc})")
                    sin_leer.append({"file": rel, "paginas": 1, "motivo": f"fallo OCR en unidad {idx + 1}: {exc}"})
                    continue
                if idx in set(dispersas):
                    capas[idx] = pages[idx]
                pages[idx] = texto
                paginas_ocr += 1
                if detalles.get("rotacion"):
                    rotaciones[idx + 1] = detalles["rotacion"]
                if detalles.get("motor", "tesseract") != "tesseract":
                    motores[idx + 1] = detalles["motor"]
            if len(a_leer) > len(hechas):
                sin_hacer = len(a_leer) - len(hechas)
                sin_leer.append({"file": rel, "paginas": sin_hacer,
                                 "motivo": f"tope --ocr-max-pages={args.ocr_max_pages}"})
                warnings.append(
                    f"{rel}: {sin_hacer} pagina(s) quedaron sin OCR"
                    f" (tope --ocr-max-pages={args.ocr_max_pages}); salen en blanco o a"
                    f" medias."
                )
        elif a_leer:
            sin_leer.append({"file": rel, "paginas": len(a_leer),
                             "motivo": "sin Tesseract disponible"})
            warnings.append(
                f"{rel}: {len(a_leer)} pagina(s) necesitaban OCR y no hay Tesseract"
                " disponible; salen en blanco o a medias."
            )

        if not any(p.strip() for p in pages):
            warnings.append(f"{rel}: no se obtuvo texto utilizable; revisar el original.")
            method = "sin_texto"
        elif not a_leer:
            method = "text"
        elif paginas_ocr == 0:
            method = "sin_texto"
        elif len(vacias) == pages_total:
            method = "ocr"
        else:
            method = "mixto"

        destino = out_dir / txt_name(rel)
        chars = dump_text(pages, destino, capas)
        alerta = alerta_dni_sin_texto(rel, pages)
        if alerta:
            alertas_criticas.append(alerta)
            warnings.append(f"{rel}: {alerta['mensaje']}")
            log.warning("%s: %s", rel, alerta["mensaje"])
        documentos.append({
            "file": rel,
            "unidad": "pagina" if pdf_path.suffix.lower() == ".pdf" else "bloque_logico",
            "txt": destino.name,
            "method": method,
            "pages_total": pages_total,
            "pages_con_texto": pages_total - len(vacias),
            "pages_ocr": paginas_ocr,

            "pages_dispersas": len(dispersas),
            "rotaciones": rotaciones,
            "motores": motores,
            "chars": chars,
        })
        log.info("  %s: %d pagina(s) (%d por OCR, %d por PP-OCR, %d dispersa[s], %d girada[s]),"
                 " %d chars", method, pages_total, paginas_ocr, len(motores), len(dispersas),
                 len(rotaciones), chars)

    warnings.extend(f"{d['file']}: idéntico a {d['duplicado_de']}, no se volcó" for d in duplicados)
    index = {
        "cliente_dir": str(client_dir),
        "documentos": documentos,
        "duplicados": duplicados,
        "sin_leer": sin_leer,
        "warnings": warnings,
        "alertas_criticas": alertas_criticas,
    }
    index_path = out_dir / "index.json"
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Escrito %s", index_path)

    paginas_sin_leer = sum(d["paginas"] for d in sin_leer)
    return {
        "ok": paginas_sin_leer == 0 or args.permitir_paginas_sin_ocr,
        "out_dir": str(out_dir),
        "index": str(index_path),
        "documentos": len(documentos),
        "paginas": sum(d["pages_total"] for d in documentos),
        "paginas_ocr": sum(d["pages_ocr"] for d in documentos),

        "paginas_desde_cache": cache.aciertos,
        "paginas_sin_leer": paginas_sin_leer,
        "documentos_sin_leer": sin_leer,
        "mixtos": sum(1 for d in documentos if d["method"] == "mixto"),
        "chars": sum(d["chars"] for d in documentos),
        "sin_texto": sum(1 for d in documentos if d["method"] == "sin_texto"),
        "warnings": len(warnings),
        "duplicados": len(duplicados),
        "alertas_criticas": alertas_criticas,
    }


def contar(args: argparse.Namespace, client_dir: Path, pdf_files: list[Path],
           pdftotext_cmd: str, cache: CacheOcr) -> dict:

    leidos: list[tuple[str, list[str]]] = []
    fallos = []
    for pdf_path in pdf_files:
        rel = str(pdf_path.relative_to(client_dir))
        try:
            pages = pdftotext_pages(pdf_path, pdftotext_cmd) if pdf_path.suffix.lower() == ".pdf" else paginas(pdf_path, pdftotext_cmd)
            leidos.append((rel, pages))
        except Exception as exc:
            log.exception("No se pudo leer %s", rel)
            fallos.append(f"{rel}: fallo de lectura ({exc})")
    plan = plan_ocr(leidos, args.min_chars_densidad)
    for f, (_, pages) in zip(plan["documentos"], leidos):
        path = client_dir / f["file"]
        if path.suffix.lower() != ".pdf":
            unidades = imagenes_ocr(path)
            f["paginas_a_ocr"] = len(unidades)
        else:
            unidades = sorted(sum(clasificar_paginas(pages, args.min_chars_densidad), []))
        f["en_cache"] = cache.guardadas(path, [i + 1 for i in unidades])
    plan["paginas_a_ocr"] = sum(f["paginas_a_ocr"] for f in plan["documentos"])
    plan["paginas_en_cache"] = sum(f["en_cache"] for f in plan["documentos"])
    plan["tope_necesario"] = max((f["paginas_a_ocr"] for f in plan["documentos"]), default=0)
    plan["segundos_estimados"] = ((plan["paginas_a_ocr"] - plan["paginas_en_cache"])
                                  * SEGUNDOS_POR_PAGINA_OCR)
    for f in plan["documentos"]:
        log.info("  %s: %d de %d pagina(s) a OCR (%d ya en la cache)", f["file"],
                 f["paginas_a_ocr"], f["pages_total"], f["en_cache"])
    log.info("Plan: %d pagina(s) a OCR en %d documento(s), %d ya en la cache; tope necesario"
             " %d; ~%d s", plan["paginas_a_ocr"], len(leidos), plan["paginas_en_cache"],
             plan["tope_necesario"], plan["segundos_estimados"])
    return {"ok": not fallos, "solo_contar": True, "cliente_dir": str(client_dir),
            "tope_actual": args.ocr_max_pages, **plan, "warnings": fallos}


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception:
        log.exception("Fallo el volcado")
        return 1
    print(json.dumps(result, ensure_ascii=False))
    if result.get("solo_contar"):
        return 0 if result["ok"] else 1
    if not result["ok"]:

        for d in result["documentos_sin_leer"]:
            log.error("Sin leer: %s (%d pagina[s], %s)", d["file"], d["paginas"], d["motivo"])
        por_tope = [d for d in result["documentos_sin_leer"] if d["motivo"].startswith("tope")]
        if por_tope:
            log.error("Sube --ocr-max-pages a al menos %d.",
                      max(d["paginas"] for d in por_tope) + args.ocr_max_pages)
        log.error("Quedaron %d pagina(s) sin leer. Pasa --permitir-paginas-sin-ocr solo si"
                  " ya miraste esos documentos y decidiste que no aportan.",
                  result["paginas_sin_leer"])
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
