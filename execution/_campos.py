import json
import re
from functools import lru_cache
from pathlib import Path

import _scopes

RUTA_DEFAULT = Path(__file__).resolve().parent / "schemas" / "campos.json"
TIPOS_VALOR = ("monto", "fecha", "dias")


@lru_cache(maxsize=None)
def cargar(path: str | Path | None = None) -> dict:
    p = Path(path) if path else RUTA_DEFAULT
    if not p.is_file():
        raise FileNotFoundError(f"No existe el catalogo de campos: {p}")
    doc = json.loads(p.read_text(encoding="utf-8"))
    namespaces = doc.get("namespaces")
    if not isinstance(namespaces, dict) or not namespaces:
        raise ValueError(f"El catalogo {p} no declara `namespaces`")
    for ns, spec in namespaces.items():
        if spec.get("tipo") not in ("registro", "lista", "calculado"):
            raise ValueError(f"{p}: namespace {ns!r} con tipo desconocido {spec.get('tipo')!r}")
        if not isinstance(spec.get("campos"), list) or not spec["campos"]:
            raise ValueError(f"{p}: namespace {ns!r} sin `campos`")
        tipos = spec.get("tipos", {})
        if not isinstance(tipos, dict):
            raise ValueError(f"{p}: namespace {ns!r} con `tipos` que no es objeto")
        desconocidos = set(tipos) - set(spec["campos"])
        if desconocidos:
            raise ValueError(f"{p}: namespace {ns!r} tipa campos no declarados:"
                             f" {', '.join(sorted(desconocidos))}")
        calculados = spec.get("calculados", [])
        if not isinstance(calculados, list) or set(calculados) - set(spec["campos"]):
            raise ValueError(f"{p}: namespace {ns!r} con `calculados` que no son campos suyos")
        opcionales = spec.get("opcionales", [])
        if not isinstance(opcionales, list) or set(opcionales) - set(spec["campos"])                 or set(opcionales) & set(calculados) or (opcionales and spec["tipo"] != "lista"):
            raise ValueError(f"{p}: namespace {ns!r} con `opcionales` que no son columnas propias"
                             " de una lista (ni calculados)")
        solo_decision = spec.get("solo_decision", [])
        if not isinstance(solo_decision, list) or set(solo_decision) - set(spec["campos"]):
            raise ValueError(f"{p}: namespace {ns!r} con `solo_decision` que no son campos suyos")
        invalidos = {campo: tipo for campo, tipo in tipos.items()
                     if tipo not in TIPOS_VALOR}
        if invalidos:
            raise ValueError(f"{p}: namespace {ns!r} con tipos desconocidos: {invalidos}")

        origen = spec.get("origen", {})
        if not isinstance(origen, dict) or set(origen) - set(calculados) \
                or set(origen.values()) - set(spec["campos"]):
            raise ValueError(f"{p}: namespace {ns!r} con `origen` que no lleva de un calculado"
                             " a un campo suyo")
    for ns, spec in namespaces.items():
        if "calculada_de" in spec and (spec["tipo"] != "lista" or not isinstance(spec["calculada_de"], str)):
            raise ValueError(f"{p}: namespace {ns!r} con `calculada_de` que no es de una lista")
        fuente = spec.get("deriva_de")
        if fuente is not None and (spec["tipo"] != "lista" or fuente == ns
                                   or namespaces.get(fuente, {}).get("tipo") != "lista"):
            raise ValueError(f"{p}: namespace {ns!r} con `deriva_de` que no es otra lista")
    return namespaces


def namespaces(catalogo: dict | None = None) -> tuple[str, ...]:
    return tuple((catalogo or cargar()).keys())


def listas(catalogo: dict | None = None) -> tuple[str, ...]:
    return tuple(ns for ns, spec in (catalogo or cargar()).items() if spec["tipo"] == "lista")


def es_lista(ns: str, catalogo: dict | None = None) -> bool:
    spec = (catalogo or cargar()).get(ns)
    return bool(spec) and spec["tipo"] == "lista"


def campos_de(ns: str, catalogo: dict | None = None) -> list[str]:
    spec = (catalogo or cargar()).get(ns)
    return list(spec["campos"]) if spec else []


def opcionales_de(ns: str, catalogo: dict | None = None) -> list[str]:
    return list((catalogo or cargar()).get(ns, {}).get("opcionales", []))


def tipo_de(ruta: str, catalogo: dict | None = None) -> str | None:
    cat = catalogo or cargar()
    ns, campo = partir(ruta)
    if campo is None or ns not in cat:
        return None
    return cat[ns].get("tipos", {}).get(campo)


def partir(ruta: str) -> tuple[str, str | None]:
    canonica = _scopes.ruta_canonica(ruta.strip())
    ns, _, campo = canonica.partition(".")

    ns = re.sub(r"\[\d*\]$", "", ns)
    return ns, (campo or None)


def conocida(ruta: str, catalogo: dict | None = None) -> bool:
    cat = catalogo or cargar()
    ns, campo = partir(ruta)
    if ns not in cat:
        return False
    if campo is None:
        return True
    return "." not in campo and campo in cat[ns]["campos"]


def solo_decision(ruta: str, catalogo: dict | None = None) -> bool:
    cat = catalogo or cargar()
    ns, campo = partir(ruta)
    return ns in cat and campo in cat[ns].get("solo_decision", [])


def explicar(ruta: str, catalogo: dict | None = None) -> str:
    cat = catalogo or cargar()
    ns, campo = partir(ruta)
    if ns not in cat:
        return (f"el namespace {ns!r} no esta en el catalogo."
                f" Namespaces: {', '.join(cat)}")
    return (f"{campo!r} no es un campo de {ns}."
            f" Campos de {ns}.: {', '.join(cat[ns]['campos'])}")
