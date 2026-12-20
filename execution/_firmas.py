import json
import math
import re
from pathlib import Path

from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn

from _fill_common import NO_APLICA, celdas_existentes, resolve_cadena

FIRMA_RE = re.compile(r"\{\{firma:([^};]+)((?:;\w+=[^;}]+)*)\}\}")
EMU_CM = 360000
TWIPS_CM = 1440 / 2.54


ANCHO_CM, ALTO_CM = 5.0, 3.5


BAJADA_CM = 0.25


def texto_marcador(quien: str, **geometria) -> str:
    if not quien or "}" in quien or ";" in quien:
        raise ValueError(f"Firmante no valido: {quien!r}")
    return "{{firma:%s%s}}" % (quien.strip(), "".join(f";{k}={v:g}" if isinstance(v, (int, float))
                                                       else f";{k}={v}"
                                                       for k, v in geometria.items()))


def leer_marcador(texto: str) -> tuple[str, dict] | None:
    m = FIRMA_RE.search(texto or "")
    if not m:
        return None
    params = dict(p.split("=", 1) for p in m.group(2).split(";") if p)
    return m.group(1).strip(), params


def documento_de(quien: str, data: dict) -> str | None:
    valor = resolve_cadena(quien, data)
    if valor is NO_APLICA or valor in (None, ""):
        return None
    return normalizar_documento(str(valor)) or None


def normalizar_documento(valor: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", valor).upper()


def imagen_de(firmas_dir, documento: str | None) -> Path | None:
    if not firmas_dir or not documento:
        return None
    ruta = Path(firmas_dir) / f"{documento}.png"
    return ruta if ruta.is_file() else None


def tamano_de(imagen: Path) -> tuple[float, float]:
    config = imagen.with_suffix(".tamano.json")
    if not config.is_file():
        return ANCHO_CM, ALTO_CM
    datos = json.loads(config.read_text(encoding="utf-8-sig"))
    if not isinstance(datos, dict) or set(datos) != {"ancho_cm", "alto_cm"}:
        raise ValueError(f"{config.name}: se requieren ancho_cm y alto_cm")
    medidas = []
    for clave, limite in (("ancho_cm", ANCHO_CM), ("alto_cm", ALTO_CM)):
        valor = datos[clave]
        if (isinstance(valor, bool) or not isinstance(valor, (int, float))
                or not math.isfinite(valor) or not 0.5 <= valor <= limite):
            raise ValueError(f"{config.name}: {clave} debe estar entre 0.5 y {limite} cm")
        medidas.append(float(valor))
    return tuple(medidas)


def encajar(ancho: int, alto: int, caja_ancho: int, caja_alto: int) -> tuple[int, int]:
    if ancho <= 0 or alto <= 0:
        raise ValueError(f"Imagen sin tamano: {ancho}x{alto}")
    escala = min(caja_ancho / ancho, caja_alto / alto)
    return max(1, round(ancho * escala)), max(1, round(alto * escala))


class Informe:

    def __init__(self):
        self.puestas: list[dict] = []
        self.sin_imagen: list[dict] = []

    def como_json(self) -> dict:
        return {"puestas": len(self.puestas), "imagenes": self.puestas,
                "sin_imagen": self.sin_imagen}


def _resolver(quien: str, data: dict, firmas_dir, informe: Informe) -> Path | None:
    documento = documento_de(quien, data)
    imagen = imagen_de(firmas_dir, documento)
    if imagen is None:

        if resolve_cadena(quien, data) is not NO_APLICA and not (documento is None and "[" in quien):
            informe.sin_imagen.append({"quien": quien, "documento": documento})
    else:
        informe.puestas.append({"quien": quien, "documento": documento, "imagen": imagen.name})
    return imagen


def es_hueco_docx(p) -> bool:
    textos = [t.text or "" for t in p.iter(qn("w:t"))]
    return bool(textos) and all(FIRMA_RE.fullmatch(t) for t in textos)


def reservar_docx(p, marcas: list[dict]) -> None:
    if any(m.get('usar_espacio_previo') for m in marcas):
        previo = p.getprevious()
        while previo is not None and previo.tag == qn('w:p'):
            texto = ''.join(t.text or '' for t in previo.iter(qn('w:t'))).strip()
            protegido = previo.xpath('.//w:drawing | .//w:pict | .//w:object | .//w:fldChar | .//w:sectPr | .//w:br | .//w:pageBreakBefore')
            if texto or protegido:
                break
            anterior = previo.getprevious()
            previo.getparent().remove(previo)
            previo = anterior
    p.get_or_add_pPr().get_or_add_keepNext()
    fila = next(p.iterancestors(qn("w:tr")), None)
    alto_fila = fila.find(f"{qn('w:trPr')}/{qn('w:trHeight')}") if fila is not None else None
    if alto_fila is not None and alto_fila.get(qn("w:hRule")) == "exact":
        alto_fila.set(qn("w:hRule"), "atLeast")
    hueco = parse_xml(
        f'<w:p {nsdecls("w")}><w:pPr><w:keepNext/>'
        f'<w:spacing w:before="0" w:after="0" w:line="{round(ALTO_CM * TWIPS_CM)}" w:lineRule="exact"/>'
        f'<w:contextualSpacing w:val="0"/><w:rPr><w:sz w:val="2"/></w:rPr></w:pPr></w:p>')
    for m in marcas:
        geometria = {"x": float(m["x_cm"]) if m.get("x_cm") is not None else "centro",
                     "hueco": ALTO_CM}
        if m.get("bajada_cm") is not None:
            geometria["bajada"] = float(m["bajada_cm"])
        texto = texto_marcador(m["quien"], **geometria)
        hueco.append(parse_xml(
            f'<w:r {nsdecls("w")}><w:rPr><w:vanish/><w:sz w:val="2"/></w:rPr>'
            f'<w:t xml:space="preserve">{texto}</w:t></w:r>'))
    p.addprevious(hueco)


def _siguiente_docpr(doc) -> int:
    ids = [int(e.get("id")) for e in doc.element.body.iter(qn("wp:docPr"))
           if (e.get("id") or "").isdigit()]
    return max(ids, default=0) + 1


def _run_con_imagen(r_id: str, n: int, cx: int, cy: int, x: int | None, y: int) -> object:
    horizontal = ("<wp:align>center</wp:align>" if x is None else f"<wp:posOffset>{x}</wp:posOffset>")
    return parse_xml(
        f'<w:r {nsdecls("w", "wp", "a", "pic", "r")}><w:drawing>'
        f'<wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="{251660000 + n}"'
        f' behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
        f'<wp:simplePos x="0" y="0"/>'
        f'<wp:positionH relativeFrom="column">{horizontal}</wp:positionH>'
        f'<wp:positionV relativeFrom="paragraph"><wp:posOffset>{y}</wp:posOffset></wp:positionV>'
        f'<wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/><wp:wrapNone/>'
        f'<wp:docPr id="{n}" name="Firma {n}" descr="firma"/>'
        f'<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
        f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{n}" name="firma{n}.png"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{r_id}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
        f'</a:graphicData></a:graphic></wp:anchor></w:drawing></w:r>')


def llenar_docx(doc, data: dict, firmas_dir, informe: Informe) -> None:
    for t in [t for t in doc.element.body.iter(qn("w:t")) if FIRMA_RE.search(t.text or "")]:
        run = t.getparent()
        quien, params = leer_marcador(t.text)
        imagen = _resolver(quien, data, firmas_dir, informe)
        if imagen is not None:
            r_id, img = doc.part.get_or_add_image(str(imagen))
            ancho_cm, alto_cm = tamano_de(imagen)
            cx, cy = encajar(img.px_width, img.px_height, round(ancho_cm * EMU_CM),
                             round(alto_cm * EMU_CM))
            x = None if params["x"] == "centro" else round(float(params["x"]) * EMU_CM) - cx // 2

            y = round((float(params.get("hueco", ALTO_CM)) + float(params.get("bajada", BAJADA_CM)))
                      * EMU_CM) - cy
            run.addprevious(_run_con_imagen(r_id, _siguiente_docpr(doc), cx, cy, x, y))
        run.getparent().remove(run)


EMU_PX = 9525
EMU_PT = 12700
PT_CM = 72 / 2.54
PX_CM = 96 / 2.54

PAPELES = {1: (21.59, 27.94), 5: (21.59, 35.56), 9: (21.0, 29.7), 8: (29.7, 42.0)}


def _ancho_px(ws, col: int) -> int:
    for dim in ws.column_dimensions.values():
        if dim.min is not None and dim.min <= col <= (dim.max or dim.min):
            if dim.hidden:
                return 0
            if dim.width:
                return round(dim.width * 7)
            break
    return round((ws.sheet_format.defaultColWidth or 8.43) * 7)


def _alto_pt(ws, fila: int) -> float:
    dim = ws.row_dimensions[fila] if fila in ws.row_dimensions else None
    if dim is not None and dim.hidden:
        return 0.0
    if dim is not None and dim.height:
        return float(dim.height)
    return float(ws.sheet_format.defaultRowHeight or 15)


def escala_impresion(ws, *, desde_a: bool = False) -> float:
    pr = ws.sheet_properties.pageSetUpPr
    ps = ws.page_setup
    if pr is None or not pr.fitToPage:
        return (ps.scale or 100) / 100
    from openpyxl.worksheet.cell_range import CellRange
    ancho, alto = PAPELES.get(int(ps.paperSize or 9), PAPELES[9])
    if ps.orientation == "landscape":
        ancho, alto = alto, ancho
    m = ws.page_margins
    ancho -= ((m.left or 0) + (m.right or 0)) * 2.54
    alto -= ((m.top or 0) + (m.bottom or 0)) * 2.54

    impresion = ws.print_area
    if isinstance(impresion, (list, tuple)):
        impresion = impresion[0] if impresion else None
    area = CellRange(impresion.split(",")[0].split("!")[-1].replace("$", "")
                     if impresion else f"A1:{ws.cell(ws.max_row, ws.max_column).coordinate}"
                     if desde_a else ws.dimensions)
    area_ancho = sum(_ancho_px(ws, c) for c in range(area.min_col, area.max_col + 1)) / PX_CM
    area_alto = sum(_alto_pt(ws, f) for f in range(area.min_row, area.max_row + 1)) / PT_CM
    escalas = [1.0]
    if (ps.fitToWidth if ps.fitToWidth is not None else 1) and area_ancho:
        escalas.append((ps.fitToWidth or 1) * ancho / area_ancho)
    if (ps.fitToHeight if ps.fitToHeight is not None else 1) and area_alto:
        escalas.append((ps.fitToHeight or 1) * alto / area_alto)
    return max(0.1, min(escalas))


def _celda_del_marcador(ws, rango, celda: str | None):
    if celda:
        destino = ws[celda]
        if type(destino).__name__ == "MergedCell" or destino.value not in (None, ""):
            raise ValueError(f"{ws.title}!{celda}: la celda del marcador tiene que estar vacia y no"
                             " dentro de un combinado")
        return destino
    for fila in ws.iter_rows(min_row=rango.min_row, max_row=rango.max_row,
                             min_col=rango.min_col, max_col=rango.max_col):
        for c in fila:
            if type(c).__name__ != "MergedCell" and c.value in (None, ""):
                return c
    raise ValueError(f"{ws.title}!{rango.coord}: no hay celda vacia para el marcador; nombrala en"
                     " `celda`")


def reservar_xlsx(wb, marca: dict) -> None:
    from openpyxl.worksheet.cell_range import CellRange
    ws = wb[marca["hoja"]]
    ajuste = marca.get("ajuste_impresion")
    if ajuste is not None:
        if ajuste != "ancho":
            raise ValueError(f"Ajuste de impresión de firma desconocido: {ajuste!r}")

        from openpyxl.worksheet.properties import PageSetupProperties
        if ws.sheet_properties.pageSetUpPr is None:
            ws.sheet_properties.pageSetUpPr = PageSetupProperties()
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.scale = None
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0

        ws.page_setup.scale = max(10, min(100, math.floor(escala_impresion(ws, desde_a=True) * 90)))
        ws.sheet_properties.pageSetUpPr.fitToPage = False

        from openpyxl.workbook.defined_name import DefinedName
        from openpyxl.utils import quote_sheetname
        nombre = f'_dossier_impresion_firma_{wb.worksheets.index(ws) + 1}'
        destino = f'{quote_sheetname(ws.title)}!$A$1'
        if nombre in wb.defined_names and wb.defined_names[nombre].attr_text != destino:
            raise ValueError('El nombre de impresión de firma ya tiene otro destino')
        wb.defined_names.add(DefinedName(nombre, attr_text=destino, hidden=True))
    rango = CellRange(marca["rango"])
    filas = list(range(rango.min_row, rango.max_row + 1))
    for _ in range(20):

        margen_pt = 1 if ajuste and marca.get('salto_antes') else 0
        falta = (ALTO_CM * PT_CM + margen_pt) / escala_impresion(ws) - sum(_alto_pt(ws, f) for f in filas)
        if falta <= (0 if ajuste else 0.5):
            break
        for fila in filas:
            precision = 0.75 if ajuste else 0.01
            ws.row_dimensions[fila].height = math.ceil((_alto_pt(ws, fila) + falta / len(filas)) / precision) * precision
    if any(_alto_pt(ws, f) > 409 for f in filas):
        raise ValueError(f"{marca['hoja']}!{rango.coord}: harian falta filas de mas de 409 pt"
                         " (el maximo de Excel); el rango necesita mas filas")
    if marca.get("salto_antes"):

        from openpyxl.worksheet.pagebreak import Break
        fila = rango.min_row if marca["salto_antes"] is True else int(marca["salto_antes"])
        if all(b.id != fila - 1 for b in ws.row_breaks.brk):
            ws.row_breaks.append(Break(id=fila - 1))
    geometria = {"rango": rango.coord}
    if marca.get("bajada_cm") is not None:
        geometria["bajada"] = float(marca["bajada_cm"])
    _celda_del_marcador(ws, rango, marca.get("celda")).value = texto_marcador(marca["quien"], **geometria)


def _ancla(medidas_antes: list[int], medidas: list[int], primera: int, offset: int) -> tuple[int, int]:
    i = primera
    for medida in medidas_antes:
        if offset >= 0:
            break
        offset += medida
        i -= 1
    for medida in medidas[:-1]:
        if offset < medida:
            break
        offset -= medida
        i += 1
    return i, max(0, offset)


def llenar_xlsx(wb, data: dict, firmas_dir, informe: Informe) -> list[dict]:
    from io import BytesIO

    from openpyxl.worksheet.cell_range import CellRange
    from PIL import Image

    imagenes = []
    for ws in wb.worksheets:
        escala = None
        for celda in celdas_existentes(ws):
            if not isinstance(celda.value, str) or not FIRMA_RE.search(celda.value):
                continue
            quien, params = leer_marcador(celda.value)
            celda.value = None
            imagen = _resolver(quien, data, firmas_dir, informe)
            if imagen is None:
                continue
            escala = escala or escala_impresion(ws)
            rango = CellRange(params["rango"])
            png = imagen.read_bytes()
            ancho_cm, alto_cm = tamano_de(imagen)
            with Image.open(BytesIO(png)) as im:
                cx, cy = encajar(im.width, im.height, round(ancho_cm / escala * EMU_CM),
                                 round(alto_cm / escala * EMU_CM))
            cols = [_ancho_px(ws, c) * EMU_PX for c in range(rango.min_col, ws.max_column + 2)]
            antes_cols = [_ancho_px(ws, c) * EMU_PX for c in range(rango.min_col - 1, 0, -1)]
            filas = [round(_alto_pt(ws, f) * EMU_PT) for f in range(rango.min_row, rango.max_row + 3)]
            antes_filas = [round(_alto_pt(ws, f) * EMU_PT) for f in range(rango.min_row - 1, 0, -1)]
            ancho_rango = sum(cols[:rango.max_col - rango.min_col + 1])
            alto_rango = sum(filas[:rango.max_row - rango.min_row + 1])

            x = (ancho_rango - cx) // 2
            y = alto_rango - cy + round(float(params.get("bajada", BAJADA_CM)) / escala * EMU_CM)

            if -EMU_PT * 0.5 <= y < 0:
                y = 0
            col, col_off = _ancla(antes_cols, cols, rango.min_col - 1, x)
            fila, fila_off = _ancla(antes_filas, filas, rango.min_row - 1, y)
            imagenes.append({"hoja": ws.title, "png": png, "col": col, "col_off": col_off,
                             "fila": fila, "fila_off": fila_off, "cx": cx, "cy": cy,
                             "nombre": f"Firma {len(imagenes) + 1}"})
    return imagenes
