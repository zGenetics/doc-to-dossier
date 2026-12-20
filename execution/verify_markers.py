"""Verifica la correspondencia de las recetas con sus formatos y campos."""
import argparse
import json
import logging
import os
import re
import sys
import zipfile
from pathlib import Path

import docx
import openpyxl
from lxml import etree
from openpyxl.utils import column_index_from_string
from openpyxl.utils.cell import coordinate_from_string

import _campos
from _docx_casillas import localizar
from _docx_common import (RE_HUECO, cell_paragraphs, control_alias, control_casilla_corresponde,
                          control_tipo, controles,
                          paragraph_text, raw_cells, text_box_text, text_boxes)
from _fill_common import CASILLA_RE
from _templates import RE_MARCADOR
from _xlsx_bloques import RE_RELLENO_ADMITIDO, _espec, es_merged_no_ancla
from _xlsx_parche import _partes_de_hojas, controles_de_hoja

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


BLANCOS = {None, "theme0", "FFFFFFFF", "00FFFFFF", "idx1", "idx9", "idx64"}


def fill_of(cell) -> str | None:
    f = cell.fill
    if not f or f.patternType is None:
        return None
    fg = f.fgColor
    try:
        rgb = fg.rgb
        if isinstance(rgb, str) and rgb != "00000000":
            return rgb
    except Exception:
        pass
    if fg.type == "theme":
        return "theme%s" % fg.theme
    if fg.type == "indexed":
        return "idx%s" % fg.indexed
    return None


def has_border(cell) -> bool:
    b = cell.border
    return any(getattr(b, side) and getattr(b, side).style
               for side in ("top", "bottom", "left", "right"))


def _tokens(text: str) -> list[str]:
    text = re.sub(r"\{\{[^}]*\}\}", " ", text)
    if text.lstrip().startswith("="):
        return []

    text = re.sub(r"\b(?:dd|DD)\s*/\s*(?:mm|MM)\s*/\s*(?:yyyy|YYYY|aaaa|AAAA)\b", " ", text)

    text = re.sub(r"-\s*Seleccione[^-]*-", " ", text, flags=re.IGNORECASE)
    for ch in ("_", "…", ".", "	", "-"):
        text = text.replace(ch, " ")
    return [w for w in text.split() if any(c.isalnum() for c in w)]


def _conserva(viejo: str, nuevo: str) -> bool:
    restantes = _tokens(viejo)
    if not restantes:
        return True
    pendientes = list(restantes)
    for palabra in _tokens(nuevo):
        if pendientes and palabra == pendientes[0]:
            pendientes.pop(0)
    return not pendientes


def _pisa(viejo: str, marca: dict) -> str | None:
    if "reemplaza" in marca:
        if viejo.strip() != marca["reemplaza"].strip():
            return "la marca reemplaza %r y el destino tiene %r" % (marca["reemplaza"][:40],
                                                                    viejo.strip()[:40])
        return None
    if not _conserva(viejo, marca["texto"]):
        return "el destino tenia %r y el marcador no lo conserva" % viejo.strip()[:50]
    return None


def rutas_de(marca: dict) -> list[str]:
    if marca.get("tipo") == "casilla":
        cuerpos = [marca.get("campo") or ""]
    elif marca.get("tipo") in ("firma", "firma_celda", "firma_xlsx"):

        cuerpos = [marca.get("quien") or ""]
    elif marca.get("tipo") == "bloque_xlsx":
        cuerpos = ["%s[].%s" % (marca.get("lista"), _espec(columna)[0])
                   for columna in (marca.get("columnas") or {}).values()]
    else:
        textos = [marca.get("texto") or ""] + [h for h in (marca.get("huecos") or []) if h]
        cuerpos = [c for t in textos for c in RE_MARCADOR.findall(t)]

        cuerpos = [c[2:].split("=", 1)[0] if c.startswith("x:") else c for c in cuerpos]
    vistas: list[str] = []
    for cuerpo in cuerpos:
        for ruta in cuerpo.split("|"):
            ruta = ruta.strip()
            ruta = ruta[3:] if ruta.startswith("pn:") else ruta
            if ruta and ruta not in vistas:
                vistas.append(ruta)
    return vistas


def check_campos(recipe: dict, catalogo: dict, donde) -> list[dict]:
    hallazgos = []
    for marca in recipe["marcas"]:
        for ruta in rutas_de(marca):
            if not _campos.conocida(ruta, catalogo):
                hallazgos.append({"coord": donde(marca), "texto": ruta,
                                  "problema": "CAMPO_DESCONOCIDO",
                                  "detalle": _campos.explicar(ruta, catalogo)})
    return hallazgos


def _donde(marca: dict) -> str:
    if marca.get("coord"):
        return "%s!%s" % (marca.get("hoja"), marca["coord"])
    if marca.get("tipo") == "firma_xlsx":
        return "%s!%s" % (marca.get("hoja"), marca.get("rango"))
    if marca.get("tipo") == "bloque_xlsx":
        cols = "".join(sorted(marca.get("columnas") or {}))
        return "%s!%s%s:+%s" % (marca.get("hoja"), cols[:1], marca.get("fila_inicial"),
                                marca.get("capacidad"))
    if marca.get("tipo") == "casilla":
        o = (marca.get("opciones") or [{}])[0]
        return "t%s/f%s/c%s" % (o.get("tabla"), o.get("fila"), o.get("col"))
    if marca.get("indice") is not None:
        return "%s[%s]" % ({"cuadro_texto": "txbx", "control": "sdt"}.get(marca.get("tipo"), "p"),
                           marca["indice"])
    return "t%s/f%s/c%s" % (marca.get("tabla"), marca.get("fila"), marca.get("col"))


def check_xlsx(recipe: dict, path: Path) -> list[dict]:
    wb = openpyxl.load_workbook(path)
    hallazgos: list[dict] = []

    def add(marca, tipo, detalle, coord=None, texto=None):
        hallazgos.append({"coord": coord or marca.get("coord") or _donde(marca),
                          "hoja": marca["hoja"],
                          "texto": texto if texto is not None else marca.get("texto"),
                          "problema": tipo, "detalle": detalle})

    for marca in recipe["marcas"]:
        if marca["hoja"] not in wb.sheetnames:
            add(marca, "HOJA_INEXISTENTE", "la plantilla no tiene esa hoja")
            continue
        ws = wb[marca["hoja"]]
        if marca.get("tipo") == "control_xlsx":
            hallazgos.extend(check_control_xlsx(path, marca))
            continue
        if marca.get("tipo") == "bloque_xlsx":
            hallazgos.extend(check_bloque(ws, marca))
            continue
        if marca.get("tipo") == "firma_xlsx":
            hallazgos.extend(check_firma_xlsx(ws, marca))
            continue
        col, row = coordinate_from_string(marca["coord"])
        ci = column_index_from_string(col)
        cell = ws.cell(row=row, column=ci)

        for rng in ws.merged_cells.ranges:
            if rng.min_row <= row <= rng.max_row and rng.min_col <= ci <= rng.max_col:
                if not (rng.min_row == row and rng.min_col == ci):
                    add(marca, "MERGE_INTERIOR",
                        "cae dentro de %s, cuya ancla es %s" % (rng.coord, rng.coord.split(":")[0]))
                break

        viejo = "" if cell.value in (None, "") else str(cell.value)
        detalle = _pisa(viejo, marca)
        if detalle:
            add(marca, "PISA_TEXTO", detalle)

        relleno = fill_of(cell)
        if relleno not in BLANCOS:

            for j in range(ci - 1, 0, -1):
                izq = ws.cell(row=row, column=j)
                if izq.value in (None, ""):
                    continue
                rango_izq = next((r for r in ws.merged_cells.ranges
                                  if r.min_row <= row <= r.max_row and r.min_col == j), None)

                caja_propia = (rango_izq is not None and rango_izq.max_col < ci
                               and has_border(cell))

                caja_propia = caja_propia or "___" in viejo
                if fill_of(izq) == relleno and not caja_propia:
                    add(marca, "CAJA_ETIQUETA",
                        "comparte el relleno %s con la etiqueta %r de %s" % (
                            relleno, str(izq.value)[:30], izq.coordinate))
                break

        if not has_border(cell) and relleno is None:
            con_borde = [ws.cell(row=row, column=j) for j in range(1, ci)]
            con_borde = [c for c in con_borde if has_border(c)]
            if con_borde:
                add(marca, "FUERA_FORMULARIO",
                    "sin borde ni relleno; el formulario de la fila acaba en %s"
                    % con_borde[-1].coordinate)
    return hallazgos


def check_control_xlsx(path: Path, marca: dict) -> list[dict]:
    with zipfile.ZipFile(path) as z:
        contenido = {n: z.read(n) for n in z.namelist()}
        parte = _partes_de_hojas(z)[marca["hoja"]]
    control = controles_de_hoja(contenido, parte).get(marca["control"])
    donde = "%s!%s" % (marca["hoja"], marca["control"])

    def hallazgo(detalle):
        return [{"coord": donde, "hoja": marca["hoja"], "texto": "seleccion %s" % marca.get("seleccion"),
                 "problema": "CONTROL_AUSENTE", "detalle": detalle}]

    if control is None:
        return hallazgo("la hoja no tiene un control con ese nombre")
    if marca.get('campo'):
        if control['tipo'] != 'CheckBox':
            return hallazgo('el control dinámico no es una casilla')
        return []
    if control["tipo"] != "Drop":
        return hallazgo("el control es %s, no una lista desplegable" % control["tipo"])
    rango = etree.fromstring(contenido[control["ctrlprop"]]).get("fmlaRange") or ""
    m = re.search(r"\$?[A-Z]+\$?(\d+):\$?[A-Z]+\$?(\d+)$", rango)
    if m and marca.get("seleccion", 0) > int(m.group(2)) - int(m.group(1)) + 1:
        return hallazgo("la lista %s no tiene %s opciones" % (rango, marca["seleccion"]))
    return []


def check_bloque(ws, marca: dict) -> list[dict]:
    hallazgos = []
    fila0 = int(marca["fila_inicial"])
    for col, columna in (marca.get("columnas") or {}).items():
        campo, solo = _espec(columna)
        texto = "{{%s[].%s%s}}" % (marca["lista"], campo, f":{solo}" if solo else "")
        for i in range(int(marca["capacidad"])):
            coord = f"{col}{fila0 + i * marca.get('paso', 1)}"
            cell = ws[coord]
            base = {"coord": f"{ws.title}!{coord}", "hoja": ws.title, "texto": texto}
            if es_merged_no_ancla(cell):
                rng = next((r.coord for r in ws.merged_cells.ranges
                            if r.min_row <= cell.row <= r.max_row
                            and r.min_col <= cell.column <= r.max_col), "?")
                hallazgos.append({**base, "problema": "MERGE_INTERIOR",
                                  "detalle": "cae dentro de %s" % rng})
                continue
            viejo = "" if cell.value in (None, "") else str(cell.value)
            if i == 0:
                if not _conserva(viejo, f"{viejo} {texto}"):
                    hallazgos.append({**base, "problema": "PISA_TEXTO",
                                      "detalle": "la celda tenia %r" % viejo[:40]})
            elif viejo and not RE_RELLENO_ADMITIDO.match(viejo):
                hallazgos.append({**base, "problema": "BLOQUE_OCUPADO",
                                  "detalle": "la fila %d del bloque ya tiene %r"
                                  % (i + 1, viejo[:40])})
    return hallazgos


def check_firma_xlsx(ws, marca: dict) -> list[dict]:
    from openpyxl.worksheet.cell_range import CellRange
    rango = CellRange(marca["rango"])
    base = {"coord": "%s!%s" % (ws.title, rango.coord), "hoja": ws.title,
            "texto": "firma %s" % marca.get("quien"), "problema": "FIRMA_FUERA"}
    hallazgos = []
    for fila in ws.iter_rows(min_row=rango.min_row, max_row=rango.max_row,
                             min_col=rango.min_col, max_col=rango.max_col):
        for celda in fila:

            if (celda.value not in (None, "") and type(celda).__name__ != "MergedCell"
                    and not re.fullmatch(r"(?i)\s*(firma\s*:?\s*)?[\s_.…-]+", str(celda.value))):
                hallazgos.append({**base, "detalle": "%s tiene %r y la firma la taparia"
                                  % (celda.coordinate, str(celda.value)[:40])})
    if marca.get("celda"):
        destino = ws[marca["celda"]]
        if es_merged_no_ancla(destino) or destino.value not in (None, ""):
            hallazgos.append({**base, "detalle": "la celda del marcador %s no esta libre" % marca["celda"]})
    else:
        libres = [c for f in ws.iter_rows(min_row=rango.min_row, max_row=rango.max_row,
                                          min_col=rango.min_col, max_col=rango.max_col)
                  for c in f if type(c).__name__ != "MergedCell" and c.value in (None, "")]
        if not libres:
            hallazgos.append({**base, "detalle": "no hay celda vacia para el marcador: nombrala en `celda`"})
    return hallazgos


def check_firma_docx(doc, marca: dict) -> list[dict]:
    from _firmas import ANCHO_CM
    donde = "p[%s]" % marca.get("indice")
    base = {"coord": donde, "texto": "firma %s" % marca.get("quien")}
    if not 0 <= marca["indice"] < len(doc.paragraphs):
        return [{**base, "problema": "FUERA_DE_RANGO", "detalle": "no hay parrafo con ese indice"}]
    sec = doc.sections[0]
    izquierda = -sec.left_margin.cm
    derecha = sec.page_width.cm - sec.left_margin.cm
    if "x_cm" not in marca:
        return []
    x = float(marca["x_cm"])
    if x - ANCHO_CM / 2 < izquierda or x + ANCHO_CM / 2 > derecha:
        return [{**base, "problema": "FIRMA_FUERA",
                 "detalle": "centrada en %.2f cm, con %.1f cm de ancho, se sale de la hoja"
                 " (%.2f a %.2f cm)" % (x, ANCHO_CM, izquierda, derecha)}]
    return []


def check_docx(recipe: dict, path: Path) -> list[dict]:
    doc = docx.Document(str(path))
    hallazgos: list[dict] = []

    def add(marca, tipo, detalle, donde):
        texto = marca.get("texto")
        if texto is None:
            texto = ("casilla %s" % marca.get("campo") if marca.get("campo")
                     else "casilla estatica" if marca.get("tipo") == "casilla"
                     else " / ".join(h for h in (marca.get("huecos") or []) if h))
        hallazgos.append({"coord": donde, "texto": texto,
                          "problema": tipo, "detalle": detalle})

    cuadros = {i: (c, f) for i, c, f in text_boxes(doc.element.body)}
    sdts = controles(doc.element.body)
    formas_usadas: dict = {}
    for marca in recipe["marcas"]:
        tipo = marca["tipo"]
        if tipo == "casilla":
            for opcion in marca.get("opciones", []):
                donde = "t%s/f%s/c%s/forma%s" % (opcion.get("tabla"), opcion.get("fila"),
                                                 opcion.get("col"), opcion.get("forma", 0))
                try:
                    ac = localizar(doc, opcion)
                except (IndexError, KeyError) as exc:
                    add(marca, "CASILLA_AUSENTE", "%s: %s" % (type(exc).__name__, exc), donde)
                    continue
                except ValueError as exc:
                    problema = ("CASILLA_CONTEXTO" if "no contiene" in str(exc)
                                else "CASILLA_AUSENTE")
                    add(marca, problema, str(exc), donde)
                    continue
                if ac in formas_usadas:
                    add(marca, "CASILLA_DUPLICADA",
                        "la misma forma ya la usa %s" % formas_usadas[ac], donde)
                formas_usadas[ac] = "%s=%s" % (marca.get("campo", ""), opcion.get("valor", ""))
            continue
        if tipo == "firma":
            hallazgos.extend(check_firma_docx(doc, marca))
            continue
        if tipo == "firma_celda":
            donde = "t%s/f%s/c%s/p%s" % (marca.get("tabla"), marca.get("fila"), marca.get("col"),
                                         marca.get("parrafo", 0))
            try:
                tc = raw_cells(doc.tables[marca["tabla"]], marca["fila"])[marca["col"]]
                cell_paragraphs(tc)[marca.get("parrafo", 0)]
            except (IndexError, KeyError) as exc:
                hallazgos.append({"coord": donde, "texto": "firma %s" % marca.get("quien"),
                                  "problema": "FUERA_DE_RANGO", "detalle": "%s: %s" % (type(exc).__name__, exc)})
            continue
        if tipo in ("control", "control_casilla"):
            donde = "sdt[%d]" % marca["indice"]
            if not 0 <= marca["indice"] < len(sdts):
                add(marca, "FUERA_DE_RANGO", "no hay control de contenido con ese indice", donde)
            elif tipo == "control_casilla":
                if (not control_casilla_corresponde(sdts[marca["indice"]], marca["etiqueta"])
                        or not CASILLA_RE.fullmatch(marca["texto"])):
                    add(marca, "CONTROL_DISTINTO", "no coincide la casilla o su marcador", donde)
            elif control_tipo(sdts[marca["indice"]]) == "casilla":
                add(marca, "CONTROL_DISTINTO", "el control es una casilla, no lleva texto", donde)
            elif (marca.get("alias") is not None
                  and control_alias(sdts[marca["indice"]]) != marca["alias"]):
                add(marca, "CONTROL_DISTINTO", "el control se llama %r"
                    % control_alias(sdts[marca["indice"]]), donde)
            continue
        if tipo == "cuadro_parrafo_texto":
            donde = "txbx[%s]/p[%s]" % (marca["indice"], marca["parrafo"])
            try:
                choice, fallback = cuadros[marca["indice"]]
                viejo = paragraph_text(choice.findall(docx.oxml.ns.qn("w:p"))[marca["parrafo"]])
                if marca.get("esperado") is not None and viejo != marca["esperado"]:
                    add(marca, "CONTEXTO_DISTINTO", "el cuadro no coincide con la receta", donde)
                detalle = _pisa(viejo, marca)
                if detalle:
                    add(marca, "PISA_TEXTO", detalle, donde)
            except (IndexError, KeyError) as exc:
                add(marca, "FUERA_DE_RANGO", str(exc), donde)
            continue
        if tipo == "cuadro_texto":
            donde = "txbx[%d]" % marca["indice"]
            if marca["indice"] not in cuadros:
                add(marca, "FUERA_DE_RANGO", "no hay cuadro de texto con ese indice", donde)
                continue
            choice, fallback = cuadros[marca["indice"]]
            texto = text_box_text(choice).strip()
            copia = text_box_text(fallback).strip() if fallback is not None else None
            if marca["texto"] not in texto:
                add(marca, "MARCADOR_AUSENTE", "el cuadro dice %r" % texto[:50], donde)
            elif copia != texto:
                add(marca, "FALLBACK_DISTINTO", "la copia Fallback dice %r"
                    % (copia[:50] if copia is not None else None), donde)
            continue
        try:
            if tipo == "parrafo":
                viejo = doc.paragraphs[marca["indice"]].text
                donde = "p[%d]" % marca["indice"]
            elif tipo == "parrafo_texto":
                viejo = doc.paragraphs[marca["indice"]].text
                donde = "p[%d]" % marca["indice"]
                if marca.get("huecos") is not None:

                    n = len(re.findall(marca.get("patron_hueco", RE_HUECO), viejo))
                    if n != len(marca["huecos"]):
                        add(marca, "HUECOS_DISTINTOS",
                            "el parrafo tiene %d hueco(s) y la marca trae %d"
                            % (n, len(marca["huecos"])), donde)
                    continue
            else:
                tc = raw_cells(doc.tables[marca["tabla"]], marca["fila"])[marca["col"]]
                paras = cell_paragraphs(tc)
                if tc.getparent().tag == docx.oxml.ns.qn("w:sdtContent"):
                    add(marca, "CONTROL_DISTINTO", "la celda es un control de contenido: va una"
                        " marca control, que quita el aviso de Word",
                        "t%d/f%d/c%d" % (marca["tabla"], marca["fila"], marca["col"]))
                    continue
                if tipo == "celda_parrafo":
                    viejo = paragraph_text(paras[marca["parrafo"]])
                else:
                    viejo = " ".join(paragraph_text(p) for p in paras)
                donde = "t%d/f%d/c%d" % (marca["tabla"], marca["fila"], marca["col"])
        except (IndexError, KeyError) as exc:
            add(marca, "FUERA_DE_RANGO", "%s: %s" % (type(exc).__name__, exc), "?")
            continue
        detalle = _pisa(viejo, marca)
        if detalle:
            add(marca, "PISA_TEXTO", detalle, donde)
    return hallazgos


def run(args: argparse.Namespace) -> dict:
    catalogo = _campos.cargar(args.campos)
    root = Path(args.recipe)
    files = sorted(root.rglob("*.json")) if root.is_dir() else [root]
    if not files:
        raise FileNotFoundError(f"No se encontro ninguna receta en {root}")
    plantillas, total = [], 0
    for f in files:
        recipe = json.loads(f.read_text(encoding="utf-8"))
        if not recipe.get("marcas"):
            continue
        if recipe.get("marcado") == "manual":

            tpl = (Path(args.templates_root) / recipe["aseguradora"] / "con_marcadores"
                   / recipe.get("salida", recipe["template"]))
        else:
            tpl = Path(args.templates_root) / recipe["aseguradora"] / "original" / recipe["template"]
        if not tpl.is_file():
            log.warning("No existe la plantilla %s, se omite", tpl)
            continue
        checker = check_xlsx if tpl.suffix.lower() in (".xlsx", ".xlsm") else check_docx
        hallazgos = check_campos(recipe, catalogo, _donde) + checker(recipe, tpl)
        total += len(hallazgos)
        plantillas.append({"aseguradora": recipe["aseguradora"], "template": recipe["template"],
                           "marcas": len(recipe["marcas"]), "hallazgos": hallazgos})
        for h in hallazgos:
            log.warning("%s / %s %s: %s - %s", recipe["aseguradora"], recipe["template"],
                        h["coord"], h["problema"], h["detalle"])
    return {"ok": total == 0, "recetas": len(plantillas), "hallazgos": total,
            "plantillas": plantillas}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--recipe", default="execution/marcadores",
                   help="Receta .json, o carpeta con varias (se recorre recursivamente)")
    p.add_argument("--templates-root", default="plantillas",
                   help="Raiz de las carpetas por aseguradora (default: plantillas)")
    p.add_argument("--campos", default=str(_campos.RUTA_DEFAULT),
                   help="Catalogo de campos canonicos (default: execution/schemas/campos.json)")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception:
        log.exception("Fallo verify_markers")
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
