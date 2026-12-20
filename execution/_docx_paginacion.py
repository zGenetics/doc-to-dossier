from docx.oxml import OxmlElement
from docx.oxml.ns import qn


def tabla_en_linea(tbl) -> bool:
    tbl_pr = tbl.find(qn("w:tblPr"))
    flotante = tbl_pr.find(qn("w:tblpPr")) if tbl_pr is not None else None
    if flotante is None:
        return False
    tbl_pr.remove(flotante)

    for extra in tbl_pr.findall(qn("w:tblOverlap")):
        tbl_pr.remove(extra)
    return True


def _vacio(p) -> bool:
    return not "".join(p.itertext()).strip() and not p.findall(".//" + qn("w:drawing")) \
        and not p.findall(".//" + qn("w:pict")) and not p.findall(".//" + qn("w:br"))


def _hijo(padre, tag):
    nodo = padre.find(qn(tag))
    if nodo is None:
        nodo = OxmlElement(tag)
        padre.append(nodo)
    return nodo


def ajustar_tabla_al_ancho(tbl, ancho_twips: int) -> bool:
    if ancho_twips <= 0:
        raise ValueError("El ancho disponible de la tabla debe ser positivo")
    grid = tbl.find(qn("w:tblGrid"))
    cols = [] if grid is None else list(grid)
    anteriores = [int(c.get(qn("w:w"))) for c in cols]
    total = sum(anteriores)
    if not total or total <= ancho_twips:
        return False
    nuevos = [round(w * ancho_twips / total) for w in anteriores]
    nuevos[-1] += ancho_twips - sum(nuevos)
    for col, ancho in zip(cols, nuevos):
        col.set(qn("w:w"), str(ancho))
    pr = _hijo(tbl, "w:tblPr")
    medida = _hijo(pr, "w:tblW")
    medida.set(qn("w:type"), "dxa")
    medida.set(qn("w:w"), str(ancho_twips))
    for tr in tbl.findall(qn("w:tr")):
        antes = tr.find(qn("w:trPr") + "/" + qn("w:gridBefore"))
        indice = int(antes.get(qn("w:val"))) if antes is not None else 0
        for tc in tr.findall(qn("w:tc")):
            tcpr = _hijo(tc, "w:tcPr")
            span = tcpr.find(qn("w:gridSpan"))
            n = int(span.get(qn("w:val"))) if span is not None else 1
            if indice + n > len(nuevos):
                raise ValueError("Las celdas de la tabla no corresponden a su grilla")
            ancho = _hijo(tcpr, "w:tcW")
            ancho.set(qn("w:type"), "dxa")
            ancho.set(qn("w:w"), str(sum(nuevos[indice:indice + n])))
            indice += n
    return True


def fundir_seccion_vacia(body) -> bool:
    final = body.find(qn("w:sectPr"))
    hijos = [c for c in body.iterchildren() if c is not final]
    cola = []
    for c in reversed(hijos):
        sect = c.find(qn("w:pPr") + "/" + qn("w:sectPr")) if c.tag == qn("w:p") else None
        if sect is not None:
            if not cola or final is None:
                return False
            for p in cola:
                body.remove(p)
            c.find(qn("w:pPr")).remove(sect)
            body.replace(final, sect)
            return True
        if c.tag != qn("w:p") or not _vacio(c):
            return False
        cola.append(c)
    return False


def compactar_final(body) -> int:
    hijos = [c for c in body.iterchildren() if c.tag != qn("w:sectPr")]
    tocados = 0
    for p in reversed(hijos):
        if p.tag != qn("w:p") or not _vacio(p) or p.find(qn("w:pPr") + "/" + qn("w:sectPr")) is not None:
            break
        ppr = p.find(qn("w:pPr"))
        if ppr is None:
            ppr = OxmlElement("w:pPr")
            p.insert(0, ppr)
        espacio = _hijo(ppr, "w:spacing")
        espacio.set(qn("w:before"), "0")
        espacio.set(qn("w:after"), "0")
        espacio.set(qn("w:line"), "20")
        espacio.set(qn("w:lineRule"), "exact")
        rpr = _hijo(ppr, "w:rPr")
        for tag in ("w:sz", "w:szCs"):
            _hijo(rpr, tag).set(qn("w:val"), "2")
        tocados += 1
    return tocados
