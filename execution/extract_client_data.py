"""Identifica documentos y extrae campos mediante analizadores especializados."""
import argparse
import json
import logging
import os
import re
import sys
import unicodedata
from pathlib import Path

from _document_text import documentos as listar_documentos
from _extract_common import normalize
from _ocr_cache import CacheOcr
from _parse_dni import CAMPOS_DNI, es_dni_por_mrz, numeros_del_titular, parse_dni
from _parse_experiencia import merge_experiencia, parse_experiencia, parse_relacion_experiencia
from _parse_ficha_ruc import es_ficha_ruc, parse_ficha_ruc
from _parse_ficha_ruc_personas import parse_personas_ficha_ruc
from _parse_identidad_legal import (completar_firmante_ficha, completar_identidad, parse_constancia_0710,
                                    parse_declaracion_postor, parse_promesa_fianzas, parse_vigencia)
from _promesa import mismo_proceso
from _ficha_ruc_personas import incorporar_personas
from _parse_financiero import parse_estado_situacion_financiera, parse_pdt_621, promediar_pdt_621
from _parse_licitacion import (parse_acta_buena_pro, parse_bases_integradas,
                               parse_reporte_otorgamiento, separar_reporte_y_acta)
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


def classify(filename: str) -> str:
    name = "".join(c for c in unicodedata.normalize("NFKD", filename.upper())
                   if not unicodedata.combining(c))
    if "FICHA RUC" in name or "FICHA_RUC" in name:
        return "ficha_ruc"
    if re.search(r"\bVIGENCIA(?:[ _]+DE)?[ _]+PODER\b", name) or "CERTIFICADO DE VIGENCIA" in name:
        return "vigencia_poder"
    if re.search(r"\bCONSTANCIA\b.*\b(?:RENTA|0?710)\b", name):
        return "constancia_0710"
    if "DNI" in name:
        return "dni"
    if "RELACION" in name and "SUPERVISION" in name:
        return "relacion_experiencia"
    if "EXPERIENCIA" in name:
        return "experiencia"
    if "ACTA" in name and ("BUENA PRO" in name or "BUENA_PRO" in name):
        return "acta_buena_pro"
    if re.search(r"\bACTA\s*N\W*\s*\d+\W+\d{4}\s*[-/]\s*(PSNC|PNC|LP|CP|AS|SIE|CE|SCI)\b", name):
        return "acta_buena_pro"

    if "REPORTE" in name and ("BUENA PRO" in name or "BUENA_PRO" in name):
        return "reporte_otorgamiento"
    if "BASES" in name and ("INTEGRADA" in name or "SELECCION" in name):
        return "bases_integradas"
    if "PDT" in name and "621" in name:
        return "pdt_621"
    if "ESTADO" in name and "SITUACION" in name and "FINANCIERA" in name:
        return "estado_situacion_financiera"
    return "other"


def _documentos(campos: dict | list[dict]) -> list[dict]:
    return campos if isinstance(campos, list) else [campos]


def despachar_dni(dni_docs: list[dict], result: dict) -> None:
    pendientes = []
    for doc in dni_docs:
        if doc.get("aviso"):
            result["warnings"].append(doc["aviso"])
        hojas = {campo: doc[campo] for campo in CAMPOS_DNI if doc.get(campo)}
        if not hojas:
            continue
        propio = (result["tomador"].get("dni") or {}).get("value")
        if propio and propio in numeros_del_titular(doc):
            result["tomador"].update(hojas)
            continue
        pendientes.append({"file": doc["file"], "numeros": doc.get("numeros", []),
                           **({"numero_mrz": doc["numero_mrz"]} if doc.get("numero_mrz") else {}),
                           **hojas})

        log.info("%s: %s leido(s); lo atribuye build_case.py", doc["file"],
                 ", ".join(f"{k}={v['value']}" for k, v in hojas.items()))
    if pendientes:
        result["_dni_documentos"] = pendientes


def despachar_licitacion(acta: dict | list[dict], bases: dict | list[dict], result: dict,
                         reporte: dict | list[dict] | None = None) -> None:

    actas = _documentos(acta)
    reportes = _documentos(reporte or {})
    documentos_bases = _documentos(bases)

    for campos in actas + reportes:
        for k, v in campos.items():
            if k.startswith("beneficiario_"):
                result["beneficiario"][k.removeprefix("beneficiario_")] = v
            elif k.startswith("obra_"):
                result["obra"].setdefault(k.removeprefix("obra_"), v)
    for campos in documentos_bases:
        for k, v in campos.items():
            if k.startswith("beneficiario_"):
                result["beneficiario"].setdefault(k.removeprefix("beneficiario_"), v)
            elif k.startswith("obra_"):
                result["obra"][k.removeprefix("obra_")] = v

    items = [it for campos in actas + reportes for it in campos.get("_items_buena_pro", [])]
    if items:
        result["_items_buena_pro"] = items

    fuentes_ref = [c["obra_monto_referencial"]
                   for grupo in (reportes, documentos_bases, actas)
                   for c in grupo if "obra_monto_referencial" in c]
    fuentes_adjudicado = [c["obra_monto_contrato"]
                          for grupo in (actas, reportes)
                          for c in grupo if "obra_monto_contrato" in c]
    candidatos = result.setdefault("_field_candidates", {})
    if fuentes_ref:
        result["obra"]["monto_referencial"] = fuentes_ref[0]
        candidatos["obra.monto_referencial"] = fuentes_ref
    if fuentes_adjudicado:
        result["obra"]["monto_contrato"] = fuentes_adjudicado[0]
        candidatos["obra.monto_contrato"] = fuentes_adjudicado


def despachar_patrimonio(balances: list[dict], result: dict) -> None:
    for campos in balances:
        for campo, hoja in campos.items():
            result["patrimonio"].setdefault(campo, hoja)
    if len(balances) < 2:
        return
    candidatos = result.setdefault("_field_candidates", {})
    for campo in sorted({c for campos in balances for c in campos}):
        candidatos[f"patrimonio.{campo}"] = [campos[campo] for campos in balances if campo in campos]
    result["warnings"].append(
        f"{len(balances)} estados de situación financiera: los totales que difieren quedan en"
        " conflicto; elige el que corresponde (normalmente el del último ejercicio)")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--client-dir", required=True, help="Carpeta del cliente (recorrida recursivamente)")
    p.add_argument("--out", required=True, help="Ruta del JSON de salida")
    p.add_argument("--ocr-max-pages", type=int, default=5,
                    help="Maximo de paginas a pasar por OCR por documento sin capa de texto (default: 5)")
    p.add_argument("--permitir-paginas-sin-ocr", action="store_true",
                    help="No fallar aunque queden paginas sin leer por el tope de --ocr-max-pages"
                         " o por falta de Tesseract. Mismo criterio que dump_client_text.py.")
    p.add_argument("--ocr-reintento-min-chars", type=int, default=MIN_CHARS_DENSIDAD,
                   help="Si Tesseract deja una pagina por debajo de esto, se reintenta con el"
                        f" segundo motor de OCR (PP-OCRv6, default: {MIN_CHARS_DENSIDAD}) y se"
                        " queda el texto mas largo. Es lo que lee las fotos de DNI. Con 0 se"
                        " desactiva; si el motor no esta instalado, se avisa y se sigue.")
    p.add_argument("--ocr-cache", default=None, metavar="DIR",
                   help="La carpeta de --ocr-cache del paso 1 (dump_client_text.py): las paginas"
                        " que ya leyo no vuelven a pasar por OCR. Sin ella, se relee todo.")
    p.add_argument("--ocr-lang", default="spa", help="Idioma para Tesseract (default: spa)")
    p.add_argument("--tessdata-dir", default=None,
                    help="Carpeta con los .traineddata (default: vendor/tessdata si existe, si no la del sistema)")
    p.add_argument("--pdftotext-cmd", help="Ruta a pdftotext.exe (si no se detecta sola)")
    p.add_argument("--tesseract-cmd", help="Ruta a tesseract.exe (si no se detecta sola)")
    p.add_argument("--poppler-bin", help="Carpeta bin de Poppler, para el OCR via pdf2image")
    return p.parse_args()


def run(args: argparse.Namespace) -> dict:
    client_dir = Path(args.client_dir)
    if not client_dir.is_dir():
        raise FileNotFoundError(f"No existe la carpeta del cliente: {client_dir}")

    pdftotext_cmd, tesseract_cmd = resolve_tools(args)
    if not args.poppler_bin:
        args.poppler_bin = str(Path(pdftotext_cmd).parent)
    args.tessdata_dir = resolve_tessdata(args.tessdata_dir)
    cache = CacheOcr.desde_args(args, tesseract_cmd)

    result: dict = {
        "cliente_dir": str(client_dir),
        "tomador": {},
        "beneficiario": {},
        "obra": {},
        "patrimonio": {},
        "experiencia_ejecutadas": [],
        "warnings": [],
        "_raw_documents": [],
        "_field_candidates": {},
    }

    pdf_files, copias = listar_documentos(client_dir, {".pdf"})
    for copia, original in copias:

        result["warnings"].append(f"{copia.relative_to(client_dir)}: idéntico a"
                                  f" {original.relative_to(client_dir)}, no se parseó")
    if not pdf_files:
        result["warnings"].append("No se encontraron PDFs en la carpeta del cliente.")

    constancia_records: list[dict] = []
    relacion_records: list[dict] = []
    pdt_621_records: list[dict] = []
    balances: list[dict] = []

    sin_leer: list[dict] = []

    acta_fields: list[dict] = []
    reporte_fields: list[dict] = []
    bases_fields: list[dict] = []

    dni_docs: list[dict] = []
    constancias_identidad: list[dict] = []
    vigencias: list[dict] = []
    declaraciones: list[tuple[dict, dict]] = []
    promesas: list[tuple[str, dict]] = []

    for pdf_path in pdf_files:
        rel = str(pdf_path.relative_to(client_dir))
        doc_type = classify(pdf_path.name)
        log.info("Procesando [%s] %s", doc_type, rel)
        try:
            pages = pdftotext_pages(pdf_path, pdftotext_cmd)
        except Exception as exc:
            log.exception("No se pudo leer %s", rel)
            result["warnings"].append(f"{rel}: fallo pdftotext ({exc})")
            continue

        pages_total = len(pages)
        vacias = [i for i, pg in enumerate(pages) if len(pg.strip()) <= MIN_CHARS_PAGINA]
        paginas_ocr = 0
        log.info("  %d paginas, %d con texto extraible", pages_total, pages_total - len(vacias))

        if doc_type == "other" and pages:
            encabezado = normalize(" ".join(pages[0].splitlines()[:10])).upper()
            if "ACTA" in encabezado and re.search(r"OTORGA(?:MIENTO)?\s+(?:DE\s+)?(?:LA\s+)?BUENA PRO", encabezado):
                doc_type = "acta_buena_pro"
        if doc_type == "other":
            primera = pages[0] if pages and len(pages[0].strip()) > MIN_CHARS_PAGINA else (cache.guardado(pdf_path, 1) or "")
            if es_ficha_ruc([primera]):
                doc_type = "ficha_ruc"
                log.info("  Ficha RUC reconocida por su cabecera (el nombre no lo dice)")
            elif parse_vigencia([primera], rel, "ocr"):
                doc_type = "vigencia_poder"
            elif parse_constancia_0710([primera], rel, "ocr"):
                doc_type = "constancia_0710"
            elif es_dni_por_mrz(primera):

                doc_type = "dni"
                log.info("  DNI reconocido por su MRZ (el nombre no lo dice)")
            else:

                disponibles = [p if len(p.strip()) > MIN_CHARS_PAGINA else (cache.guardado(pdf_path, i) or "")
                               for i, p in enumerate(pages, 1)]
                if (declaracion := parse_declaracion_postor(disponibles, rel, "regex"))[0]:
                    declaraciones.append(declaracion)
                if (promesa := parse_promesa_fianzas(disponibles, rel, "regex"))[1]:
                    promesas.append(promesa)

        if doc_type == "other":
            result["_raw_documents"].append({
                "file": rel, "doc_type": doc_type, "method": "sin_parser",
                "pages_total": pages_total, "pages_ocr": 0,
            })
            continue

        if doc_type in ("vigencia_poder", "constancia_0710"):
            vacias = [i for i in vacias if i < 2]
        paginas_ppocr = 0
        if vacias and tesseract_cmd:
            a_ocr = vacias[:args.ocr_max_pages]
            log.info("  %d de %d pagina(s) sin texto: OCR de %d", len(vacias), pages_total, len(a_ocr))
            for idx in a_ocr:
                detalles: dict = {}
                try:
                    pages[idx] = cache.leer(pdf_path, idx + 1, detalles, lambda d: ocr_page(
                        pdf_path, idx + 1, tesseract_cmd, args.poppler_bin, args.ocr_lang,
                        args.tessdata_dir, d, args.ocr_reintento_min_chars))
                    paginas_ocr += 1
                    paginas_ppocr += detalles.get("motor", "tesseract") != "tesseract"
                except Exception as exc:
                    log.exception("  OCR fallo en pagina %d de %s", idx + 1, rel)
                    result["warnings"].append(f"{rel} pagina {idx + 1}: fallo OCR ({exc})")
            if len(vacias) > len(a_ocr):
                sin_hacer = len(vacias) - len(a_ocr)
                sin_leer.append({"file": rel, "paginas": sin_hacer,
                                  "motivo": f"tope --ocr-max-pages={args.ocr_max_pages}"})
                result["warnings"].append(
                    f"{rel}: {sin_hacer} pagina(s) sin texto quedaron sin OCR"
                    f" (tope --ocr-max-pages={args.ocr_max_pages}); se parsean en blanco.")
        elif vacias:
            sin_leer.append({"file": rel, "paginas": len(vacias),
                              "motivo": "sin Tesseract disponible"})
            result["warnings"].append(
                f"{rel}: {len(vacias)} pagina(s) sin capa de texto y sin Tesseract disponible;"
                " se parsean en blanco.")

        if not vacias:
            method = "text"
        elif paginas_ocr == 0:
            method = "sin_texto"
        elif len(vacias) == pages_total:
            method = "ocr"
        else:
            method = "mixto"

        result["_raw_documents"].append({
            "file": rel, "doc_type": doc_type, "method": method,
            "pages_total": pages_total, "pages_ocr": paginas_ocr, "pages_ppocr": paginas_ppocr,
        })

        if doc_type == "ficha_ruc":
            fields = parse_ficha_ruc(pages, rel, "text" if method == "text" else "ocr")
            personas = parse_personas_ficha_ruc(pages, rel, "text" if method == "text" else "ocr")
            incorporar_personas(result, personas, (fields.get("ruc") or {}).get("value"))
            result["tomador"].update(fields)
        elif doc_type == "vigencia_poder":
            if campos := parse_vigencia(pages, rel, "text" if method == "text" else "ocr"):
                vigencias.append(campos)
        elif doc_type == "constancia_0710":
            if campos := parse_constancia_0710(pages, rel, "text" if method == "text" else "ocr"):
                constancias_identidad.append(campos)
        elif doc_type == "experiencia":
            records = parse_experiencia(pages, rel)
            constancia_records.extend(records)
            if not records:
                result["warnings"].append(f"{rel}: no se identifico ninguna 'Constancia de Prestacion' con datos completos.")
        elif doc_type == "relacion_experiencia":
            records = parse_relacion_experiencia(pages, rel)
            relacion_records.extend(records)
            if not records:
                result["warnings"].append(f"{rel}: no se pudo parsear ninguna fila de la relacion de experiencia.")
        elif doc_type in ("acta_buena_pro", "reporte_otorgamiento"):
            paginas_reporte, paginas_acta = separar_reporte_y_acta(pages, doc_type)
            if any(paginas_reporte):
                reporte_fields.append(parse_reporte_otorgamiento(paginas_reporte, rel))
            if any(paginas_acta):
                acta_fields.append(parse_acta_buena_pro(paginas_acta, rel))
        elif doc_type == "bases_integradas":
            bases_fields.append(parse_bases_integradas(pages, rel))
        elif doc_type == "pdt_621":
            rec = parse_pdt_621(pages, rel)
            if rec:
                pdt_621_records.append(rec)
            else:
                result["warnings"].append(f"{rel}: no se pudo leer 'Ingresos Netos' (casilla 301).")
        elif doc_type == "estado_situacion_financiera":
            balances.append(parse_estado_situacion_financiera(pages, rel))
        elif doc_type == "dni":

            parsed = parse_dni(pages, rel, "text" if method == "text" else "ocr")
            if parsed:
                dni_docs.append({"file": rel, **parsed})

    completar_identidad(result, constancias_identidad, vigencias, declaraciones)
    completar_firmante_ficha(result)
    despachar_licitacion(acta_fields, bases_fields, result, reporte_fields)
    proceso = result['obra'].get('nomenclatura_proceso', {}).get('value')
    if proceso:
        vigentes = [campos for texto, campos in promesas if mismo_proceso(texto, proceso)]
        identidades = {(s['tomador']['razon_social']['value'], s['representante']['dni']['value'],
                        s['representante']['nombre']['value']) for s in vigentes}
        if len(identidades) == 1:
            result['consorcio'] = vigentes[0]
        elif vigentes:
            result['warnings'].append('Hay promesas del mismo proceso con distintos representantes o nombres. Confirma los datos del consorcio.')
    despachar_patrimonio(balances, result)
    despachar_dni(dni_docs, result)

    result["_ficha_ruc"] = any(d["doc_type"] == "ficha_ruc" for d in result["_raw_documents"])
    if not result["_ficha_ruc"]:
        result["warnings"].append(
            "Ficha RUC: no hay ninguna en la carpeta (ni por el nombre del PDF ni por la"
            " cabecera de su primera pagina). Completa o comprueba los datos del tomador"
            " con la ficha antes de entregar.")

    ingresos, avisos_pdt = promediar_pdt_621(pdt_621_records)
    result["warnings"].extend(avisos_pdt)
    if ingresos:
        result["tomador"]["ingresos_mensuales"] = ingresos

    if relacion_records:
        result["experiencia_ejecutadas"] = merge_experiencia(relacion_records, constancia_records)
    else:
        result["experiencia_ejecutadas"] = constancia_records

    result["_sin_leer"] = sin_leer
    result["_paginas_desde_cache"] = cache.aciertos
    return result


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception:
        log.exception("Fallo la extraccion")
        return 1

    desde_cache = result.pop("_paginas_desde_cache")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Escrito %s", out_path)

    sin_leer = result["_sin_leer"]
    paginas_sin_leer = sum(d["paginas"] for d in sin_leer)
    ok = paginas_sin_leer == 0 or args.permitir_paginas_sin_ocr
    print(json.dumps({
        "ok": ok,
        "out": str(out_path),
        "ficha_ruc": result["_ficha_ruc"],
        "tomador_campos": len(result["tomador"]),
        "beneficiario_campos": len(result["beneficiario"]),
        "obra_campos": len(result["obra"]),
        "patrimonio_campos": len(result["patrimonio"]),
        "experiencia_registros": len(result["experiencia_ejecutadas"]),
        "paginas_sin_leer": paginas_sin_leer,
        "documentos_sin_leer": sin_leer,
        "paginas_desde_cache": desde_cache,
        "warnings": len(result["warnings"]),
    }, ensure_ascii=False))
    if not ok:
        for d in sin_leer:
            log.error("Sin leer: %s (%d pagina[s], %s)", d["file"], d["paginas"], d["motivo"])
        por_tope = [d for d in sin_leer if d["motivo"].startswith("tope")]
        if por_tope:
            log.error("Sube --ocr-max-pages a al menos %d.",
                      max(d["paginas"] for d in por_tope) + args.ocr_max_pages)
        log.error("Quedaron %d pagina(s) sin leer: el JSON puede tener huecos que no son"
                  " huecos de los documentos. Pasa --permitir-paginas-sin-ocr solo si ya"
                  " miraste esos documentos y decidiste que no aportan.", paginas_sin_leer)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
