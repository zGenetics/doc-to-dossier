import argparse
import glob
import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(Path(__file__).stem)

FORM_FEED = "\f"


MIN_CHARS_PAGINA = 15


MIN_CHARS_DENSIDAD = 400


RAIZ = Path(__file__).resolve().parent.parent
VENDOR = RAIZ / "vendor"


def find_tool(cli_value: str | None, exe_name: str, glob_fallbacks: list[str]) -> str | None:
    if cli_value:
        if not Path(cli_value).exists():
            raise FileNotFoundError(f"No existe la ruta indicada para {exe_name}: {cli_value}")
        return cli_value
    for pattern in glob_fallbacks:
        matches = glob.glob(pattern)
        if matches:
            return matches[0]
    return shutil.which(exe_name)


def resolve_tools(args: argparse.Namespace) -> tuple[str, str | None]:
    pdftotext = find_tool(
        args.pdftotext_cmd,
        "pdftotext",
        [str(VENDOR / "poppler" / "Library" / "bin" / "pdftotext.exe"),
         r"C:\Program Files\poppler*\Library\bin\pdftotext.exe",
         os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\oschwartz10612.Poppler_*\poppler-*\Library\bin\pdftotext.exe")],
    )
    if not pdftotext:
        raise RuntimeError(
            "No se encontro pdftotext (Poppler). Instalalo o pasa --pdftotext-cmd con la ruta."
        )
    tesseract = find_tool(
        args.tesseract_cmd,
        "tesseract",
        [str(VENDOR / "tesseract" / "tesseract.exe"),
         r"C:\Program Files\Tesseract-OCR\tesseract.exe"],
    )
    if not tesseract:
        log.warning("No se encontro Tesseract: las paginas sin capa de texto se quedaran sin extraer.")
    return pdftotext, tesseract


TESSDATA_DIR = VENDOR / "tessdata"


def resolve_tessdata(cli_value: str | None) -> str | None:
    if cli_value:
        return cli_value
    return str(TESSDATA_DIR) if TESSDATA_DIR.is_dir() else None


MAX_PATH_POPPLER = 259


def comprobar_ruta_poppler(pdf_path: Path) -> None:
    ruta = str(pdf_path.resolve())
    if len(ruta) > MAX_PATH_POPPLER:
        raise RuntimeError(
            f"Ruta demasiado larga para Poppler ({len(ruta)} caracteres; el maximo es "
            f"{MAX_PATH_POPPLER}): {ruta}. Mueve la carpeta de trabajo mas cerca de la raiz "
            f"del disco (p.ej. C:\\Documentos) o acorta el nombre del archivo.")


def pdftotext_pages(pdf_path: Path, pdftotext_cmd: str) -> list[str]:
    comprobar_ruta_poppler(pdf_path)
    result = subprocess.run(
        [pdftotext_cmd, "-layout", str(pdf_path), "-"],
        capture_output=True, timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(f"pdftotext fallo en {pdf_path.name}: {result.stderr.decode(errors='replace')}")
    text = result.stdout.decode("utf-8", errors="replace")
    pages = text.split(FORM_FEED)
    if pages and pages[-1].strip() == "":
        pages = pages[:-1]
    return pages


PALABRAS_ANCLA = frozenset("""
de del el en que por con para una uno como este esta esto entre sobre desde hasta
cuando donde sus nos les fecha nombre numero documento registro partida empresa
sociedad senor firma titular contrato solicitud
""".split())


_SIN_TILDE = str.maketrans({"á": "a", "é": "e", "í": "i", "ó": "o",
                            "ú": "u", "ü": "u", "ñ": "n"})


def legibilidad(texto: str) -> int:
    tokens = re.findall(r"[a-záéíóúüñ]{2,}",
                        texto.lower().translate(_SIN_TILDE))
    return sum(1 for t in tokens if t in PALABRAS_ANCLA)


def proponer_rotacion(imagen, page_num: int) -> int:
    import pytesseract

    try:
        osd = pytesseract.image_to_osd(imagen, output_type=pytesseract.Output.DICT)
    except Exception as exc:
        log.warning("Pagina %d: no se pudo detectar la orientacion (%s). Se reconoce tal"
                    " cual; si el texto sale ilegible, falta osd.traineddata en la carpeta"
                    " de tessdata.", page_num, exc)
        return 0
    return int(osd.get("rotate", 0)) % 360


def elegir_orientacion(imagen, propuesta: int, leer, page_num: int = 0) -> tuple[str, int]:
    propuesta %= 360
    if not propuesta:
        return leer(imagen), 0

    opuesta = (propuesta + 180) % 360

    candidatos = [(legibilidad(t), g, t) for g, t in
                  ((g, leer(imagen if not g else imagen.rotate(-g, expand=True)))
                   for g in (propuesta, opuesta))]
    puntos, grados, texto = max(candidatos, key=lambda c: c[0])

    if grados == propuesta:
        log.info("Pagina %d: contenido a %d grados, se endereza (%d palabra[s] frente a %d"
                 " de la alternativa)", page_num, grados, puntos, candidatos[1][0])
    else:
        log.warning("Pagina %d: el OSD propuso %d grados pero el texto sale mejor a %d"
                    " (%d palabra[s] frente a %d); se descarta la propuesta.",
                    page_num, propuesta, grados, puntos, candidatos[0][0])
    return texto, grados


_RELLENO_MRZ_RE = re.compile(r"<{8,}")


def mrz_sin_leer(texto: str) -> bool:
    if not _RELLENO_MRZ_RE.search(texto):
        return False
    from _parse_dni import tarjetas_mrz
    return not tarjetas_mrz(texto)


def necesita_reintento(texto: str, umbral: int) -> bool:
    return umbral > 0 and (len(texto.strip()) < umbral or mrz_sin_leer(texto))


def elegir_texto(texto_tesseract: str, leer_neuronal, umbral: int) -> tuple[str, str]:
    if not necesita_reintento(texto_tesseract, umbral):
        return texto_tesseract, "tesseract"
    texto_neuronal = leer_neuronal()
    if mrz_sin_leer(texto_tesseract):
        from _parse_dni import tarjetas_mrz
        if tarjetas_mrz(texto_neuronal):
            return texto_neuronal, _ETIQUETA_NEURONAL
    if len(texto_neuronal.strip()) > len(texto_tesseract.strip()):
        return texto_neuronal, _ETIQUETA_NEURONAL
    return texto_tesseract, "tesseract"


_ETIQUETA_NEURONAL = "ppocrv6"
_aviso_neuronal_dado = False


def _leer_neuronal_si_disponible(imagen, page_num: int):
    global _aviso_neuronal_dado
    import _ocr_ppocr

    ok, motivo = _ocr_ppocr.disponible()
    if not ok:
        if not _aviso_neuronal_dado:
            log.warning("Pagina %d: sin segundo motor de OCR (%s). Las paginas que Tesseract"
                        " deje flojas -- fotos de DNI, sobre todo -- saldran como hasta ahora.",
                        page_num, motivo)
            _aviso_neuronal_dado = True
        return None
    return lambda: _ocr_ppocr.reconocer(imagen)


def ocr_page(pdf_path: Path, page_num: int, tesseract_cmd: str, poppler_bin: str | None,
             lang: str = "spa", tessdata_dir: str | None = None,
             detalles: dict | None = None,
             reintento_min_chars: int = MIN_CHARS_DENSIDAD) -> str:

    import pytesseract
    from pdf2image import convert_from_path

    comprobar_ruta_poppler(pdf_path)
    pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
    images = convert_from_path(
        str(pdf_path), first_page=page_num, last_page=page_num,
        poppler_path=poppler_bin, dpi=300,
    )
    if not images:
        return ""
    if tessdata_dir:

        os.environ["TESSDATA_PREFIX"] = str(tessdata_dir)
    propuesta = proponer_rotacion(images[0], page_num)
    texto, grados = elegir_orientacion(
        images[0], propuesta, lambda img: pytesseract.image_to_string(img, lang=lang),
        page_num)
    motor = "tesseract"
    reintento = "no_hacia_falta"
    if necesita_reintento(texto, reintento_min_chars):
        imagen = images[0] if not grados else images[0].rotate(-grados, expand=True)
        leer = _leer_neuronal_si_disponible(imagen, page_num)
        reintento = "sin_motor" if leer is None else "hecho"
        if leer is not None:
            antes = len(texto.strip())
            texto, motor = elegir_texto(texto, leer, reintento_min_chars)
            log.info("Pagina %d: Tesseract dejo %d caracteres; reintento neuronal -> %d,"
                     " se queda %s", page_num, antes, len(texto.strip()), motor)
    if detalles is not None:

        detalles["rotacion"] = grados
        detalles["motor"] = motor

        detalles["reintento"] = reintento
    return texto


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()
