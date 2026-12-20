import json
import logging
import os
from pathlib import Path


def escribir_json(ruta: Path, datos, **opciones) -> None:
    ruta = Path(ruta)
    tmp = ruta.with_name(ruta.name + ".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, **opciones), encoding="utf-8")
    os.replace(tmp, ruta)


def leer_json_o_nada(ruta: Path, log: logging.Logger):
    ruta = Path(ruta)
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        log.warning("%s está dañado (%s): se descarta y se empieza de cero", ruta.name, exc)
        return None


def progreso(log: logging.Logger, etapa: str, i: int, n: int) -> None:
    log.info("Progreso %s: %d/%d", etapa, i, n)
