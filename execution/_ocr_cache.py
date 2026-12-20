import hashlib
import json
import logging
from pathlib import Path
from typing import Callable

from _archivos import escribir_json, leer_json_o_nada

log = logging.getLogger(Path(__file__).stem)

AQUI = Path(__file__).resolve().parent

CODIGO_DEL_OCR = ("_pdf_text.py", "_ocr_ppocr.py", "_document_text.py")
DETALLES = ("rotacion", "motor")


def _sha256(ruta: Path) -> str:
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


class CacheOcr:
    def __init__(self, carpeta, *, lang: str, tessdata_dir, reintento_min_chars: int,
                 tesseract_cmd, poppler_bin):
        self.carpeta = Path(carpeta) if carpeta else None
        codigo = hashlib.sha1(b"".join((AQUI / f).read_bytes() for f in CODIGO_DEL_OCR)).hexdigest()
        config = {"lang": lang, "tessdata_dir": str(tessdata_dir), "reintento": reintento_min_chars,
                  "tesseract": str(tesseract_cmd), "poppler": str(poppler_bin), "codigo": codigo}
        self.firma = hashlib.sha1(json.dumps(config, sort_keys=True).encode("utf-8")).hexdigest()
        self.aciertos = 0
        self._documentos: dict[Path, tuple[Path, dict]] = {}

    @classmethod
    def desde_args(cls, args, tesseract_cmd) -> "CacheOcr":
        return cls(args.ocr_cache, lang=args.ocr_lang, tessdata_dir=args.tessdata_dir,
                   reintento_min_chars=args.ocr_reintento_min_chars,
                   tesseract_cmd=tesseract_cmd, poppler_bin=args.poppler_bin)

    def _cargar(self, documento: Path) -> tuple[Path, dict]:
        documento = Path(documento)
        if documento not in self._documentos:
            ruta = self.carpeta / f"{_sha256(documento)}.json"
            datos = leer_json_o_nada(ruta, log)
            if not isinstance(datos, dict) or datos.get("firma") != self.firma:
                datos = {"firma": self.firma, "unidades": {}}
            self._documentos[documento] = (ruta, datos)
        return self._documentos[documento]

    def leer(self, documento: Path, unidad: int, detalles: dict,
             ocr: Callable[[dict], str]) -> str:

        if self.carpeta is None:
            return ocr(detalles)
        ruta, datos = self._cargar(documento)
        guardado = datos["unidades"].get(str(unidad))
        if guardado is not None:
            detalles.update({k: guardado[k] for k in DETALLES if k in guardado})
            self.aciertos += 1
            log.info("  Pagina %d: texto de la cache de OCR", unidad)
            return guardado["texto"]
        texto = ocr(detalles)
        if detalles.get("reintento") != "sin_motor":
            datos["unidades"][str(unidad)] = {"texto": texto,
                                              **{k: detalles[k] for k in DETALLES if k in detalles}}
            self.carpeta.mkdir(parents=True, exist_ok=True)
            escribir_json(ruta, datos)
        return texto

    def guardado(self, documento: Path, unidad: int) -> str | None:
        if self.carpeta is None:
            return None
        _, datos = self._cargar(documento)
        guardado = datos["unidades"].get(str(unidad))
        return guardado["texto"] if guardado is not None else None

    def guardadas(self, documento: Path, unidades) -> int:
        if self.carpeta is None:
            return 0
        _, datos = self._cargar(documento)
        return sum(str(u) in datos["unidades"] for u in unidades)
