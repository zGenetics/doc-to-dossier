import logging
import re
import unicodedata
from pathlib import Path

from docx.oxml.ns import qn

from _docx_common import paragraph_text, raw_cells
from _fill_common import NO_APLICA, resolve_cadena

log = logging.getLogger(Path(__file__).stem)

MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
WPS = "{http://schemas.microsoft.com/office/word/2010/wordprocessingShape}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
V = "{urn:schemas-microsoft-com:vml}"

RE_CASILLA = re.compile(r"\{\{casilla:([\w.|]*)=([^}]*)\}\}")


MAX_CX = 450_000
MAX_CY = 220_000
NEGRO = "000000"


def marcador(campo: str, valor: str) -> str:
    return f"{{{{casilla:{campo}={valor}}}}}"


def normalizar(valor) -> str:
    texto = unicodedata.normalize("NFKD", str(valor or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r"\s+", "_", texto.strip().lower())


def casa(dato, valor_opcion: str) -> bool:
    nd, nv = normalizar(dato), normalizar(valor_opcion)
    if not nd or not nv:
        return False
    return nd == nv or nv in nd.split("_")


def formas_de(element) -> list:
    return [ac for ac in element.iter(MC + "AlternateContent")
            if ac.find(MC + "Choice") is not None
            and ac.find(MC + "Choice").find(".//" + WPS + "wsp") is not None]


def _offset_x(ac) -> int:
    pos = ac.find(MC + "Choice").find(".//" + WP + "positionH")
    off = None if pos is None else pos.find(WP + "posOffset")
    try:
        return int(off.text) if off is not None and off.text else 0
    except ValueError:
        return 0


def formas_de_celda(tc) -> list:
    return sorted(formas_de(tc), key=_offset_x)


def _wsp(ac):
    return ac.find(MC + "Choice").find(".//" + WPS + "wsp")


def _docpr(ac):
    return ac.find(MC + "Choice").find(".//" + WP + "docPr")


def _vrect(ac):
    fb = ac.find(MC + "Fallback")
    return None if fb is None else fb.find(".//" + V + "rect")


def validar_forma(ac) -> None:
    wsp = _wsp(ac)
    geom = wsp.find(".//" + A + "prstGeom")
    if geom is None or geom.get("prst") != "rect":
        raise ValueError("la forma no es un rectangulo (prstGeom=%s)"
                         % (None if geom is None else geom.get("prst")))
    if wsp.find(".//" + qn("w:txbxContent")) is not None:
        raise ValueError("la forma es un cuadro de texto, no una casilla")
    ext = ac.find(MC + "Choice").find(".//" + WP + "extent")
    if ext is None:
        raise ValueError("la forma no declara tamano (wp:extent)")
    cx, cy = int(ext.get("cx")), int(ext.get("cy"))
    if cx > MAX_CX or cy > MAX_CY:
        raise ValueError(f"la forma mide {cx}x{cy} EMU: demasiado grande para una casilla"
                         f" (tope {MAX_CX}x{MAX_CY})")
    if _docpr(ac) is None:
        raise ValueError("la forma no tiene wp:docPr donde dejar la marca")


def marcar(ac, campo: str, valor: str) -> None:
    validar_forma(ac)
    m = marcador(campo, valor)
    _docpr(ac).set("descr", m)
    rect = _vrect(ac)
    if rect is not None:
        rect.set("alt", m)


def leer_marca(ac) -> tuple[str, str] | None:
    docpr = _docpr(ac)
    if docpr is None:
        return None
    m = RE_CASILLA.search(docpr.get("descr") or "")
    return (m.group(1), m.group(2)) if m else None


def _quitar_marca(ac) -> None:
    docpr = _docpr(ac)
    if docpr is not None and docpr.get("descr") is not None:
        limpio = RE_CASILLA.sub("", docpr.get("descr"))
        if limpio:
            docpr.set("descr", limpio)
        else:
            del docpr.attrib["descr"]
    rect = _vrect(ac)
    if rect is not None and rect.get("alt") is not None:
        limpio = RE_CASILLA.sub("", rect.get("alt"))
        if limpio:
            rect.set("alt", limpio)
        else:
            del rect.attrib["alt"]


def pintada(ac) -> bool:
    sppr = _wsp(ac).find(WPS + "spPr")
    fill = None if sppr is None else sppr.find(A + "solidFill")
    if fill is None:
        return False
    clr = fill.find(A + "srgbClr")
    return clr is not None and clr.get("val") == NEGRO


def pintar(ac) -> None:
    sppr = _wsp(ac).find(WPS + "spPr")
    if sppr is None:
        raise ValueError("la forma no tiene wps:spPr")
    for viejo in sppr.findall(A + "solidFill") + sppr.findall(A + "noFill"):
        sppr.remove(viejo)
    fill = sppr.makeelement(A + "solidFill", {})
    clr = fill.makeelement(A + "srgbClr", {"val": NEGRO})
    fill.append(clr)
    geom = sppr.find(A + "prstGeom")
    if geom is None:
        geom = sppr.find(A + "custGeom")
    if geom is not None:
        geom.addnext(fill)
    else:
        sppr.append(fill)
    rect = _vrect(ac)
    if rect is not None:
        rect.set("fillcolor", "black")
        rect.set("filled", "t")


def localizar(doc, opcion: dict):
    tabla = doc.tables[opcion["tabla"]]
    celdas = raw_cells(tabla, opcion["fila"])
    tc = celdas[opcion["col"]]
    formas = formas_de_celda(tc)
    idx = opcion.get("forma", 0)
    if idx >= len(formas):
        raise ValueError(f"la celda t{opcion['tabla']}/f{opcion['fila']}/c{opcion['col']}"
                         f" tiene {len(formas)} forma(s) y la receta pide la #{idx}")
    ac = formas[idx]
    validar_forma(ac)
    ancla = opcion.get("fila_contiene")
    if ancla:
        texto_fila = " ".join(paragraph_text(p) for c in celdas for p in c.findall(qn("w:p")))
        if normalizar(ancla) not in normalizar(texto_fila):
            raise ValueError(f"la fila f{opcion['fila']} no contiene {ancla!r}:"
                             f" dice {texto_fila.strip()[:60]!r}")
    return ac


def llenar_casillas(element, data: dict, stats: dict) -> list[dict]:
    grupos: dict[str, list[tuple[str, object]]] = {}
    for ac in formas_de(element):
        marca = leer_marca(ac)
        if marca is None:
            continue
        campo, valor = marca
        grupos.setdefault(campo, []).append((valor, ac))
        _quitar_marca(ac)

    resumen = []
    for campo, opciones in grupos.items():
        if not campo:
            for _, ac in opciones:
                pintar(ac)
            resumen.append({"campo": "", "valor": "", "opciones": [""],
                            "marcada": "", "estatica": True})
            continue
        dato = resolve_cadena(campo, data)
        nombres = [v for v, _ in opciones]
        elegida = None
        if dato is NO_APLICA:
            stats["filled"] = stats.get("filled", 0) + 1
            dato = ""
        elif not dato:
            stats["missing"] = stats.get("missing", 0) + 1
            log.warning("Casilla '%s' sin dato en el JSON: ninguna opcion marcada", campo)
        else:
            casan = [(v, ac) for v, ac in opciones if casa(dato, v)]
            if not casan:
                stats["missing"] = stats.get("missing", 0) + 1
                log.warning("Casilla '%s': el valor %r no es ninguna de sus opciones (%s)",
                            campo, dato, "|".join(nombres))
            else:
                stats["filled"] = stats.get("filled", 0) + 1
                for v, ac in casan:
                    pintar(ac)
                elegida = casan[0][0]
        resumen.append({"campo": campo, "valor": "" if dato is None else str(dato),
                        "opciones": nombres, "marcada": elegida})
    return resumen
