"""Organiza la selección de páginas y documentos de un proyecto."""
import argparse
import hashlib
import io
import json
import logging
import os
import sys
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from _expediente_experiencias import verificar_paginas
from empaquetar_expediente import _huella_pagina

log = logging.getLogger(__name__)


def preparar(grupos: dict, destino: Path, oferta_incompleta: bool = False) -> dict:
    if set(grupos) != {"buena_pro", "bases", "oferta"}:
        raise ValueError("Proyecto requiere buena_pro, bases y oferta")
    nombres = {"buena_pro": "Buena pro.pdf", "bases": "Bases integradas.pdf",
               "oferta": "Oferta recibida - incompleta.pdf" if oferta_incompleta else "Oferta completa.pdf"}
    preparados = []
    usados = set()

    for rol, partes in grupos.items():
        if not partes:
            raise ValueError(f"Faltan documentos de {rol}")
        paginas, fuentes, writer = [], [], PdfWriter()
        for entrada in partes:
            path = Path(entrada).resolve()
            clave = str(path).casefold()
            if clave in usados:
                raise ValueError(f"Fuente duplicada en Proyecto: {path.name}")
            usados.add(clave)
            if path.suffix.lower() != ".pdf" or not path.is_file():
                raise ValueError(f"No es un PDF existente: {path}")
            if path == (destino / nombres[rol]).resolve():
                raise ValueError("El destino no puede sobrescribir una fuente")
            reader = PdfReader(path)
            if reader.is_encrypted or not reader.pages:
                raise ValueError(f"PDF vacío o cifrado: {path.name}")
            fuentes.append({"archivo": str(path), "paginas": len(reader.pages),
                            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
            for numero, page in enumerate(reader.pages, 1):
                writer.add_page(page)
                paginas.append((path, numero))
        if len(partes) == 1:
            datos = Path(partes[0]).read_bytes()
        else:
            buffer = io.BytesIO()
            writer.write(buffer)
            datos = buffer.getvalue()
        verificar_paginas(datos, paginas, _huella_pagina)
        preparados.append((rol, nombres[rol], datos, fuentes, len(paginas)))
    esperados = set(nombres.values())
    if destino.exists():
        sobrantes = [p.name for p in destino.iterdir() if p.name not in esperados]
        if sobrantes:
            raise ValueError("Proyecto contiene archivos ajenos o versiones anteriores: " + ", ".join(sobrantes)
                             + ". Conservarlos fuera de la entrega antes de continuar.")
    destino.mkdir(parents=True, exist_ok=True)
    resultados = []
    for rol, nombre, datos, fuentes, cantidad in preparados:
        path = destino / nombre
        parcial = path.with_suffix(".pdf.parcial")
        try:
            parcial.write_bytes(datos)
            os.replace(parcial, path)
        finally:
            parcial.unlink(missing_ok=True)
        resultados.append({"tipo": rol, "archivo": str(path), "paginas": cantidad,
                           "sha256": hashlib.sha256(datos).hexdigest(), "fuentes": fuentes})
    return {"ok": True, "archivos": resultados, "oferta_completa": not oferta_incompleta,
            "avisos": ["Oferta incompleta: se unieron únicamente los documentos recibidos"]
                       if oferta_incompleta else []}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for rol in ("buena-pro", "bases", "oferta"):
        parser.add_argument("--" + rol, nargs="+", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--oferta-incompleta", action="store_true")
    parser.add_argument("--registro", help="JSON de procedencia fuera de Proyecto")
    args = parser.parse_args()
    try:
        destino = Path(args.out_dir).resolve()
        registro = Path(args.registro).resolve() if args.registro else None
        if registro and registro.is_relative_to(destino):
            raise ValueError("El registro debe guardarse fuera de Proyecto")
        resultado = preparar({"buena_pro": args.buena_pro, "bases": args.bases,
                              "oferta": args.oferta}, destino, args.oferta_incompleta)
        if registro:
            registro.parent.mkdir(parents=True, exist_ok=True)
            registro.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(resultado, ensure_ascii=False))
        return 0
    except Exception as exc:
        log.exception("No se pudo preparar Proyecto")
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
