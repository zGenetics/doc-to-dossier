import re
import unicodedata
from pathlib import Path

import _scopes

RAIZ = "entregas"
SUFIJO_BORRADOR = "BORRADOR"


RE_PROHIBIDOS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def identidad_visible(texto: str) -> str:
    limpio = re.sub(r"\s+", " ", re.sub(r"[_\-]+", " ", RE_PROHIBIDOS.sub(" ", texto))).strip(" .")
    if not limpio:
        raise ValueError(f"La identidad no deja ningun nombre de archivo usable: {texto!r}")
    return limpio.upper()


RE_FORMA_SOCIETARIA = re.compile(
    r"(?:[\s,.-]+|^)(?:"
    r"SOCIEDAD\s+AN[OÓ]NIMA(?:\s+(?:CERRADA|ABIERTA))?"
    r"|(?:SOCIEDAD\s+(?:COMERCIAL\s+)?|EMPRESA\s+INDIVIDUAL\s+)DE\s+RESPONSABILIDAD\s+LIMITADA"
    r"|S\.?\s*A\.?\s*C|S\.?\s*R\.?\s*L|E\.?\s*I\.?\s*R\.?\s*L|S\.?\s*A\.?\s*A|S\.?\s*A"
    r")\.?\s*$",
    re.IGNORECASE)
LARGO_IDENTIDAD = 40


def _sin_sigla(texto: str) -> str:
    partes = re.split(r"\s+-\s+", texto.strip(), maxsplit=1)
    if len(partes) == 2:
        izq, der = partes[0].split(), partes[1].split()
        if izq and der and izq[0].upper() == der[0].upper():
            return partes[0]
    return texto


def nombre_corto(texto: str) -> str:
    visible = identidad_visible(_sin_sigla(texto))
    sin_forma = RE_FORMA_SOCIETARIA.sub("", visible).strip(" .,-") or visible
    if len(sin_forma) > LARGO_IDENTIDAD:
        corte = sin_forma[:LARGO_IDENTIDAD].rsplit(" ", 1)[0]
        sin_forma = corte if len(corte) >= LARGO_IDENTIDAD // 2 else sin_forma[:LARGO_IDENTIDAD]
    return sin_forma.strip()


def _sin_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto)
                   if not unicodedata.combining(c))


def token(texto: str) -> str:
    limpio = re.sub(r"[^A-Z0-9]+", "-", _sin_acentos(texto).upper())
    return limpio.strip("-")


def carpeta(nombre: str) -> str:
    limpio = RE_PROHIBIDOS.sub("-", nombre).strip(" .")
    if not limpio:
        raise ValueError(
            f"El identificador no deja ningun nombre de carpeta usable: {nombre!r}")
    return limpio


def cliente_token(cliente_dir: str | Path) -> str:
    nombre = Path(cliente_dir).name

    return token(nombre)


def sufijo_de_ambito(scope: str) -> str:
    p = _scopes.partes(scope)
    if p["persona"]:
        return token(p["persona"])
    if p["participante"]:
        return token(p["participante"])
    return ""


def subcarpetas(scope: str, nombres: dict | None = None) -> tuple[str, ...]:
    def sub(id_):
        return carpeta(nombre_corto(nombres[id_])) if (nombres or {}).get(id_) else carpeta(id_)
    p = _scopes.partes(scope)
    if p["persona"] and p["participante"] == _scopes.TOMADOR:

        return (sub(p["persona"]),)
    if p["persona"]:
        return (sub(p["participante"]), sub(p["persona"]))
    if p["participante"]:
        return (sub(p["participante"]),)
    return ()


def nombre_de_entrega(cliente: str, aseguradora: str, plantilla: str, scope: str,
                      fecha: str, extension: str) -> str:

    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha):
        raise ValueError(f"La fecha del entregable va en AAAA-MM-DD: {fecha!r}")

    corto = plantilla if re.fullmatch(r"[A-Za-z0-9]+", plantilla) else token(plantilla)
    sufijo = sufijo_de_ambito(scope)
    campo = f"{corto}-{sufijo}" if sufijo else corto
    ext = extension if extension.startswith(".") else f".{extension}"
    return "__".join([token(cliente), token(aseguradora), campo, fecha,
                      SUFIJO_BORRADOR]) + ext


def ruta_de_entrega(assignment: dict, extension: str, fecha: str, cliente: str,
                    raiz: str | Path = RAIZ,
                    cliente_dir: str | Path | None = None) -> Path:

    plantilla = assignment.get("nombre_corto") or assignment["template"]
    carpeta_cliente = carpeta(Path(cliente_dir).name if cliente_dir else cliente)
    destino = Path(raiz).joinpath(carpeta_cliente, carpeta(assignment["insurer"]),
                                  *subcarpetas(assignment["scope"]))
    return destino / nombre_de_entrega(cliente, assignment["insurer"], plantilla,
                                       assignment["scope"], fecha, extension)
