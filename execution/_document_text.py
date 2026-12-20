import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
from io import BytesIO
import re
from pathlib import Path
import tempfile
import zipfile
from xml.etree import ElementTree as ET

EXTENSIONES = {".pdf", ".docx", ".xlsx", ".xlsm", ".png", ".jpg", ".jpeg"}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


SEPARADOR_CAPA = "--- capa de texto del PDF (la pagina se leyo tambien por OCR) ---"


def unidades(path):
    path = Path(path)
    ext = path.suffix.lower()
    if ext in (".png", ".jpg", ".jpeg"):
        return [("", path.read_bytes())]
    resultado = []
    if ext == ".docx":
        with zipfile.ZipFile(path) as z:
            for name in sorted(n for n in z.namelist() if n == "word/document.xml" or
                               (n.startswith(("word/header", "word/footer")) and n.endswith(".xml"))):
                root = ET.fromstring(z.read(name))
                body = root.find(W + "body")
                bloques = list(body if body is not None else root)
                lineas = []
                for block in bloques:
                    if block.tag == W + "tbl":
                        for tr in block.findall(W + "tr"):
                            lineas.append(" | ".join(" ".join(t.text or "" for t in tc.iter(W + "t")) for tc in tr.findall(W + "tc")))
                    else:
                        lineas.append(" ".join(t.text or "" for t in block.iter(W + "t")))
                for start in range(0, len(lineas), 100):
                    texto = "\n".join(lineas[start:start + 100]).strip()
                    if texto:
                        resultado.append((f"[Sección lógica DOCX: {name}, bloque {start // 100 + 1}; no página impresa]\n" + texto, None))
            for name in sorted(n for n in z.namelist() if n.startswith("word/media/")):
                if Path(name).name.lower().startswith("hdphoto") and name.lower().endswith(".wdp"):

                    continue
                if Path(name).suffix.lower() not in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"):
                    raise ValueError(f"Imagen incrustada sin adaptador: {name}. Convertir el documento a PDF para lectura completa.")
                resultado.append(("", z.read(name)))
    elif ext in (".xlsx", ".xlsm"):
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=False)
        cached = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in book:
                lineas = []
                for row in sheet:
                    cells = []
                    for cell in row:
                        value = cell.value
                        if value is None:
                            continue
                        if cell.data_type == "f":
                            value = cached[sheet.title][cell.coordinate].value
                            if value is None:
                                value = "[FÓRMULA SIN RESULTADO GUARDADO: requiere recalcular en Excel]"
                        cells.append(f"{cell.coordinate}: {valor_visible(value, cell.number_format)}")
                    if cells:
                        lineas.append(" | ".join(cells))
                for start in range(0, len(lineas), 100):
                    resultado.append((f"[Hoja {sheet.title}, bloque lógico {start // 100 + 1}; no página impresa]\n" + "\n".join(lineas[start:start + 100]), None))
            with zipfile.ZipFile(path) as z:
                for name in sorted(n for n in z.namelist() if n.startswith("xl/media/")):
                    resultado.append(("", z.read(name)))
        finally:
            book.close()
            cached.close()
    else:
        raise ValueError(f"Formato sin adaptador: {ext}")
    return resultado or [("", None)]


def documentos(carpeta, extensiones=EXTENSIONES):
    import hashlib
    carpeta = Path(carpeta)
    archivos = sorted((p for p in carpeta.rglob("*") if p.is_file() and p.suffix.lower() in extensiones),
                      key=lambda p: (len(p.name), str(p).lower()))
    vistos, unicos, copias = {}, [], []
    for p in archivos:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for bloque in iter(lambda: f.read(1 << 20), b""):
                h.update(bloque)
        if h.digest() in vistos:
            copias.append((p, vistos[h.digest()]))
        else:
            vistos[h.digest()] = p
            unicos.append(p)
    return sorted(unicos), copias


def valor_visible(valor, formato):
    if isinstance(valor, dt.datetime):
        return valor.strftime("%d/%m/%Y" if valor.time() == dt.time() else "%d/%m/%Y %H:%M")
    if isinstance(valor, dt.date):
        return valor.strftime("%d/%m/%Y")
    seccion = (formato or "General").split(";")[0]
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not re.search(r"[0#]", seccion):
        return valor
    decimales = len(m.group(1)) if (m := re.search(r"\.([0#]+)", seccion)) else 0
    numero = Decimal(str(valor)) * (100 if "%" in seccion else 1)
    numero = numero.quantize(Decimal(1).scaleb(-decimales), rounding=ROUND_HALF_UP)
    miles = "," in seccion.split(".")[0]
    return f"{numero:{',' if miles else ''}.{decimales}f}" + ("%" if "%" in seccion else "")


def paginas(path, pdftotext_cmd):
    if Path(path).suffix.lower() == ".pdf":
        from _pdf_text import pdftotext_pages
        return pdftotext_pages(path, pdftotext_cmd)
    return [texto for texto, _ in unidades(path)]


def imagenes_ocr(path):
    return [i for i, (_, image) in enumerate(unidades(path)) if image is not None]


def ocr_unidad(path, numero, tesseract, poppler, lang, tessdata, detalles, minimo, work):
    from _pdf_text import ocr_page
    if Path(path).suffix.lower() == ".pdf":
        return ocr_page(path, numero, tesseract, poppler, lang, tessdata, detalles, minimo)
    from PIL import Image, ImageOps
    image = unidades(path)[numero - 1][1]
    if image is None:
        return unidades(path)[numero - 1][0]
    with tempfile.TemporaryDirectory(prefix="imagen-", dir=work) as td:
        pdf = Path(td) / "imagen.pdf"
        with Image.open(BytesIO(image)) as original:
            ImageOps.exif_transpose(original).convert("RGB").save(pdf, "PDF", resolution=150)
        return ocr_page(pdf, 1, tesseract, poppler, lang, tessdata, detalles, minimo)
