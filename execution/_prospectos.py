import re

from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation


COLUMNAS_V1 = ["Proceso", "Tipo postor", "Consorcio", "N°", "Razón social", "RUC", "Representante", "Rol",
               "Teléfono(s)", "Correo", "Correo común consorcio", "Domicilio legal", "MYPE", "Revisar",
               "PDF Anexo 1", "Archivo origen", "Pág.", "Captado", "Estado llamada", "Fecha llamada",
               "Responsable", "Notas"]
COLUMNAS = [("Proceso", 34), ("Tipo postor", 13), ("Consorcio", 26), ("N°", 5), ("Razón social", 34),
            ("RUC", 13), ("Representante", 28), ("Rol", 9),
            ("% part.", 7), ("Ejecuta obra", 9), ("Roles en la promesa", 30), ("PDF Promesa", 12),
            ("Teléfono(s)", 14), ("Correo", 28),
            ("Correo común consorcio", 26), ("Domicilio legal", 40), ("MYPE", 7), ("Revisar", 36),
            ("PDF Anexo 1", 12), ("Archivo origen", 24), ("Pág.", 6), ("Captado", 11),
            ("Estado llamada", 15), ("Fecha llamada", 13), ("Responsable", 14), ("Notas", 30)]

HUMANAS = ("Estado llamada", "Fecha llamada", "Responsable", "Notas")


PROMESA = ("% part.", "Ejecuta obra", "Roles en la promesa", "PDF Promesa")
ENLACES = ("PDF Anexo 1", "PDF Promesa")
ESTADOS = "Pendiente,Llamado,No contesta,Interesado,No interesado,Cliente"
I = {nombre: i for i, (nombre, _) in enumerate(COLUMNAS)}

AZUL, VERDE, AMBAR = "1F3864", "375623", "FFE699"
ENLACE = Font(color="0563C1", underline="single")
EJECUTA = {True: "Sí", False: "No", None: "?"}


def _promesa(promesa: dict | None, i: int) -> tuple[dict, list[str]]:
    if not promesa or not promesa.get("aplica"):
        return {}, []
    if not promesa.get("encontrada"):
        return {}, list(promesa.get("avisos", []))
    if i >= len(promesa["integrantes"]):
        return {}, ["la promesa no corresponde a este Anexo 1: repetir captar_promesa.py"]
    it = promesa["integrantes"][i]
    valores = {"% part.": it["pct"] if it["pct"] is not None else "", "Ejecuta obra": EJECUTA[it["ejecuta"]],
               "Roles en la promesa": "; ".join(it["roles"]), "PDF Promesa": "abrir" if promesa.get("recorte") else ""}
    return valores, promesa.get("avisos", []) + it["avisos"]


def filas(anexo: dict, enlace_pdf: str, captado, promesa: dict | None = None,
          enlace_promesa: str = "") -> list[tuple[list, dict]]:

    consorcio = anexo["tipo"] == "CONSORCIO"
    salida = []
    for i, e in enumerate(anexo["empresas"], 1):
        de_promesa, avisos_promesa = _promesa(promesa, i - 1)
        avisos = anexo.get("avisos", []) + e["avisos"] + avisos_promesa
        fila = [""] * len(COLUMNAS)
        valores = {"Proceso": anexo["proceso"], "Tipo postor": anexo["tipo"], "Consorcio": anexo["consorcio"],
                   "N°": i if consorcio else "", "Razón social": e["razon_social"], "RUC": e["ruc"],
                   "Representante": anexo["representante"], "Rol": anexo["rol_representante"], **de_promesa,
                   "Teléfono(s)": e["telefonos"], "Correo": e["correo"], "Correo común consorcio": anexo["correo_comun"],
                   "Domicilio legal": e["domicilio"], "MYPE": e["mype"], "Revisar": "; ".join(avisos),
                   "PDF Anexo 1": "abrir", "Archivo origen": anexo["archivo"], "Pág.": anexo["paginas_anexo"][0],
                   "Captado": captado, "Estado llamada": "Pendiente"}
        for nombre, valor in valores.items():
            fila[I[nombre]] = valor
        salida.append((fila, {"PDF Anexo 1": enlace_pdf,
                              "PDF Promesa": enlace_promesa if de_promesa.get("PDF Promesa") else ""}))
    return salida


def clave(fila: list) -> tuple[str, str]:
    proceso = re.sub(r"\W+", "", str(fila[I["Proceso"]] or "")).upper()
    return proceso, str(fila[I["RUC"]] or "") or str(fila[I["Razón social"]] or "").upper()


def encabezado(ws) -> None:
    ws.append([c for c, _ in COLUMNAS])
    for col, (nombre, ancho) in enumerate(COLUMNAS, 1):
        c = ws.cell(1, col)
        c.fill = PatternFill("solid", fgColor=VERDE if nombre in HUMANAS else AZUL)
        c.font = Font(bold=True, color="FFFFFF")
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[c.column_letter].width = ancho
    dv = DataValidation(type="list", formula1=f'"{ESTADOS}"', allow_blank=True)
    ws.add_data_validation(dv)
    letra = ws.cell(1, I["Estado llamada"] + 1).column_letter
    dv.add(f"{letra}2:{letra}5000")
    ws.freeze_panes = "F2"
    ws.page_setup.orientation = "landscape"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0


def enlazar(ws, r: int, columna: str, destino: str) -> None:
    if destino and ws.cell(r, I[columna] + 1).value:
        celda = ws.cell(r, I[columna] + 1)
        celda.hyperlink, celda.font = destino, ENLACE


def agregar(ws, fila: list, enlaces: dict) -> None:
    ws.append(fila)
    r = ws.max_row
    for c in ws[r]:
        c.alignment = Alignment(wrap_text=True, vertical="top")
    if fila[I["Revisar"]]:
        ws.cell(r, I["Revisar"] + 1).fill = PatternFill("solid", fgColor=AMBAR)
    ws.cell(r, I["RUC"] + 1).number_format = "@"
    ws.cell(r, I["Captado"] + 1).number_format = "dd/mm/yyyy"
    for columna, destino in enlaces.items():
        enlazar(ws, r, columna, destino)
    ws.auto_filter.ref = ws.dimensions


LEYENDA = [
    ("Columnas azules", "Las llena el sistema al captar. No se editan: si están mal, se corrige el extractor."),
    ("Columnas verdes", "Las llena el equipo al llamar. El sistema nunca las sobrescribe."),
    ("Celda ámbar en Revisar", "El OCR dejó un dato dudoso o vacío: confirmar contra el PDF del Anexo 1."),
    ("Domicilio legal", "No se valida: puede traer errores de OCR aunque Revisar esté vacío. Confirmarlo en el "
                        "PDF antes de usarlo en un documento."),
    ("Una fila por empresa", "Un consorcio de 3 empresas son 3 filas con el mismo proceso y consorcio."),
    ("% part. y Roles en la promesa", "Salen de la promesa de consorcio de ESTE proceso (las de experiencias "
                                      "pasadas no cuentan). Roles: lo que la promesa le asigna a cada empresa."),
    ("Ejecuta obra", "Sí solo si una única empresa se declara responsable de la ejecución de la obra; '?' si "
                     "ninguna o varias lo dicen. Nunca se deduce del %: confirmar con el contrato de consorcio. "
                                      "Verificar el alcance en los documentos."),
    ("Sin duplicados", "Clave proceso + RUC: volver a captar la misma oferta no agrega filas."),
    ("Enlaces", "Funcionan abriendo el Excel con Excel de escritorio desde su carpeta (o la carpeta descomprimida)."),
]


def leyenda(wb, extra: list[tuple[str, str]] = ()) -> None:
    ws = wb.create_sheet("Leyenda")
    for fila in list(LEYENDA) + list(extra):
        ws.append(list(fila))
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 24, 95
    for c in ws["A"]:
        c.font = Font(bold=True)
