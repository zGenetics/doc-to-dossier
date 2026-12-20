"""Prepara una imagen de firma suministrada por su titular."""
import argparse
import hashlib
import json
import logging
import os
import sys
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from _firmas import normalizar_documento

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

FORMATOS = {"PNG", "JPEG", "BMP"}


CLARO, OSCURO = 225, 160

TRAZO_ALFA = 60


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--entrada", required=True, help="Imagen de la firma (PNG, JPG o BMP)")
    p.add_argument("--documento", required=True,
                   help="DNI, CE o pasaporte del firmante: da el nombre del archivo")
    p.add_argument("--out-dir", required=True, help="Carpeta de firmas del expediente")
    p.add_argument("--max-px", type=int, default=1200,
                   help="Lado mayor de la imagen guardada (default 1200)")
    return p.parse_args()


def _alfa(nivel: int) -> int:
    if nivel >= CLARO:
        return 0
    if nivel <= OSCURO:
        return 255
    return round(255 * (CLARO - nivel) / (CLARO - OSCURO))


def preparar(imagen: Image.Image, max_px: int) -> Image.Image:
    imagen = ImageOps.exif_transpose(imagen)
    rgba = imagen.convert("RGBA")
    alfa = rgba.convert("L").point(_alfa)

    alfa = Image.composite(alfa, rgba.getchannel("A"),
                           rgba.getchannel("A").point(lambda a: 255 if a == 255 else 0))
    rgba.putalpha(alfa)
    caja = alfa.point(lambda a: 255 if a >= TRAZO_ALFA else 0).getbbox()
    if caja is None:
        raise ValueError("La imagen no tiene trazo: es toda fondo claro o transparente")
    margen = max(2, round(0.02 * max(caja[2] - caja[0], caja[3] - caja[1])))
    caja = (max(0, caja[0] - margen), max(0, caja[1] - margen),
            min(rgba.width, caja[2] + margen), min(rgba.height, caja[3] + margen))
    rgba = rgba.crop(caja)
    if max(rgba.size) > max_px:
        rgba.thumbnail((max_px, max_px), Image.LANCZOS)
    return rgba


def run(args: argparse.Namespace) -> dict:
    entrada = Path(args.entrada)
    if not entrada.is_file():
        raise FileNotFoundError(f"No existe la imagen: {entrada}")
    documento = normalizar_documento(args.documento)
    if not documento:
        raise ValueError(f"Documento no valido: {args.documento!r}")
    if args.max_px < 100:
        raise ValueError(f"--max-px {args.max_px} es demasiado chico (minimo 100)")
    try:
        with Image.open(entrada) as imagen:
            if imagen.format not in FORMATOS:
                raise ValueError(f"Formato {imagen.format} no admitido; se acepta PNG, JPG o BMP")
            imagen.load()
            original = imagen.size
            firma = preparar(imagen, args.max_px)
    except UnidentifiedImageError as exc:
        raise ValueError(f"No se reconoce como imagen: {entrada.name}") from exc

    datos = BytesIO()

    firma.save(datos, "PNG", optimize=True)
    out = Path(args.out_dir) / f"{documento}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".parcial")
    tmp.write_bytes(datos.getvalue())
    tmp.replace(out)
    log.info("Firma de %s: %dx%d -> %dx%d en %s", documento, *original, *firma.size, out)
    return {"ok": True, "out": str(out), "documento": documento,
            "original_px": list(original), "ancho_px": firma.width, "alto_px": firma.height,
            "sha256": hashlib.sha256(datos.getvalue()).hexdigest()}


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception as exc:

        log.exception("Traza del fallo")
        log.error("%s", exc)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
