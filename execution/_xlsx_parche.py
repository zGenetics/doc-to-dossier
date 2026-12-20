import copy
import re
import zipfile
from pathlib import Path, PurePosixPath

from lxml import etree
from openpyxl.styles import Alignment
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.utils.cell import coordinate_from_string

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_X14 = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def _q(tag: str) -> str:
    return f"{{{NS}}}{tag}"


_ANTES_DE_DEFINED_NAMES = ("fileVersion", "fileSharing", "workbookPr", "AlternateContent",
                           "revisionPtr", "absPath", "workbookProtection", "bookViews", "sheets",
                           "functionGroups", "externalReferences")

_ALINEACION_VIGILADA = ("shrink_to_fit", "wrap_text")


def _alineacion(celda) -> tuple:
    al = celda.alignment if celda is not None else Alignment()
    return tuple(bool(getattr(al, a)) for a in _ALINEACION_VIGILADA)


def _tamano(celda):
    return celda.font.sz if celda is not None and celda.font is not None else None


def _comparable(valor):
    if hasattr(valor, "ref") and hasattr(valor, "text"):
        return (type(valor).__name__, valor.ref, valor.text)
    if type(valor).__name__ == "DataTableFormula":
        return (type(valor).__name__, tuple(sorted(vars(valor).items())))
    return valor


def cambios_entre(original, modificado) -> dict:
    valores, estilo = {}, {}
    for ws in modificado.worksheets:
        if ws.title not in original.sheetnames:
            raise ValueError(f"Hoja nueva {ws.title!r}: el parche solo toca hojas existentes")
        ws0 = original[ws.title]
        for (fila, col), celda in ws._cells.items():
            if type(celda).__name__ == "MergedCell":
                continue
            antes = ws0._cells.get((fila, col))
            coord = f"{get_column_letter(col)}{fila}"
            if _comparable(celda.value) != _comparable(antes.value if antes is not None else None):
                valores[(ws.title, coord)] = celda.value

            if antes is None and not celda.has_style:
                continue
            if _alineacion(celda) != _alineacion(antes) or _tamano(celda) != _tamano(antes):
                cambio = dict(zip(_ALINEACION_VIGILADA, _alineacion(celda)))
                if _tamano(celda) != _tamano(antes):
                    cambio["sz"] = _tamano(celda)
                estilo[(ws.title, coord)] = cambio
    nombres, comentarios = {}, {}
    comentarios_previos = {n: dn.comment for n, dn in original.defined_names.items()}
    previos = {n: dn.attr_text for n, dn in original.defined_names.items()}
    for nombre, dn in modificado.defined_names.items():
        if previos.get(nombre) != dn.attr_text:
            nombres[nombre] = dn.attr_text
        if comentarios_previos.get(nombre) != dn.comment:
            comentarios[nombre] = dn.comment
    quitados = set(previos) - set(modificado.defined_names.keys())
    if quitados:
        raise ValueError(f"Nombres definidos quitados ({', '.join(sorted(quitados))}): el parche"
                         " no borra nombres")

    altos = {}
    for ws in modificado.worksheets:
        ws0 = original[ws.title]
        for fila, dim in list(ws.row_dimensions.items()):
            antes = ws0.row_dimensions[fila].height if fila in ws0.row_dimensions else None
            if dim.height is not None and dim.height != antes:
                altos[(ws.title, fila)] = dim.height

    saltos = set()
    for ws in modificado.worksheets:
        previos = {b.id for b in original[ws.title].row_breaks.brk}
        saltos |= {(ws.title, b.id) for b in ws.row_breaks.brk if b.id not in previos}
    resultado = {"valores": valores, "estilo": estilo, "nombres": nombres, "altos": altos,
                 "saltos": saltos, "comentarios_nombres": comentarios}
    impresion = {}
    for ws in modificado.worksheets:
        antes = original[ws.title]
        cambios = {k: getattr(ws.page_setup, k) for k in ('scale', 'fitToWidth', 'fitToHeight', 'orientation')
                   if getattr(ws.page_setup, k) != getattr(antes.page_setup, k)}
        previo = antes.sheet_properties.pageSetUpPr
        actual = ws.sheet_properties.pageSetUpPr
        if (getattr(previo, 'fitToPage', None) != getattr(actual, 'fitToPage', None)):
            cambios['fitToPage'] = getattr(actual, 'fitToPage', None)
        if cambios:
            impresion[ws.title] = cambios
    if impresion:
        resultado['impresion'] = impresion
    columnas, areas = {}, {}
    for ws in modificado.worksheets:
        antes = original[ws.title]
        for col, dim in ws.column_dimensions.items():
            previo = antes.column_dimensions.get(col)
            if previo is None or dim.width != previo.width:
                columnas[(ws.title, col)] = dim.width
        if str(ws.print_area) != str(antes.print_area):
            areas[ws.title] = str(ws.print_area)
    if columnas:
        resultado['columnas'] = columnas
    if areas:
        resultado['areas_impresion'] = areas
    combinadas = {}
    for ws in modificado.worksheets:
        antes = {str(r) for r in original[ws.title].merged_cells.ranges}
        nuevas = {str(r) for r in ws.merged_cells.ranges} - antes
        if nuevas:
            combinadas[ws.title] = sorted(nuevas)
    if combinadas:
        resultado["combinar"] = combinadas
    estados = {ws.title: ws.sheet_state for ws in modificado.worksheets
               if ws.sheet_state != original[ws.title].sheet_state}
    if estados:
        resultado['estados_hojas'] = estados
    return resultado


def _partes_de_hojas(z: zipfile.ZipFile) -> dict[str, str]:
    wb = etree.fromstring(z.read("xl/workbook.xml"))
    rels = etree.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    destino = {r.get("Id"): r.get("Target") for r in rels.iter(f"{{{NS_REL}}}Relationship")}
    salida = {}
    for hoja in wb.iter(_q("sheet")):
        target = destino[hoja.get(f"{{{NS_R}}}id")]
        ruta = target.lstrip("/") if target.startswith("/") else str(PurePosixPath("xl") / target)
        salida[hoja.get("name")] = ruta
    return salida


def _num_col(ref: str) -> int:
    return column_index_from_string(coordinate_from_string(ref)[0])


def _estilo_por_defecto(hoja, fila_el, col: int) -> str | None:
    if fila_el is not None and fila_el.get("customFormat") in ("1", "true") and fila_el.get("s"):
        return fila_el.get("s")
    cols = hoja.find(_q("cols"))
    if cols is not None:
        for c in cols.iter(_q("col")):
            if int(c.get("min")) <= col <= int(c.get("max")) and c.get("style"):
                return c.get("style")
    return None


def _fila(hoja, fila: int):
    datos = hoja.find(_q("sheetData"))
    for r in datos.iter(_q("row")):
        n = int(r.get("r"))
        if n == fila:
            return r
        if n > fila:
            fila_el = etree.Element(_q("row"), r=str(fila))
            r.addprevious(fila_el)
            return fila_el
    return etree.SubElement(datos, _q("row"), r=str(fila))


def _celda(hoja, coord: str):
    col, fila = coordinate_from_string(coord)
    ncol = column_index_from_string(col)
    fila_el = _fila(hoja, fila)
    for c in fila_el.iter(_q("c")):
        nc = _num_col(c.get("r"))
        if nc == ncol:
            return c
        if nc > ncol:
            nueva = etree.Element(_q("c"), r=coord)
            c.addprevious(nueva)
            break
    else:
        nueva = etree.SubElement(fila_el, _q("c"), r=coord)
    estilo = _estilo_por_defecto(hoja, fila_el, ncol)
    if estilo:
        nueva.set("s", estilo)
    spans = fila_el.get("spans")
    if spans:

        desde, hasta = (int(x) for x in spans.split(":"))
        if not desde <= ncol <= hasta:
            del fila_el.attrib["spans"]
    return nueva


def _escribir(hoja, coord: str, valor, ubicacion: str) -> bool:
    c = _celda(hoja, coord)
    formula = c.find(_q("f"))
    if formula is not None and (formula.get("t") == "array" or formula.get("ref")):
        raise ValueError(f"{ubicacion}: la celda es el origen de una formula compartida o"
                         " matricial; reemplazarla romperia las celdas que dependen de ella")
    for hijo in list(c):
        if hijo.tag in (_q("v"), _q("is"), _q("f")):
            c.remove(hijo)
    for attr in ("t", "cm", "vm"):
        c.attrib.pop(attr, None)
    if valor is None or valor == "":
        return formula is not None
    if isinstance(valor, bool):
        c.set("t", "b")
        etree.SubElement(c, _q("v")).text = "1" if valor else "0"
    elif isinstance(valor, (int, float)):
        etree.SubElement(c, _q("v")).text = repr(valor) if isinstance(valor, float) else str(valor)
    elif isinstance(valor, str):
        c.set("t", "inlineStr")
        t = etree.SubElement(etree.SubElement(c, _q("is")), _q("t"))
        t.text = valor
        if valor != valor.strip() or "\n" in valor:
            t.set(XML_SPACE, "preserve")
    else:
        raise TypeError(f"{ubicacion}: valor de tipo {type(valor).__name__} ({valor!r}); el"
                        " parche escribe texto, numeros o vacio")
    return formula is not None


def _quitar_de_calc_chain(contenido: dict, indice_hoja: dict, quitadas: set) -> None:
    parte = "xl/calcChain.xml"
    if not quitadas or parte not in contenido:
        return None
    raiz = etree.fromstring(contenido[parte])
    objetivo = {(indice_hoja[h], coord) for h, coord in quitadas}
    actual = None
    pendiente = None
    for c in list(raiz.iter(_q("c"))):
        if c.get("i") is not None:
            actual = int(c.get("i"))
            pendiente = None
        elif pendiente is not None:
            c.set("i", str(pendiente))
            pendiente = None
        if (actual, c.get("r")) in objetivo:
            if c.get("i") is not None:
                pendiente = actual
            raiz.remove(c)
    return _serializar(raiz) if raiz.find(_q("c")) is not None else b""


def _sin_parte(contenido: dict, parte: str) -> dict:
    reescritas = {}
    tipos = etree.fromstring(contenido["[Content_Types].xml"])
    for o in list(tipos):
        if o.get("PartName") == "/" + parte:
            tipos.remove(o)
    reescritas["[Content_Types].xml"] = _serializar(tipos)
    rels = etree.fromstring(contenido["xl/_rels/workbook.xml.rels"])
    nombre = PurePosixPath(parte).name
    for r in list(rels):
        if r.get("Target", "").lstrip("/").endswith(nombre):
            rels.remove(r)
    reescritas["xl/_rels/workbook.xml.rels"] = _serializar(rels)
    return reescritas


def _fuente_con_tamano(styles, font_id: str | None, sz) -> str:
    fonts = styles.find(_q("fonts"))
    lista = fonts.findall(_q("font"))
    fuente = copy.deepcopy(lista[int(font_id or 0)])
    tam = fuente.find(_q("sz"))
    if tam is None:
        tam = etree.Element(_q("sz"))
        fuente.insert(0, tam)
    tam.set("val", f"{float(sz):g}")
    fonts.append(fuente)
    fonts.set("count", str(len(lista) + 1))
    return str(len(lista))


def _estilo_con_alineacion(styles, cache: dict, s: str | None, ajuste: dict) -> str:
    clave = (s or "0", tuple(sorted(ajuste.items())))
    if clave in cache:
        return cache[clave]
    xfs = styles.find(_q("cellXfs"))
    lista = xfs.findall(_q("xf"))
    xf = copy.deepcopy(lista[int(s or 0)])
    al = xf.find(_q("alignment"))
    if al is None:
        al = etree.Element(_q("alignment"))
        xf.insert(0, al)
    for attr, xml in (("shrink_to_fit", "shrinkToFit"), ("wrap_text", "wrapText")):
        if ajuste.get(attr):
            al.set(xml, "1")
        else:
            al.attrib.pop(xml, None)
    xf.set("applyAlignment", "1")
    if ajuste.get("sz"):
        xf.set("fontId", _fuente_con_tamano(styles, xf.get("fontId"), ajuste["sz"]))
        xf.set("applyFont", "1")
    xfs.append(xf)
    xfs.set("count", str(len(lista) + 1))
    cache[clave] = str(len(lista))
    return cache[clave]


def _poner_nombres(wb_xml, nombres: dict, comentarios: dict | None = None) -> None:
    dn = wb_xml.find(_q("definedNames"))
    if dn is None:
        dn = etree.Element(_q("definedNames"))
        ultimo = None
        for hijo in wb_xml:
            local = etree.QName(hijo).localname
            if local in _ANTES_DE_DEFINED_NAMES:
                ultimo = hijo
        if ultimo is None:
            wb_xml.insert(0, dn)
        else:
            ultimo.addnext(dn)
    existentes = {d.get("name"): d for d in dn.findall(_q("definedName"))
                  if d.get("localSheetId") is None}
    for nombre, texto in sorted(nombres.items()):
        d = existentes.get(nombre)
        if d is None:
            d = etree.SubElement(dn, _q("definedName"), name=nombre)
            existentes[nombre] = d
        d.text = texto
        if nombre.startswith(('_dossier_impresion_firma_', '_dossier_control_', '_dossier_anexo_')):
            d.set('hidden', '1')
    for nombre, comentario in (comentarios or {}).items():
        if nombre not in existentes:
            raise ValueError(f"No existe el nombre definido {nombre!r} para su comentario")
        if comentario is None:
            existentes[nombre].attrib.pop("comment", None)
        else:
            existentes[nombre].set("comment", comentario)


def _rels_de(contenido: dict, parte: str) -> dict[str, str]:
    ruta = PurePosixPath(parte)
    rels = ruta.parent / "_rels" / (ruta.name + ".rels")
    if str(rels) not in contenido:
        return {}
    salida = {}
    for r in etree.fromstring(contenido[str(rels)]).iter(f"{{{NS_REL}}}Relationship"):
        target = r.get("Target")
        if r.get("TargetMode") == "External":
            continue
        if target.startswith("/"):
            salida[r.get("Id")] = target.lstrip("/")
        else:
            partes = []
            for trozo in (ruta.parent / target).parts:
                if trozo == "..":
                    partes.pop()
                else:
                    partes.append(trozo)
            salida[r.get("Id")] = "/".join(partes)
    return salida


def controles_de_hoja(contenido: dict, parte_hoja: str) -> dict[str, dict]:
    hoja = etree.fromstring(contenido[parte_hoja])
    rels = _rels_de(contenido, parte_hoja)
    legacy = hoja.find(_q("legacyDrawing"))
    vml = rels.get(legacy.get(f"{{{NS_R}}}id")) if legacy is not None else None
    salida = {}
    for control in hoja.iter(_q("control")):
        ruta = rels.get(control.get(f"{{{NS_R}}}id"))
        if ruta is None or ruta not in contenido:
            continue
        pr = etree.fromstring(contenido[ruta])
        sel = pr.get("sel")
        salida[control.get("name")] = {"tipo": pr.get("objectType"),
                                       "sel": int(sel) if sel is not None else None,
                                       "ctrlprop": ruta, "vml": vml,
                                       "shape": f"_x0000_s{control.get('shapeId')}"}
    return salida


def _seleccionar(contenido: dict, control: dict, sel: int, ubicacion: str) -> dict:
    if control['tipo'] == 'CheckBox':
        if sel not in (0, 1):
            raise ValueError(f'{ubicacion}: una casilla requiere 0 o 1')
        pr = etree.fromstring(contenido[control['ctrlprop']])
        if sel:
            pr.set('checked', 'Checked')
        else:
            pr.attrib.pop('checked', None)
        reescritas = {control['ctrlprop']: _serializar(pr)}
        if control['vml'] and control['vml'] in contenido:
            vml = contenido[control['vml']]
            forma = re.search(rb'<v:shape\b[^>]*\bid="' + re.escape(control['shape'].encode())
                              + rb'".*?</v:shape>', vml, re.S)
            if forma is None:
                raise ValueError(f"{ubicacion}: falta la forma VML de la casilla")
            bloque = re.sub(rb'\s*<x:Checked>[^<]*</x:Checked>', b'', forma.group(0))
            if sel:
                bloque = bloque.replace(b'</x:ClientData>', b'<x:Checked>1</x:Checked></x:ClientData>')
            reescritas[control['vml']] = vml[:forma.start()] + bloque + vml[forma.end():]
        return reescritas
    if control["tipo"] != "Drop":
        raise ValueError(f"{ubicacion}: el control es {control['tipo']}, no una lista desplegable")
    reescritas = {}
    pr = etree.fromstring(contenido[control["ctrlprop"]])
    if sel:
        pr.set("sel", str(sel))
    else:
        pr.attrib.pop("sel", None)
    reescritas[control["ctrlprop"]] = _serializar(pr)
    if control["vml"] and control["vml"] in contenido:

        vml = contenido[control["vml"]]
        forma = re.search(rb'<v:shape\b[^>]*\bid="' + re.escape(control["shape"].encode())
                          + rb'".*?</v:shape>', vml, re.S)
        if forma is None:
            raise ValueError(f"{ubicacion}: la forma {control['shape']} no esta en el VML")
        bloque = re.sub(rb"\s*<x:Sel>\d+</x:Sel>", b"", forma.group(0))
        if sel:
            bloque = bloque.replace(b"</x:ClientData>", b"<x:Sel>%d</x:Sel></x:ClientData>" % sel)
        reescritas[control["vml"]] = vml[:forma.start()] + bloque + vml[forma.end():]
    return reescritas


NS_XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
REL_DRAWING = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing"
REL_IMAGE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
CT_DRAWING = "application/vnd.openxmlformats-officedocument.drawing+xml"

_DESPUES_DE_DRAWING = ("legacyDrawing", "legacyDrawingHF", "drawingHF", "picture", "oleObjects",
                       "controls", "webPublishItems", "tableParts", "extLst")


_DESPUES_DE_SALTOS = ("colBreaks", "customProperties", "cellWatches", "ignoredErrors", "smartTags",
                      "drawing") + _DESPUES_DE_DRAWING


def _poner_saltos(hoja, filas: list[int]) -> None:
    saltos = hoja.find(_q("rowBreaks"))
    if saltos is None:
        saltos = etree.Element(_q("rowBreaks"))
        for hijo in hoja:
            if etree.QName(hijo).localname in _DESPUES_DE_SALTOS:
                hijo.addprevious(saltos)
                break
        else:
            hoja.append(saltos)
    ya = {int(b.get("id")) for b in saltos.findall(_q("brk"))}
    for fila in filas:
        if fila not in ya:
            etree.SubElement(saltos, _q("brk"), id=str(fila), max="16383", man="1")
    n = len(saltos.findall(_q("brk")))
    saltos.set("count", str(n))
    saltos.set("manualBreakCount", str(n))


def _ruta_rels(parte: str) -> str:
    ruta = PurePosixPath(parte)
    return str(ruta.parent / "_rels" / (ruta.name + ".rels"))


def _rels_xml(actual: dict, parte: str):
    ruta = _ruta_rels(parte)
    if ruta in actual:
        return etree.fromstring(actual[ruta])
    return etree.Element(f"{{{NS_REL}}}Relationships", nsmap={None: NS_REL})


def _nuevo_rid(rels) -> str:
    usados = {r.get("Id") for r in rels}
    n = 1
    while f"rId{n}" in usados:
        n += 1
    return f"rId{n}"


def _relativa(desde: str, hacia: str) -> str:
    a, b = PurePosixPath(desde).parent.parts, PurePosixPath(hacia).parts
    comun = 0
    while comun < min(len(a), len(b)) and a[comun] == b[comun]:
        comun += 1
    return "/".join([".."] * (len(a) - comun) + list(b[comun:]))


def _libre(actual: dict, plantilla: str) -> str:
    n = 1
    while plantilla.format(n) in actual:
        n += 1
    return plantilla.format(n)


def _dibujo_de_hoja(actual: dict, parte_hoja: str, reescritas: dict) -> str:
    hoja = etree.fromstring(actual[parte_hoja])
    existente = hoja.find(_q("drawing"))
    if existente is not None:
        return _rels_de(actual, parte_hoja)[existente.get(f"{{{NS_R}}}id")]
    dibujo = _libre(actual, "xl/drawings/drawing{}.xml")
    reescritas[dibujo] = _serializar(etree.Element(f"{{{NS_XDR}}}wsDr",
                                                   nsmap={"xdr": NS_XDR, "a": NS_A}))
    rels = _rels_xml(actual, parte_hoja)
    rid = _nuevo_rid(rels)
    etree.SubElement(rels, f"{{{NS_REL}}}Relationship", Id=rid, Type=REL_DRAWING,
                     Target=_relativa(parte_hoja, dibujo))
    reescritas[_ruta_rels(parte_hoja)] = _serializar(rels)
    nuevo = etree.Element(_q("drawing"))
    nuevo.set(f"{{{NS_R}}}id", rid)
    siguiente = next((h for h in hoja if etree.QName(h).localname in _DESPUES_DE_DRAWING), None)
    if siguiente is None:
        hoja.append(nuevo)
    else:
        siguiente.addprevious(nuevo)
    reescritas[parte_hoja] = _serializar(hoja)
    tipos = etree.fromstring(actual["[Content_Types].xml"])
    etree.SubElement(tipos, f"{{{NS_CT}}}Override", PartName="/" + dibujo, ContentType=CT_DRAWING)
    reescritas["[Content_Types].xml"] = _serializar(tipos)
    actual.update(reescritas)
    return dibujo


def _poner_imagenes(contenido: dict, reescritas: dict, partes: dict, imagenes: list) -> None:
    for img in imagenes:
        actual = {**contenido, **reescritas}
        if img["hoja"] not in partes:
            raise KeyError(f"El libro no tiene la hoja {img['hoja']!r}")
        dibujo = _dibujo_de_hoja(actual, partes[img["hoja"]], reescritas)
        actual = {**contenido, **reescritas}
        media = _libre(actual, "xl/media/firma{}.png")
        reescritas[media] = img["png"]
        rels = _rels_xml(actual, dibujo)
        rid = _nuevo_rid(rels)
        etree.SubElement(rels, f"{{{NS_REL}}}Relationship", Id=rid, Type=REL_IMAGE,
                         Target=_relativa(dibujo, media))
        reescritas[_ruta_rels(dibujo)] = _serializar(rels)
        raiz = etree.fromstring(actual[dibujo])
        ids = [int(e.get("id")) for e in raiz.iter(f"{{{NS_XDR}}}cNvPr") if (e.get("id") or "").isdigit()]
        n = max(ids, default=0) + 1
        x, a, r = f"{{{NS_XDR}}}", f"{{{NS_A}}}", f"{{{NS_R}}}"
        ancla = etree.SubElement(raiz, x + "oneCellAnchor")
        desde = etree.SubElement(ancla, x + "from")
        for tag, valor in (("col", img["col"]), ("colOff", img["col_off"]),
                           ("row", img["fila"]), ("rowOff", img["fila_off"])):
            etree.SubElement(desde, x + tag).text = str(int(valor))
        etree.SubElement(ancla, x + "ext", cx=str(img["cx"]), cy=str(img["cy"]))
        pic = etree.SubElement(ancla, x + "pic")
        nv = etree.SubElement(pic, x + "nvPicPr")
        etree.SubElement(nv, x + "cNvPr", id=str(n), name=img.get("nombre") or f"Firma {n}",
                         descr="firma")
        etree.SubElement(etree.SubElement(nv, x + "cNvPicPr"), a + "picLocks", noChangeAspect="1")
        relleno = etree.SubElement(pic, x + "blipFill")
        etree.SubElement(relleno, a + "blip").set(r + "embed", rid)
        etree.SubElement(etree.SubElement(relleno, a + "stretch"), a + "fillRect")
        sp = etree.SubElement(pic, x + "spPr")
        xfrm = etree.SubElement(sp, a + "xfrm")
        etree.SubElement(xfrm, a + "off", x="0", y="0")
        etree.SubElement(xfrm, a + "ext", cx=str(img["cx"]), cy=str(img["cy"]))
        etree.SubElement(etree.SubElement(sp, a + "prstGeom", prst="rect"), a + "avLst")
        etree.SubElement(ancla, x + "clientData")
        reescritas[dibujo] = _serializar(raiz)
        tipos = etree.fromstring({**contenido, **reescritas}["[Content_Types].xml"])
        if not any(d.get("Extension", "").lower() == "png" for d in tipos.iter(f"{{{NS_CT}}}Default")):
            etree.SubElement(tipos, f"{{{NS_CT}}}Default", Extension="png", ContentType="image/png")
            tipos.insert(0, tipos[-1])
            reescritas["[Content_Types].xml"] = _serializar(tipos)


def _serializar(raiz) -> bytes:
    return etree.tostring(raiz, xml_declaration=True, encoding="UTF-8", standalone=True)


def _poner_impresion(raiz, cambios):
    setup = raiz.find(_q('pageSetup'))
    if setup is None:
        setup = etree.Element(_q('pageSetup'))
        margins = raiz.find(_q('pageMargins'))
        if margins is not None:
            margins.addnext(setup)
        else:
            siguiente = next((e for e in raiz if etree.QName(e).localname in
                              ('headerFooter', 'rowBreaks', 'colBreaks', 'drawing', 'legacyDrawing', 'extLst')), None)
            if siguiente is not None:
                siguiente.addprevious(setup)
            else:
                raiz.append(setup)
    for key, value in cambios.items():
        target = setup
        if key == 'fitToPage':
            props = raiz.find(_q('sheetPr'))
            if props is None:
                props = etree.Element(_q('sheetPr'));raiz.insert(0, props)
            target = props.find(_q('pageSetUpPr'))
            if target is None:
                target = etree.SubElement(props, _q('pageSetUpPr'))
        if value is None:
            target.attrib.pop(key, None)
        else:
            target.set(key, ('1' if value else '0') if isinstance(value, bool) else str(value))


def guardar_parcheando(src, dst, cambios: dict) -> dict:
    src, dst = Path(src), Path(dst)
    with zipfile.ZipFile(src) as z:
        infos = z.infolist()
        contenido = {i.filename: z.read(i.filename) for i in infos}
        partes = _partes_de_hojas(z)
    reescritas: dict[str, bytes] = {}

    por_hoja: dict[str, dict] = {}

    def de_hoja(hoja):
        return por_hoja.setdefault(hoja, {"valores": {}, "alineacion": {}, "altos": {},
                                          "saltos": []})

    for (hoja, coord), valor in cambios.get("valores", {}).items():
        de_hoja(hoja)["valores"][coord] = valor
    for (hoja, coord), ajuste in cambios.get("estilo", {}).items():
        de_hoja(hoja)["alineacion"][coord] = ajuste
    for (hoja, fila), alto in cambios.get("altos", {}).items():
        de_hoja(hoja)["altos"][fila] = alto
    for hoja, fila in sorted(cambios.get("saltos", ())):
        de_hoja(hoja)["saltos"].append(fila)
    for hoja, opciones in cambios.get('impresion', {}).items():
        de_hoja(hoja)['impresion'] = opciones
    for (hoja, col), ancho in cambios.get('columnas', {}).items():
        de_hoja(hoja).setdefault('columnas', {})[col] = ancho
    for hoja, rangos in cambios.get("combinar", {}).items():
        de_hoja(hoja)["combinar"] = rangos

    styles = None
    cache_estilos: dict = {}
    sin_formula: set = set()
    for hoja, cambios_hoja in por_hoja.items():
        if hoja not in partes:
            raise KeyError(f"El libro no tiene la hoja {hoja!r}")
        parte = partes[hoja]
        raiz = etree.fromstring(contenido[parte])
        if rangos := cambios_hoja.get("combinar"):
            combinadas = raiz.find(_q("mergeCells"))
            if combinadas is None:
                combinadas = etree.Element(_q("mergeCells"))
                anterior = next(raiz.find(_q(tag)) for tag in (
                    "customSheetViews", "dataConsolidate", "sortState", "autoFilter",
                    "scenarios", "sheetProtection", "sheetCalcPr", "sheetData")
                    if raiz.find(_q(tag)) is not None)
                anterior.addnext(combinadas)
            for rango in rangos:
                etree.SubElement(combinadas, _q("mergeCell"), ref=rango)
            combinadas.set("count", str(len(combinadas)))
        for coord, valor in cambios_hoja["valores"].items():
            if _escribir(raiz, coord, valor, f"{hoja}!{coord}"):
                sin_formula.add((hoja, coord))
        for coord, ajuste in cambios_hoja["alineacion"].items():
            if styles is None:
                styles = etree.fromstring(contenido["xl/styles.xml"])
            c = _celda(raiz, coord)
            c.set("s", _estilo_con_alineacion(styles, cache_estilos, c.get("s"), ajuste))
        for fila, alto in cambios_hoja["altos"].items():
            fila_el = _fila(raiz, fila)
            fila_el.set("ht", f"{float(alto):g}")
            fila_el.set("customHeight", "1")
        if cambios_hoja["saltos"]:
            _poner_saltos(raiz, cambios_hoja["saltos"])
        if cambios_hoja.get('impresion'):
            _poner_impresion(raiz, cambios_hoja['impresion'])
        for col, ancho in cambios_hoja.get('columnas', {}).items():
            numero = column_index_from_string(col)
            cols = raiz.find(_q('cols'))
            if cols is None:
                cols = etree.Element(_q('cols'))
                raiz.find(_q('sheetData')).addprevious(cols)
            existente = next((c for c in cols if int(c.get('min')) <= numero <= int(c.get('max'))), None)
            if existente is not None:

                minimo, maximo = int(existente.get('min')), int(existente.get('max'))
                if minimo < numero:
                    left = copy.copy(existente);left.set('max', str(numero - 1));cols.append(left)
                if numero < maximo:
                    right = copy.copy(existente);right.set('min', str(numero + 1));cols.append(right)
                existente.set('min', str(numero));existente.set('max', str(numero))
            else:
                existente = etree.SubElement(cols, _q('col'), min=str(numero), max=str(numero))
            existente.set('width', str(ancho));existente.set('customWidth', '1')
            cols[:] = sorted(cols, key=lambda c: int(c.get('min')))
        reescritas[parte] = _serializar(raiz)
    if styles is not None:
        reescritas["xl/styles.xml"] = _serializar(styles)
    cadena = _quitar_de_calc_chain(contenido, {h: n for n, h in enumerate(partes, start=1)},
                                   sin_formula)
    quitar: set = set()
    if cadena == b"":
        quitar.add("xl/calcChain.xml")
        reescritas.update(_sin_parte(contenido, "xl/calcChain.xml"))
    elif cadena is not None:
        reescritas["xl/calcChain.xml"] = cadena
    for (hoja, nombre), sel in cambios.get("controles", {}).items():
        if hoja not in partes:
            raise KeyError(f"El libro no tiene la hoja {hoja!r}")
        controles = controles_de_hoja(contenido, partes[hoja])
        if nombre not in controles:
            raise KeyError(f"{hoja}: no hay un control llamado {nombre!r}")
        cambiadas = _seleccionar({**contenido, **reescritas}, controles[nombre], sel,
                                 f"{hoja}!{nombre}")
        reescritas.update(cambiadas)
    if cambios.get("nombres") or cambios.get("comentarios_nombres"):
        wb_xml = etree.fromstring(contenido["xl/workbook.xml"])
        _poner_nombres(wb_xml, cambios.get("nombres", {}), cambios.get("comentarios_nombres"))
        reescritas["xl/workbook.xml"] = _serializar(wb_xml)
    if cambios.get('areas_impresion'):
        wb_xml = etree.fromstring(reescritas.get('xl/workbook.xml', contenido['xl/workbook.xml']))
        dn = wb_xml.find(_q('definedNames'))
        if dn is None:
            _poner_nombres(wb_xml, {})
            dn = wb_xml.find(_q('definedNames'))
        for hoja, area in cambios['areas_impresion'].items():
            indice = str(list(partes).index(hoja))
            actual = next((e for e in dn if e.get('name') == '_xlnm.Print_Area' and e.get('localSheetId') == indice), None)
            if not area:
                if actual is not None:
                    dn.remove(actual)
                continue
            if actual is None:
                actual = etree.SubElement(dn, _q('definedName'), name='_xlnm.Print_Area', localSheetId=indice)
            actual.text = area
        reescritas['xl/workbook.xml'] = _serializar(wb_xml)
    if cambios.get('estados_hojas'):
        wb_xml = etree.fromstring(reescritas.get('xl/workbook.xml', contenido['xl/workbook.xml']))
        for sheet in wb_xml.find(_q('sheets')):
            if sheet.get('name') in cambios['estados_hojas']:
                sheet.set('state', cambios['estados_hojas'][sheet.get('name')])
        reescritas['xl/workbook.xml'] = _serializar(wb_xml)
    if cambios.get("imagenes"):
        _poner_imagenes(contenido, reescritas, partes, cambios["imagenes"])

    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".parcial")
    with zipfile.ZipFile(tmp, "w") as out:
        for info in infos:
            if info.filename in quitar:
                continue
            datos = reescritas.get(info.filename, contenido[info.filename])
            nuevo = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            nuevo.compress_type = info.compress_type
            nuevo.external_attr = info.external_attr
            nuevo.create_system = info.create_system
            out.writestr(nuevo, datos)

        for nombre in sorted(set(reescritas) - {i.filename for i in infos}):
            out.writestr(zipfile.ZipInfo(nombre, date_time=(1980, 1, 1, 0, 0, 0)),
                         reescritas[nombre], compress_type=zipfile.ZIP_DEFLATED)
    tmp.replace(dst)
    return {"partes_reescritas": sorted(reescritas), "celdas": len(cambios.get("valores", {}))}


def partes_distintas(a, b) -> list[str]:
    with zipfile.ZipFile(a) as za, zipfile.ZipFile(b) as zb:
        na, nb = set(za.namelist()), set(zb.namelist())
        distintas = sorted(na ^ nb)
        distintas += sorted(n for n in na & nb if za.read(n) != zb.read(n))
    return distintas
