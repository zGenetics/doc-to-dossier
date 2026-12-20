import copy
import re
import unicodedata

from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

MC_ALTERNATE = "{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent"
MC_CHOICE = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Choice"
MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"


def text_boxes(element) -> list[tuple[int, object, object | None]]:
    out = []
    for i, alt in enumerate(element.iter(MC_ALTERNATE)):
        choice = alt.find(MC_CHOICE)
        fallback = alt.find(MC_FALLBACK)
        tc = list(choice.iter(qn("w:txbxContent"))) if choice is not None else []
        if not tc:
            continue
        tf = list(fallback.iter(qn("w:txbxContent"))) if fallback is not None else []
        out.append((i, tc[0], tf[0] if tf else None))
    return out


def text_box_text(txbx) -> str:
    return "\n".join(paragraph_text(p) for p in txbx.findall(qn("w:p")))


def raw_cells(table, row_idx: int) -> list:
    celdas = []
    for hijo in table._tbl.findall(qn("w:tr"))[row_idx]:
        if hijo.tag == qn("w:tc"):
            celdas.append(hijo)
        elif hijo.tag == qn("w:sdt"):
            contenido = hijo.find(qn("w:sdtContent"))
            if contenido is not None:
                celdas.extend(contenido.findall(qn("w:tc")))
    return celdas


def cell_paragraphs(tc) -> list:
    return tc.findall(qn("w:p"))


def paragraph_text(p) -> str:
    return "".join(t.text or "" for t in p.iter(qn("w:t")))


def paragraph_font_pt(p) -> float | None:
    for run in p.findall(qn("w:r")):
        rpr = run.find(qn("w:rPr"))
        if rpr is not None:
            sz = rpr.find(qn("w:sz"))
            if sz is not None:
                return int(sz.get(qn("w:val"))) / 2
    return None


def set_paragraph_text(p, text: str, font_pt: float | None = None) -> None:
    runs = p.findall(qn("w:r"))
    if runs:
        texts = runs[0].findall(qn("w:t"))
        if texts:
            texts[0].text = text
            for extra in texts[1:]:
                extra.getparent().remove(extra)
        else:
            node = OxmlElement("w:t")
            node.text = text
            runs[0].append(node)
        for extra in runs[1:]:
            extra.getparent().remove(extra)
    else:
        run = OxmlElement("w:r")
        node = OxmlElement("w:t")
        node.text = text
        run.append(node)
        p.append(run)
    target = p.findall(qn("w:r"))[0]
    for node in target.iter(qn("w:t")):
        node.set(qn("xml:space"), "preserve")
    if font_pt is None:
        return
    rpr = target.find(qn("w:rPr"))
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        target.insert(0, rpr)
    for tag in ("w:sz", "w:szCs"):
        el = rpr.find(qn(tag))
        if el is None:
            el = OxmlElement(tag)
            rpr.append(el)
        el.set(qn("w:val"), str(int(font_pt * 2)))


RE_HUECO = r"(?:_{3,}|[.…]{3,})"


def _fijar_tamano(run, font_pt: float | None) -> None:
    if font_pt is None:
        return
    rpr = run.find(qn("w:rPr"))
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        run.insert(0, rpr)
    for tag in ("w:sz", "w:szCs"):
        el = rpr.find(qn(tag))
        if el is None:
            el = OxmlElement(tag)
            rpr.append(el)
        el.set(qn("w:val"), str(int(font_pt * 2)))


def paragraph_text_runs(p) -> list:
    salida = []
    for t in p.iter(qn("w:t")):
        anidado = False
        for a in t.iterancestors():
            if a is p:
                break
            if a.tag in (qn("w:txbxContent"), qn("w:sdt")):
                anidado = True
                break
        if not anidado:
            salida.append(t)
    return salida


def set_paragraph_runs_text(p, texto: str | None = None, huecos: list[str] | None = None,
                            font_pt: float | None = None, patron_hueco: str = RE_HUECO) -> None:

    ts = paragraph_text_runs(p)
    if texto is not None:
        if not ts:
            run = OxmlElement("w:r")
            node = OxmlElement("w:t")
            run.append(node)
            p.append(run)
            ts = [node]
        ts[0].text = texto
        for extra in ts[1:]:
            extra.text = ""
        for t in ts:
            t.set(qn("xml:space"), "preserve")
        _fijar_tamano(ts[0].getparent(), font_pt)
        return

    if huecos is None:
        raise ValueError("set_paragraph_runs_text: hace falta `texto` o `huecos`")

    unido = "".join(t.text or "" for t in ts)
    matches = list(re.finditer(patron_hueco, unido))
    if len(matches) != len(huecos):
        raise ValueError(f"El parrafo tiene {len(matches)} hueco(s) y la marca"
                         f" trae {len(huecos)} texto(s): no se llena a ciegas.")
    tramos, pos = [], 0
    for t in ts:
        largo = len(t.text or "")
        tramos.append((pos, pos + largo))
        pos += largo

    for m, nuevo in reversed(list(zip(matches, huecos))):
        if nuevo is None:
            continue
        ini, fin = m.span()
        primero = True
        for t, (s, e) in zip(ts, tramos):
            if e <= ini or s >= fin:
                continue
            a, b = max(s, ini) - s, min(e, fin) - s
            texto_t = t.text or ""
            t.text = texto_t[:a] + (nuevo if primero else "") + texto_t[b:]
            t.set(qn("xml:space"), "preserve")
            if primero:
                _fijar_tamano(t.getparent(), font_pt)
            primero = False


W14_CHECKBOX = "{http://schemas.microsoft.com/office/word/2010/wordml}checkbox"


def controles(element) -> list:
    return list(element.iter(qn("w:sdt")))


def control_tipo(sdt) -> str:
    pr = sdt.find(qn("w:sdtPr"))
    if pr is None:
        return "texto"
    if pr.find(W14_CHECKBOX) is not None:
        return "casilla"
    if pr.find(qn("w:dropDownList")) is not None or pr.find(qn("w:comboBox")) is not None:
        return "lista"
    if pr.find(qn("w:date")) is not None:
        return "fecha"
    return "texto"


def control_alias(sdt) -> str | None:
    pr = sdt.find(qn("w:sdtPr"))
    alias = pr.find(qn("w:alias")) if pr is not None else None
    return alias.get(qn("w:val")) if alias is not None else None


def _textos_del_control(sdt) -> list:
    contenido = sdt.find(qn("w:sdtContent"))
    if contenido is None:
        return []
    return [t for t in contenido.iter(qn("w:t"))
            if next(a for a in t.iterancestors() if a.tag == qn("w:sdt")) is sdt]


def control_texto(sdt) -> str:
    return "".join(t.text or "" for t in _textos_del_control(sdt))


def marcador_control_casilla(sdt) -> str:
    tag = sdt.find(f"{qn('w:sdtPr')}/{qn('w:tag')}")
    return tag.get(qn("w:val"), "") if tag is not None else ""


def control_casilla_corresponde(sdt, etiqueta: str) -> bool:
    previo = sdt.getprevious()
    return (control_tipo(sdt) == "casilla" and previo is not None
            and "".join(t.text or "" for t in previo.iter(qn("w:t"))).strip() == etiqueta)


def marcar_control_casilla(sdt, marcador: str, etiqueta: str) -> None:
    pr = sdt.find(qn("w:sdtPr"))
    if not control_casilla_corresponde(sdt, etiqueta) or pr.find(qn("w:tag")) is not None:
        raise ValueError(f"Se esperaba la casilla de {etiqueta!r} sin etiqueta técnica")
    tag = OxmlElement("w:tag")
    tag.set(qn("w:val"), marcador)
    pr.append(tag)


def escribir_control_casilla(sdt, activo: bool) -> None:
    pr = sdt.find(qn("w:sdtPr"))
    checkbox = pr.find(W14_CHECKBOX)
    ns = W14_CHECKBOX.split("}")[0] + "}"
    checkbox.find(ns + "checked").set(ns + "val", "1" if activo else "0")
    estado = checkbox.find(ns + ("checkedState" if activo else "uncheckedState"))
    _textos_del_control(sdt)[0].text = chr(int(estado.get(ns + "val"), 16))
    pr.remove(pr.find(qn("w:tag")))


def control_opciones(sdt) -> list[str]:
    pr = sdt.find(qn("w:sdtPr"))
    return [li.get(qn("w:displayText")) for li in pr.iter(qn("w:listItem"))
            if li.get(qn("w:displayText"))] if pr is not None else []


def escribir_en_control(sdt, texto: str, font_pt: float | None = None) -> None:
    if control_tipo(sdt) == "casilla":
        raise ValueError("Un control casilla no lleva texto")
    contenido = sdt.find(qn("w:sdtContent"))
    if contenido is None:
        raise ValueError("Control de contenido sin w:sdtContent")
    ts = _textos_del_control(sdt)
    if not ts:
        destino = next((p for p in contenido.iter(qn("w:p"))
                        if next(a for a in p.iterancestors() if a.tag == qn("w:sdt")) is sdt),
                       contenido)
        run = OxmlElement("w:r")
        node = OxmlElement("w:t")
        run.append(node)
        destino.append(run)
        ts = [node]
    ts[0].text = texto
    for extra in ts[1:]:
        extra.text = ""
    for t in ts:
        t.set(qn("xml:space"), "preserve")
    pr = sdt.find(qn("w:sdtPr"))
    aviso = pr.find(qn("w:showingPlcHdr")) if pr is not None else None
    run = ts[0].getparent()
    if aviso is not None:
        pr.remove(aviso)
        previo = run.find(qn("w:rPr"))
        if previo is not None:
            run.remove(previo)
        propio = pr.find(qn("w:rPr"))
        if propio is not None:
            run.insert(0, copy.deepcopy(propio))
    _fijar_tamano(run, font_pt)


def _sin_tildes(texto: str) -> str:
    plano = unicodedata.normalize("NFKD", texto)
    return " ".join("".join(c for c in plano if not unicodedata.combining(c)).upper().split())


def _raiz(palabra: str) -> str:
    return palabra[:-1] if len(palabra) > 3 and palabra[-1] in "OA" else palabra


def opcion_de_lista(sdt, valor: str) -> str:
    if control_tipo(sdt) != "lista" or not valor.strip():
        return valor
    buscado = _sin_tildes(valor)
    opciones = control_opciones(sdt)
    for opcion in opciones:
        if _sin_tildes(opcion) == buscado:
            return opcion
    raices = [_raiz(p) for p in buscado.split()]
    for opcion in opciones:
        if [_raiz(p) for p in _sin_tildes(opcion).split()] == raices:
            return opcion
    return valor


def fijar_fecha_de_control(sdt, texto: str) -> None:
    if control_tipo(sdt) != "fecha":
        return
    m = re.fullmatch(r"\s*(\d{1,2})/(\d{1,2})/(\d{4})\s*", texto)
    if not m:
        return
    dia, mes, anio = (int(x) for x in m.groups())
    fecha = sdt.find(qn("w:sdtPr")).find(qn("w:date"))
    fecha.set(qn("w:fullDate"), f"{anio:04d}-{mes:02d}-{dia:02d}T00:00:00Z")


def limpiar_respuesta(p) -> None:
    if p.xpath('.//a:blip | .//*[local-name()="imagedata"] | .//w:txbxContent | .//w:sdt | .//w:fldChar | .//w:object'):
        raise ValueError('La respuesta contiene una imagen, cuadro, control o campo; no se limpia')
    for dibujo in p.xpath('.//w:drawing'):
        medidas = dibujo.xpath('.//wp:extent')
        if not medidas or any(int(e.get('cx', '0')) < 127000 or not 0 <= int(e.get('cy', '0')) <= 12700 for e in medidas):
            raise ValueError('La respuesta contiene un dibujo que no es una raya horizontal')
    textos = paragraph_text_runs(p)
    formato = textos[0].getparent().find(qn('w:rPr')) if textos else None
    formato = copy.deepcopy(formato) if formato is not None else None
    if formato is not None:
        for item in list(formato):
            if item.tag in (qn('w:u'), qn('w:highlight')):
                formato.remove(item)
    for child in list(p):
        if child.tag != qn('w:pPr'):
            p.remove(child)
    if textos:
        run = OxmlElement('w:r')
        if formato is not None:
            run.append(formato)
        run.append(OxmlElement('w:t'))
        p.append(run)


def set_cell_text(cell, text: str, font_pt: float | None = None) -> None:
    for extra_p in cell.paragraphs[1:]:
        extra_p._element.getparent().remove(extra_p._element)
    p = cell.paragraphs[0]
    runs = p.runs
    if runs:
        runs[0].text = text
        for run in runs[1:]:
            run._element.getparent().remove(run._element)
        target_run = runs[0]
    else:
        target_run = p.add_run(text)
    if font_pt is not None:
        target_run.font.size = Pt(font_pt)
