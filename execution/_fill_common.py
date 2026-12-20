import re
import unicodedata

from _derivados import formato_salida


MISSING_MARKER = "[FALTA]"


MODOS_FALTANTE = {"marca": MISSING_MARKER, "blanco": ""}
_modo_faltante = "marca"


def fijar_faltantes(modo: str) -> None:
    global _modo_faltante
    if modo not in MODOS_FALTANTE:
        raise ValueError(f"Modo de faltantes desconocido: {modo!r}."
                         f" Conocidos: {', '.join(MODOS_FALTANTE)}")
    _modo_faltante = modo


def marca_faltante() -> str:
    return MODOS_FALTANTE[_modo_faltante]


def celdas_existentes(ws) -> list:
    return [celda for _, celda in sorted(ws._cells.items())]


def es_opcional(lista: str, campo: str) -> bool:
    import _campos
    return campo in _campos.opcionales_de(lista)


NO_APLICA = object()


_RUTA = r"(?:pn:)?\w+(?:\[[1-9]\d*\])?(?:\.\w+)*"
MARKER_RE = re.compile(rf"\{{\{{({_RUTA}(?:\|{_RUTA})*)\}}\}}")
_FILA_RE = re.compile(r"^(\w+)\[([1-9]\d*)\]$")


CASILLA_RE = re.compile(r"□?\{\{x:([\w.|\[\]]+)=([^}]+)\}\}")


LIST_MARKER_RE = re.compile(r"\{\{(\w+)\[\]\.([\w.]+)(?::(\w+))?\}\}")


def get_dotted(data: dict, dotted_path: str):
    node = data
    ruta_tipo = dotted_path
    for part in dotted_path.split("."):
        fila = _FILA_RE.match(part)
        if fila:
            lista, n = fila.group(1), int(fila.group(2))
            presente = isinstance(node, dict) and isinstance(node.get(lista), list)
            filas = node[lista] if presente else []
            if n > len(filas):

                return None if (n == 1 and not presente) else NO_APLICA
            node = filas[n - 1]

            ruta_tipo = dotted_path.replace(part, f"{lista}[]", 1)
            continue
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    if isinstance(node, dict) and "value" in node:
        if node.get("no_aplica"):
            return NO_APLICA
        return formato_salida(ruta_tipo, node)
    return None


def _tomador_es_empresa(data: dict) -> bool:
    if get_dotted(data, "tomador.nombre_natural") is NO_APLICA:
        return True
    ruc = (data.get("tomador") or {}).get("ruc") if isinstance(data.get("tomador"), dict) else None
    ruc = str(ruc.get("value") if isinstance(ruc, dict) else ruc or "").strip()
    return ruc.startswith("20")


def resolve_cadena(cadena: str, data: dict):
    no_aplica = False
    paths = cadena.split("|")
    if paths[0].startswith("representante.") and _tomador_es_empresa(data):

        paths = [p for p in paths if not p.startswith("tomador.")]
    for path in paths:
        if path.startswith("pn:"):
            if _tomador_es_empresa(data):
                no_aplica = True
                continue
            path = path[3:]
        value = get_dotted(data, path)
        if value is NO_APLICA:
            no_aplica = True
        elif value not in (None, ""):
            return value
    return NO_APLICA if no_aplica else None


def _plano(texto: str) -> str:
    return unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode().upper()


def resolve_casillas(text: str, data: dict, vistas: set | None = None
                     ) -> tuple[str, int, list[str]]:

    missing: list[str] = []
    filled = 0

    def repl(m: re.Match) -> str:
        nonlocal filled
        marcada, vacia = ("☒", "□") if m[0].startswith("□") else ("X", "")
        ruta, opciones = m.group(1), [_plano(o.strip()) for o in m.group(2).split(",") if o.strip()]
        value = resolve_cadena(ruta, data)
        if value is NO_APLICA:
            filled += 1
            return vacia
        if value in (None, ""):
            if vistas is None or ruta not in vistas:
                missing.append(ruta)
            if vistas is not None:
                vistas.add(ruta)
            return vacia
        filled += 1
        literal = _plano(value).strip()
        coincide = literal in opciones if set(opciones) <= {"SI", "NO"} else any(
            literal.startswith(o) for o in opciones)
        return marcada if coincide else vacia

    return CASILLA_RE.sub(repl, text), filled, missing


def resolve_markers(text: str, data: dict, vistas: set | None = None
                    ) -> tuple[str, int, list[str]]:

    text, filled_casillas, missing = resolve_casillas(text, data, vistas)

    def repl(m: re.Match) -> str:
        cadena = m.group(1)
        value = resolve_cadena(cadena, data)
        if value is NO_APLICA:
            return _HUECO_NO_APLICA
        if value not in (None, ""):
            return str(value)

        missing.append(cadena)

        return marca_faltante() or _HUECO_NO_APLICA

    antes = len(missing)
    new_text = quitar_huecos_no_aplica(MARKER_RE.sub(repl, text))
    filled = len(MARKER_RE.findall(text)) - (len(missing) - antes) + filled_casillas
    return new_text, filled, missing


_HUECO_NO_APLICA = "\x00"
_SEPARADOR = r"\s*[-–/,]\s*"


def quitar_huecos_no_aplica(texto: str) -> str:
    texto = re.sub(_HUECO_NO_APLICA + _SEPARADOR, "", texto)
    texto = re.sub(_SEPARADOR + _HUECO_NO_APLICA, "", texto)
    return texto.replace(_HUECO_NO_APLICA, "")
