import importlib
import logging
import statistics
from pathlib import Path

from _pdf_text import VENDOR

log = logging.getLogger(Path(__file__).stem)

ETIQUETA = "ppocrv6"
MODELOS_DIR = VENDOR / "ppocr"


MODELOS = ("PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx",
           "ch_ppocr_mobile_v2.0_cls_mobile.onnx")

_motor = None


def disponible() -> tuple[bool, str]:
    try:
        importlib.import_module("rapidocr")
    except ImportError as exc:
        return False, f"falta el paquete rapidocr ({exc}); instala las dependencias opcionales del README"
    faltan = [m for m in MODELOS if not (MODELOS_DIR / m).is_file()]
    if faltan:
        return False, (f"faltan modelos en {MODELOS_DIR}: {', '.join(faltan)}"
                       " (README.md, OCR opcional)")
    return True, ""


def motor():
    global _motor
    if _motor is None:
        from rapidocr import ModelType, OCRVersion, RapidOCR

        _motor = RapidOCR(params={
            "Global.model_root_dir": str(MODELOS_DIR),
            "Global.log_level": "warning",
            "Det.ocr_version": OCRVersion.PPOCRV6, "Det.model_type": ModelType.SMALL,

            "Det.lang_type": "es",
            "Rec.ocr_version": OCRVersion.PPOCRV6, "Rec.model_type": ModelType.SMALL,
            "Rec.lang_type": "es",
        })
    return _motor


def ordenar_cajas(cajas: list[tuple[list, str]]) -> list[str]:
    if not cajas:
        return []
    filas, altos = [], []
    for poligono, texto in cajas:
        ys = [p[1] for p in poligono]
        xs = [p[0] for p in poligono]
        filas.append((sum(ys) / len(ys), min(xs), texto))
        altos.append(max(ys) - min(ys))
    tolerancia = max(6.0, 0.6 * statistics.median(altos))
    filas.sort()
    lineas, actual, y_ref = [], [], None
    for y, x, texto in filas:
        if y_ref is None or abs(y - y_ref) < tolerancia:
            actual.append((x, texto))
            y_ref = y if y_ref is None else (y_ref + y) / 2
        else:
            lineas.append(actual)
            actual, y_ref = [(x, texto)], y
    if actual:
        lineas.append(actual)
    return [" ".join(t for _, t in sorted(ln)) for ln in lineas]


def reconocer(imagen) -> str:
    import numpy as np

    bgr = np.asarray(imagen.convert("RGB"))[:, :, ::-1]
    salida = motor()(bgr)
    if not salida.txts:
        return ""
    cajas = [(caja.tolist() if hasattr(caja, "tolist") else caja, texto)
             for caja, texto in zip(salida.boxes, salida.txts)]
    return "\n".join(ordenar_cajas(cajas))
