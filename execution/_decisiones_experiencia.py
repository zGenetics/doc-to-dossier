import json
import hashlib
import os
import tempfile
from pathlib import Path

VERSION = 1


def huella_seleccion(filas: list[dict]) -> str:
    from _listas import id_fila, _valor
    from _sustento import normalizar
    identidades = sorted((id_fila(f), normalizar(_valor(f, "entidad")),
                           normalizar(_valor(f, "numero_contrato"))) for f in filas)
    return hashlib.sha256(json.dumps(identidades, ensure_ascii=False).encode("utf-8")).hexdigest()


def seleccion_para(datos: dict | None, ruta: str, filas: list[dict]) -> list[str] | None:
    manual = (datos or {}).get("seleccion_manual") or {}
    if not manual.get("activada") or not isinstance(ruta, str) or not ruta.endswith("experiencia_ejecutadas"):
        return None
    seleccion = (manual.get("listas") or {}).get(ruta)
    if not filas and seleccion is None:
        return []
    if not seleccion or seleccion.get("huella") != huella_seleccion(filas):
        raise ValueError(f"La selección manual de {ruta} ya no corresponde a las obras actuales; revísala y guárdala otra vez")
    ids = seleccion.get("ids")
    if not isinstance(ids, list) or any(not isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
        raise ValueError(f"Selección manual inválida en {ruta}")
    from _listas import id_fila
    if set(ids) - {id_fila(f) for f in filas}:
        raise ValueError(f"La selección manual contiene obras ausentes en {ruta}")
    return ids


def clave(lista: str, fila_id: str) -> str:
    return f"{lista}#{fila_id}"


def cargar(path: str | Path | None) -> dict:
    if not path or not Path(path).is_file():
        return {"version": VERSION, "filas": {}}
    datos = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(datos, dict) or not isinstance(datos.get("filas"), dict):
        raise ValueError(f"{path}: no es un archivo de decisiones de experiencia (falta `filas`)")
    return datos


def por_lista(datos: dict) -> dict[str, dict[str, dict]]:
    salida: dict[str, dict[str, dict]] = {}
    for entrada in datos.get("filas", {}).values():
        salida.setdefault(entrada["lista"], {})[entrada["id"]] = entrada
    return salida


def guardar(path: str | Path, datos: dict) -> None:
    destino = Path(path)
    destino.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=destino.parent, prefix=destino.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(tmp, destino)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
