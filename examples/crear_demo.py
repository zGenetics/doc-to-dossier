"""Genera únicamente archivos ficticios en una carpeta nueva."""
import argparse
import json
from pathlib import Path

from docx import Document
from openpyxl import Workbook


def crear(destino, conflicto=False):
    destino.mkdir(parents=True, exist_ok=False)
    entrada = destino / "entrada"
    formatos = destino / "formatos"
    entrada.mkdir()
    formatos.mkdir()

    nota = Document()
    nota.add_paragraph("Referencia: DEMO-42")
    nota.add_paragraph("Proyecto: Biblioteca de prueba")
    nota.save(entrada / "solicitud.docx")
    datos = Workbook()
    datos.active.append(["Referencia: DEMO-99" if conflicto else "Referencia: DEMO-42"])
    datos.active.append(["Unidades: 12"])
    datos.save(entrada / "detalle.xlsx")

    perfil = {
        "caso.referencia": {"patron": r"Referencia: *(DEMO-\d+)", "min_fuentes": 1 if conflicto else 2},
        "caso.proyecto": {"patron": r"Proyecto: *([^\r\n|]+)"},
        "caso.unidades": {"patron": r"Unidades: *(\d+)"},
    }
    (destino / "perfil.json").write_text(
        json.dumps(perfil, ensure_ascii=False, indent=2), encoding="utf-8")

    ficha = Document()
    ficha.add_heading("{{caso.proyecto}}", 0)
    ficha.add_paragraph("Referencia: {{caso.referencia}}")
    ficha.add_paragraph("Cantidad solicitada: {{caso.unidades}}")
    ficha.save(formatos / "ficha.docx")
    control = Workbook()
    control.active.append(["Referencia", "Proyecto", "Unidades"])
    control.active.append(["{{caso.referencia}}", "{{caso.proyecto}}", "{{caso.unidades}}"])
    control.save(formatos / "control.xlsx")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destino", type=Path)
    parser.add_argument("--conflicto", action="store_true")
    args = parser.parse_args()
    crear(args.destino, args.conflicto)
