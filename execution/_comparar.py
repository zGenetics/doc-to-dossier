import re

from _case import RESERVADAS
from _extract_common import normalize, sin_tildes


ESCALERA = ("exacto", "mayusculas_acentos", "numero", "documento",
            "orden_palabras", "contenido")
AUSENTE = "ausente"
SIN_VALOR = "sin_valor"
ESTADOS = (*ESCALERA, AUSENTE, SIN_VALOR)


MIN_DIGITOS_DOCUMENTO = 8


MIN_FRACCION_CONTENIDO = 0.6

RE_TOKEN = re.compile(r"[0-9A-Z]+")
RE_SOLO_NUMERO = re.compile(r"^[\d.,']+$")
RE_CIFRA = re.compile(r"\d[\d.,']*")
RE_MONEDA = re.compile(r"^(S/\.?|US\$|USD|\$|PEN)\s*", re.IGNORECASE)


def contiene(texto: str, aguja: str) -> bool:
    if not aguja:
        return False
    return re.search(rf"(?<![0-9A-Za-z]){re.escape(aguja)}(?![0-9A-Za-z])",
                     texto) is not None


def plano(text) -> str:
    return sin_tildes(normalize(str(text))).upper()


def tokens(text) -> list[str]:
    return RE_TOKEN.findall(plano(text))


def numero_de(text) -> str | None:
    t = RE_MONEDA.sub("", normalize(str(text))).strip().strip(".,'")
    if not t or not RE_SOLO_NUMERO.match(t):
        return None
    m = re.search(r"[.,](\d{2})$", t)
    decimales = m.group(1) if m else ""
    entero = re.sub(r"\D", "", t[:m.start()] if m else t)
    if not entero:
        return None

    return f"{entero}.{decimales}" if decimales and decimales != "00" else entero


def numeros_de(texto: str) -> set[str]:
    return {n for m in RE_CIFRA.finditer(texto) if (n := numero_de(m.group(0)))}


def indexar(nombre: str, texto: str) -> dict:
    p = plano(texto)
    toks = RE_TOKEN.findall(p)
    return {"nombre": nombre,
            "crudo": normalize(texto),
            "plano": p,
            "tokens": toks,

            "tokens_str": f" {' '.join(toks)} ",
            "digitos": re.sub(r"\D", "", p),
            "numeros": numeros_de(texto)}


def _permutacion_en(toks: list[str], doc_toks: list[str]) -> bool:
    n = len(toks)
    objetivo = sorted(toks)
    return any(sorted(doc_toks[i:i + n]) == objetivo
               for i in range(len(doc_toks) - n + 1))


def fraccion_contigua(toks: list[str], doc_tokens_str: str) -> float:
    n = len(toks)
    mejor = 0
    for ini in range(n):
        for fin in range(n, ini + mejor, -1):
            if f" {' '.join(toks[ini:fin])} " in doc_tokens_str:
                mejor = fin - ini
                break
    return mejor / n if n else 0.0


def clasificar(valor: str, doc: dict) -> tuple[str, dict] | None:
    v = normalize(valor)
    if not v:
        return None
    if contiene(doc["crudo"], v):
        return "exacto", {}

    toks = tokens(valor)

    if toks and f" {' '.join(toks)} " in doc["tokens_str"]:
        return "mayusculas_acentos", {}

    n = numero_de(valor)
    if n and n in doc["numeros"]:
        return "numero", {}

    digitos = re.sub(r"\D", "", v)
    if len(digitos) >= MIN_DIGITOS_DOCUMENTO and digitos in doc["digitos"]:
        return "documento", {}

    if toks and _permutacion_en(toks, doc["tokens"]):
        return "orden_palabras", {}

    frac = fraccion_contigua(toks, doc["tokens_str"])
    if frac >= MIN_FRACCION_CONTENIDO:
        return "contenido", {"fraccion": round(frac, 2)}
    return None


def comparar(valor: str, docs: list[dict]) -> dict:
    mejor = None
    for doc in docs:
        hallazgo = clasificar(valor, doc)
        if hallazgo is None:
            continue
        cat, extra = hallazgo
        idx = ESCALERA.index(cat)
        if mejor is None or idx < mejor[0]:
            mejor = (idx, cat, extra, doc["nombre"])
            if idx == 0:
                break
    if mejor is None:
        return {"estado": AUSENTE, "documento": None}
    return {"estado": mejor[1], "documento": mejor[3], **mejor[2]}


def hojas(nodo, prefijo: str = ""):
    if isinstance(nodo, dict):
        if "value" in nodo:
            yield prefijo, nodo["value"]
            return
        for clave, valor in sorted(nodo.items()):
            if clave.startswith("_") or clave in RESERVADAS:
                continue
            yield from hojas(valor, f"{prefijo}.{clave}" if prefijo else clave)
    elif isinstance(nodo, list):
        for i, fila in enumerate(nodo):
            yield from hojas(fila, f"{prefijo}[{i}]")


LIMITES = [
    "Una sola direccion: lo que el especialista escribio y nosotros no tenemos no se"
    " puede detectar sin alineacion de campos.",
    "Un acierto significa que el valor aparece en el documento, no que aparezca en el"
    " campo correcto. Es una cota inferior del error, no una prueba de correccion.",
    "La referencia se compara por su volcado: un `ausente` puede ser una pagina que no se"
    " leyo bien, no un fallo nuestro. Mira chars, pages_dispersas y rotaciones en el"
    " index.json de esa referencia antes de contarlo como error.",
    "Solo se comparan los campos que nosotros escribimos: si el especialista llena cinco"
    " filas y nosotros una, la cobertura no baja. Mide precision, no exhaustividad.",
]


def informe(approved: dict, docs: list[dict], con_valores: bool = False) -> dict:
    campos = []
    for ruta, valor in hojas(approved):
        v = normalize(valor if valor is not None else "")
        if not v or v.upper() == "[FALTA]":
            entrada = {"campo": ruta, "estado": SIN_VALOR, "documento": None}
        else:
            entrada = {"campo": ruta, **comparar(v, docs)}
        if con_valores:
            entrada["valor"] = valor
        campos.append(entrada)

    conteo = {estado: 0 for estado in ESTADOS}
    for campo in campos:
        conteo[campo["estado"]] += 1

    comparables = len(campos) - conteo[SIN_VALOR]
    aciertos = sum(conteo[e] for e in ESCALERA)
    return {"documentos_referencia": [d["nombre"] for d in docs],
            "campos_totales": len(campos),
            "campos_comparables": comparables,
            "coinciden": aciertos,
            "cobertura": round(aciertos / comparables, 3) if comparables else None,
            "conteo": conteo,
            "limites": LIMITES,
            "campos": campos}
