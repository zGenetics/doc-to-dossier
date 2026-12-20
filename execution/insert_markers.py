"""Extrae una receta de marcadores de un formato local o la aplica a su original."""
import argparse
import json
import logging
import os
import shutil
import sys
from copy import copy
from pathlib import Path

import docx
import openpyxl
from docx.shared import Cm, Pt
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.cell_range import CellRange
from docx.oxml.ns import qn

from _docx_casillas import formas_de_celda, leer_marca, localizar, marcar
from _docx_paginacion import ajustar_tabla_al_ancho
from _docx_common import (RE_HUECO, cell_paragraphs, control_alias, control_texto, controles,
                          marcar_control_casilla,
                          escribir_en_control, paragraph_font_pt, paragraph_text, raw_cells,
                          set_paragraph_runs_text, set_paragraph_text, text_box_text,
                          text_boxes, limpiar_respuesta)
from _fill_common import CASILLA_RE, LIST_MARKER_RE, MARKER_RE, celdas_existentes
from _firmas import FIRMA_RE, es_hueco_docx, leer_marcador, reservar_docx, reservar_xlsx
from _templates import anotar_huella, huella_receta, sha256_archivo
from _xlsx_bloques import bloques_del_libro, definir_bloque
from _xlsx_parche import cambios_entre, guardar_parcheando

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

HERE = Path(__file__).parent


def has_marker(text: str) -> bool:
    return bool(MARKER_RE.search(text) or LIST_MARKER_RE.search(text) or CASILLA_RE.search(text))


def apply_docx(doc, marcas: list[dict]) -> int:
    firmas: dict[int, list[dict]] = {}
    celdas: dict[tuple, list[dict]] = {}
    for marca in marcas:
        tipo = marca["tipo"]
        if tipo == "firma":

            firmas.setdefault(marca["indice"], []).append(marca)
        elif tipo == "firma_celda":

            celdas.setdefault((marca["tabla"], marca["fila"], marca["col"], marca.get("parrafo", 0)),
                              []).append(marca)
        elif tipo == "parrafo":
            set_paragraph_text(doc.paragraphs[marca["indice"]]._p, marca["texto"],
                               marca.get("fuente_pt"))
        elif tipo == "parrafo_texto":
            if marca.get("limpiar_lineas"):
                limpiar_respuesta(doc.paragraphs[marca["indice"]]._p)
            if marca.get("sin_numeracion"):
                props = doc.paragraphs[marca["indice"]]._p.get_or_add_pPr()
                for item in list(props):
                    if item.tag == qn('w:numPr'):
                        props.remove(item)
            if marca.get('tabuladores_centrados_cm') is not None:
                from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
                from docx.shared import Cm
                posiciones = marca['tabuladores_centrados_cm']
                if (not isinstance(posiciones, list) or not posiciones
                        or any(isinstance(x, bool) or not isinstance(x, (int, float)) or x <= 0 for x in posiciones)
                        or posiciones != sorted(set(posiciones))):
                    raise ValueError('Tabuladores centrados inválidos')
                fmt = doc.paragraphs[marca['indice']].paragraph_format
                fmt.left_indent = Cm(0);fmt.first_line_indent = Cm(0)
                fmt.alignment = WD_ALIGN_PARAGRAPH.LEFT
                fmt.tab_stops.clear_all()
                for x in posiciones:
                    fmt.tab_stops.add_tab_stop(Cm(x), WD_TAB_ALIGNMENT.CENTER)

            set_paragraph_runs_text(doc.paragraphs[marca["indice"]]._p,
                                    texto=marca.get("texto"), huecos=marca.get("huecos"),
                                    font_pt=marca.get("fuente_pt"),
                                    patron_hueco=marca.get("patron_hueco", RE_HUECO))
        elif tipo == "celda":
            tc = raw_cells(doc.tables[marca["tabla"]], marca["fila"])[marca["col"]]
            paras = cell_paragraphs(tc)
            set_paragraph_text(paras[0], marca["texto"], marca.get("fuente_pt"))
            for extra in paras[1:]:
                extra.getparent().remove(extra)
        elif tipo == "celda_parrafo":
            tc = raw_cells(doc.tables[marca["tabla"]], marca["fila"])[marca["col"]]
            set_paragraph_text(cell_paragraphs(tc)[marca["parrafo"]], marca["texto"],
                               marca.get("fuente_pt"))
        elif tipo == "casilla":

            for opcion in marca["opciones"]:
                marcar(localizar(doc, opcion), marca.get("campo", ""), opcion.get("valor", ""))
        elif tipo == "control_casilla":
            sdt = controles(doc.element.body)[marca["indice"]]
            if not CASILLA_RE.fullmatch(marca["texto"]):
                raise ValueError("El control de casilla requiere un marcador {{x:...}}")
            marcar_control_casilla(sdt, marca["texto"], marca["etiqueta"])
        elif tipo == "control":

            sdt = controles(doc.element.body)[marca["indice"]]
            if marca.get("alias") is not None and control_alias(sdt) != marca["alias"]:
                raise ValueError(f"Control {marca['indice']}: se esperaba el alias "
                                 f"{marca['alias']!r} y es {control_alias(sdt)!r}")
            escribir_en_control(sdt, marca["texto"], marca.get("fuente_pt"))
        elif tipo == "cuadro_parrafo_texto":
            cuadros = {i: (c, f) for i, c, f in text_boxes(doc.element.body)}
            choice, fallback = cuadros[marca["indice"]]
            for caja in (choice, fallback):
                if caja is None:
                    continue
                p = caja.findall(qn("w:p"))[marca["parrafo"]]
                if marca.get("esperado") is not None and paragraph_text(p) != marca["esperado"]:
                    raise ValueError("El texto del cuadro no coincide con el original de la receta")
                set_paragraph_runs_text(p, texto=marca.get("texto"), huecos=marca.get("huecos"), font_pt=marca.get("fuente_pt"))
        elif tipo == "cuadro_texto":
            raise ValueError("Una marca cuadro_texto solo existe en recetas de marcado manual "
                             "(\"marcado\": \"manual\"): el cuadro se crea en Word, no aqui")
        else:
            raise ValueError(f"Tipo de marca no valido para .docx: {tipo}")
    parrafos = doc.paragraphs
    for indice in sorted(firmas, reverse=True):
        reservar_docx(parrafos[indice]._p, firmas[indice])
    linea = {clave: cell_paragraphs(raw_cells(doc.tables[clave[0]], clave[1])[clave[2]])[clave[3]]
             for clave in celdas}
    for clave, del_parrafo in celdas.items():
        reservar_docx(linea[clave], del_parrafo)
    return len(marcas)


def apply_xlsx(wb, marcas: list[dict]) -> int:
    n = 0
    for marca in marcas:
        if marca["tipo"] == "control_xlsx":
            if marca.get('campo'):
                from _xlsx_controles import definir_control
                definir_control(wb, marca)

            n += 1
            continue
        if marca["tipo"] == "firma_xlsx":

            reservar_xlsx(wb, marca)
            n += 1
            continue
        if marca["tipo"] == "bloque_xlsx":

            n += definir_bloque(wb, marca)
            continue
        if marca["tipo"] != "celda_xlsx":
            raise ValueError(f"Tipo de marca no valido para .xlsx: {marca['tipo']}")
        if LIST_MARKER_RE.search(marca["texto"] or ""):
            raise ValueError(f"{marca['hoja']}!{marca['coord']}: un marcador de lista va en"
                             " una marca bloque_xlsx, no en celda_xlsx (saldria crudo)")
        cell = wb[marca["hoja"]][marca["coord"]]
        cell.value = marca["texto"]
        ajuste = marca.get("ajuste")
        if ajuste == "reducir":

            alineacion = copy(cell.alignment)
            alineacion.shrink_to_fit, alineacion.wrap_text = True, False
            cell.alignment = alineacion
        elif ajuste == "envolver":

            lineas = marca.get("lineas", 2)
            if isinstance(lineas, bool) or not isinstance(lineas, int) or not 2 <= lineas <= 6:
                raise ValueError(f"{marca['hoja']}!{marca['coord']}: `lineas` debe ser un entero"
                                 f" entre 2 y 6, no {lineas!r}")
            alineacion = copy(cell.alignment)
            alineacion.wrap_text, alineacion.shrink_to_fit = True, False
            if alineacion.vertical is None:
                alineacion.vertical = "center"
            cell.alignment = alineacion
            hoja = wb[marca["hoja"]]
            base = (hoja.row_dimensions[cell.row].height if cell.row in hoja.row_dimensions else None)                 or hoja.sheet_format.defaultRowHeight or 15
            hoja.row_dimensions[cell.row].height = round(base * lineas, 2)
        elif ajuste is not None:
            raise ValueError(f"{marca['hoja']}!{marca['coord']}: ajuste desconocido {ajuste!r}"
                             " (conocidos: 'reducir', 'envolver')")
        fuente_pt = marca.get("fuente_pt")
        if fuente_pt is not None:

            if not isinstance(fuente_pt, (int, float)) or not 4 <= fuente_pt <= 72:
                raise ValueError(f"{marca['hoja']}!{marca['coord']}: fuente_pt {fuente_pt!r}"
                                 " debe ser un numero entre 4 y 72")
            fuente = copy(cell.font)
            fuente.sz = fuente_pt
            cell.font = fuente
        n += 1
    return n


def controles_de_receta(marcas: list[dict]) -> dict:
    salida = {}
    for marca in marcas:
        if marca["tipo"] != "control_xlsx":
            continue
        sel = 0 if marca.get('campo') else marca["seleccion"]
        if not isinstance(sel, int) or isinstance(sel, bool) or sel < 0:
            raise ValueError(f"{marca['hoja']}!{marca['control']}: seleccion {sel!r} debe ser un"
                             " entero >= 0 (0 = ninguna)")
        salida[(marca["hoja"], marca["control"])] = sel
    return salida


def apply_recipe(recipe: dict, templates_root: Path, receta: str | None = None) -> dict:
    aseg, name = recipe["aseguradora"], recipe["template"]

    src = templates_root / aseg / "original" / name
    dst = templates_root / aseg / "con_marcadores" / recipe.get("salida", name)
    if recipe.get("marcado") == "manual":

        if not dst.is_file():
            raise FileNotFoundError(f"Receta manual sin plantilla marcada: {dst}")
        log.info("%s es de marcado manual, no se regenera (%d marcas)", dst, len(recipe["marcas"]))
        anotar_huella(dst.parent, dst.name, {"receta": receta, "manual": True,
                                             "receta_sha256": huella_receta(recipe),
                                             "marcas": len(recipe["marcas"])})
        return {"template": dst.as_posix(), "origen": name, "marcas": len(recipe["marcas"]),
                "manual": True}
    if not src.is_file():
        raise FileNotFoundError(f"No existe la plantilla original: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    if dst.suffix in (".xlsx", ".xlsm"):

        original = openpyxl.load_workbook(src)
        wb = openpyxl.load_workbook(src)
        if recipe.get('presentacion_xlsx'):
            from _xlsx_presentacion import aplicar
            aplicar(wb, recipe['presentacion_xlsx'])
        if recipe.get('anexos_condicionales'):
            from _xlsx_presentacion import definir_anexos
            definir_anexos(wb, recipe['anexos_condicionales'])
        n = apply_xlsx(wb, recipe["marcas"])
        cambios = cambios_entre(original, wb)
        cambios["controles"] = controles_de_receta(recipe["marcas"])
        guardar_parcheando(src, dst, cambios)
    else:
        doc = docx.Document(str(dst))
        if ajustes := recipe.get("cuadros_espacio_despues_pt"):
            cuadros = {i: (choice, fallback) for i, choice, fallback in text_boxes(doc.element.body)}
            for indice, espacio in ajustes.items():
                if espacio < 0:
                    raise ValueError(f"Espacio negativo en el cuadro {indice}")
                for cuadro in cuadros[int(indice)]:
                    if cuadro is not None:
                        for parrafo in cuadro.findall(qn("w:p")):
                            parrafo.get_or_add_pPr().get_or_add_spacing().after = Pt(espacio)
        for indice, margenes in recipe.get("margenes_verticales_docx_cm", {}).items():
            seccion = doc.sections[int(indice)]
            superior, inferior = Cm(margenes["superior"]), Cm(margenes["inferior"])
            if min(superior, inferior) < 0 or superior + inferior >= seccion.page_height:
                raise ValueError(f"Márgenes verticales inválidos para la sección {indice}")
            seccion.top_margin, seccion.bottom_margin = superior, inferior
        for indice in recipe.get("parrafos_vacios_compactos", []):
            parrafo = doc.paragraphs[indice]
            if parrafo.text.strip() or parrafo._p.xpath(
                ".//w:drawing | .//w:pict | .//w:object | .//w:fldChar | .//w:sectPr | .//w:br | .//w:pageBreakBefore"
            ):
                raise ValueError(f"El párrafo {indice} ya no es un espacio vacío")
            formato = parrafo.paragraph_format
            formato.space_before = formato.space_after = Pt(0)
            formato.line_spacing = Pt(1)
        for indice in recipe.get('tablas_con_contexto_anterior', []):
            if not isinstance(indice, int) or not 0 <= indice < len(doc.tables):
                raise ValueError('Tabla con contexto fuera de la plantilla')
            previo = doc.tables[indice]._tbl.getprevious()
            while previo is not None and previo.tag == qn('w:p'):
                previo.get_or_add_pPr().get_or_add_keepNext()
                if paragraph_text(previo).strip():
                    break
                previo = previo.getprevious()
        for indice in recipe.get("rayas_respuesta_vacias", []):
            if not isinstance(indice, int) or not 0 <= indice < len(doc.paragraphs):
                raise ValueError("Párrafo de rayas fuera de la plantilla")
            if paragraph_text(doc.paragraphs[indice]._p).strip():
                raise ValueError("El párrafo de rayas ya no está vacío; revisar la versión")
            limpiar_respuesta(doc.paragraphs[indice]._p)

        for indice in recipe.get("tablas_al_ancho", []):
            seccion = doc.sections[0]
            disponible = (seccion.page_width - seccion.left_margin - seccion.right_margin) // 635
            ajustar_tabla_al_ancho(doc.tables[indice]._tbl, int(disponible))
        for indice in recipe.get("parrafos_enteros", []):
            if not isinstance(indice, int) or not 0 <= indice < len(doc.paragraphs):
                raise ValueError("Párrafo entero fuera de la plantilla")
            doc.paragraphs[indice].paragraph_format.keep_together = True
        for desde, hasta in recipe.get("parrafos_juntos", []):
            if not 0 <= desde <= hasta < len(doc.paragraphs):
                raise ValueError("Bloque de párrafos fuera de la plantilla")

            for indice in range(desde, hasta):
                doc.paragraphs[indice].paragraph_format.keep_with_next = True
        n = apply_docx(doc, recipe["marcas"])
        doc.save(str(dst))

    anotar_huella(dst.parent, dst.name, {"receta": receta, "original": src.name,
                                         "original_sha256": sha256_archivo(src),
                                         "receta_sha256": huella_receta(recipe), "marcas": n})
    log.info("Regenerada %s (%d marcas)", dst, n)
    return {"template": dst.as_posix(), "origen": src.name, "marcas": n}


def extract_docx(path: Path) -> list[dict]:
    doc = docx.Document(str(path))
    marcas = []
    huecos = 0
    for i, para in enumerate(doc.paragraphs):
        if es_hueco_docx(para._p):

            huecos += 1
            for t in para._p.iter(qn("w:t")):
                quien, geo = leer_marcador(t.text)
                marca = {"tipo": "firma", "indice": i + 1 - huecos, "quien": quien,
                         **({"x_cm": float(geo["x"])} if geo.get("x", "centro") != "centro" else {})}
                if "bajada" in geo:
                    marca["bajada_cm"] = float(geo["bajada"])
                marcas.append(marca)
            continue
        i -= huecos
        if has_marker(para.text):
            marcas.append({"tipo": "parrafo", "indice": i, "texto": para.text,
                           "fuente_pt": paragraph_font_pt(para._p)})
    for t_i, table in enumerate(doc.tables):
        for r_i in range(len(table._tbl.findall(docx.oxml.ns.qn("w:tr")))):
            for c_i, tc in enumerate(raw_cells(table, r_i)):
                paras = cell_paragraphs(tc)
                huecos_celda = 0
                for p_i, p in enumerate(paras):
                    if not es_hueco_docx(p):
                        continue
                    huecos_celda += 1
                    for t in p.iter(qn("w:t")):
                        quien, geo = leer_marcador(t.text)
                        marca = {"tipo": "firma_celda", "tabla": t_i, "fila": r_i, "col": c_i,
                                 "parrafo": p_i + 1 - huecos_celda, "quien": quien}
                        if geo.get("x", "centro") != "centro":
                            marca["x_cm"] = float(geo["x"])
                        if "bajada" in geo:
                            marca["bajada_cm"] = float(geo["bajada"])
                        marcas.append(marca)
                paras = [p for p in paras if not es_hueco_docx(p)]
                con_marca = [p_i for p_i, p in enumerate(paras) if has_marker(paragraph_text(p))]
                if not con_marca:
                    continue
                if len(paras) == 1:
                    marcas.append({"tipo": "celda", "tabla": t_i, "fila": r_i, "col": c_i,
                                   "texto": paragraph_text(paras[0]),
                                   "fuente_pt": paragraph_font_pt(paras[0])})
                else:

                    for p_i in con_marca:
                        marcas.append({"tipo": "celda_parrafo", "tabla": t_i, "fila": r_i,
                                       "col": c_i, "parrafo": p_i,
                                       "texto": paragraph_text(paras[p_i]),
                                       "fuente_pt": paragraph_font_pt(paras[p_i])})
    for t_i, table in enumerate(doc.tables):
        for r_i in range(len(table._tbl.findall(docx.oxml.ns.qn("w:tr")))):
            celdas = raw_cells(table, r_i)
            etiqueta = next((paragraph_text(p).strip() for tc in celdas
                             for p in cell_paragraphs(tc)
                             if paragraph_text(p).strip(" \xa0\t")), "")
            for c_i, tc in enumerate(celdas):
                for f_i, ac in enumerate(formas_de_celda(tc)):
                    leida = leer_marca(ac)
                    if leida is None:
                        continue
                    campo, valor = leida

                    marcas.append({"tipo": "casilla", "campo": campo, "opciones": [
                        {"valor": valor, "tabla": t_i, "fila": r_i, "col": c_i, "forma": f_i,
                         "fila_contiene": etiqueta[:40]}]})
    for indice, sdt in enumerate(controles(doc.element.body)):
        if has_marker(control_texto(sdt)):
            marca = {"tipo": "control", "indice": indice}
            if control_alias(sdt) is not None:
                marca["alias"] = control_alias(sdt)
            marca["texto"] = control_texto(sdt)
            marcas.append(marca)
    for indice, choice, fallback in text_boxes(doc.element.body):
        texto = text_box_text(choice).strip()
        if not has_marker(texto):
            continue
        if fallback is None or text_box_text(fallback).strip() != texto:
            log.warning("Cuadro de texto %d: la copia Fallback no coincide con la Choice; "
                        "Word 2007 y LibreOffice mostrarian otra cosa", indice)
        marcas.append({"tipo": "cuadro_texto", "indice": indice, "texto": texto,
                       "fuente_pt": paragraph_font_pt(choice.find(qn("w:p")))})
    return marcas


def extract_xlsx(path: Path) -> list[dict]:
    wb = openpyxl.load_workbook(path)
    marcas = []
    bloques = bloques_del_libro(wb)
    en_bloque = {(b["hoja"], b["fila_inicial"], col) for b in bloques for col in b["columnas"]}
    for ws in wb.worksheets:
        for cell in celdas_existentes(ws):
            if (ws.title, cell.row, get_column_letter(cell.column)) in en_bloque:
                continue
            if isinstance(cell.value, str) and FIRMA_RE.search(cell.value):
                quien, geo = leer_marcador(cell.value)
                marca = {"tipo": "firma_xlsx", "hoja": ws.title, "rango": geo["rango"],
                         "quien": quien}
                if cell.coordinate not in CellRange(geo["rango"]):
                    marca["celda"] = cell.coordinate
                arriba = [b.id for b in ws.row_breaks.brk
                          if CellRange(geo["rango"]).min_row - 8 <= b.id < CellRange(geo["rango"]).min_row]
                if arriba:
                    fila = max(arriba) + 1
                    marca["salto_antes"] = True if fila == CellRange(geo["rango"]).min_row else fila
                if "bajada" in geo:
                    marca["bajada_cm"] = float(geo["bajada"])
                marcas.append(marca)
                continue
            if isinstance(cell.value, str) and has_marker(cell.value):
                marcas.append({"tipo": "celda_xlsx", "hoja": ws.title,
                               "coord": cell.coordinate, "texto": cell.value})
    for b in bloques:
        marca = {"tipo": "bloque_xlsx", "hoja": b["hoja"], "lista": b["lista"],
                       "fila_inicial": b["fila_inicial"], "capacidad": b["capacidad"],
                       "columnas": b["columnas"]}
        if b.get('paso', 1) != 1:
            marca['paso'] = b['paso']
        if b.get("listas_adicionales"):
            marca["listas_adicionales"] = b["listas_adicionales"]
        ajustes = {}
        for col in b['columnas']:
            al = wb[b['hoja']][f"{col}{b['fila_inicial']}"].alignment
            if col in b.get('envolver', []):
                ajustes[col] = 'envolver'
            elif al.shrink_to_fit:
                ajustes[col] = 'reducir'
        if ajustes:
            marca['ajuste'] = ajustes
        marcas.append(marca)
    from _xlsx_controles import controles_del_libro
    for marca in controles_del_libro(wb):
        marcas.append({'tipo': 'control_xlsx', **marca,
                       'texto': '{{x:%s=%s}}' % (marca['campo'], marca['opcion'])})
    return marcas


METADATOS = ("nombre_corto", "por_socio", "template", "salida", "marcado", "_comentario",
             "revision_manual", 'presentacion_xlsx', 'anexos_condicionales', 'version_formato')


def extract_recipe(path: Path, previa: dict | None = None) -> dict:
    marcas = (extract_xlsx(path) if path.suffix in (".xlsx", ".xlsm")
              else extract_docx(path))
    recipe = {"aseguradora": path.parent.parent.name, "template": path.name}
    for k in METADATOS:
        if previa and k in previa:
            recipe[k] = previa[k]
    recipe["marcas"] = marcas
    return recipe


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--recipe", help="Receta .json, o carpeta con varias, a aplicar")
    g.add_argument("--from-template", help="Plantilla ya marcada de la que deducir la receta")
    p.add_argument("--templates-root", default="plantillas",
                   help="Raiz de las carpetas por aseguradora (default: plantillas)")
    p.add_argument("--out", help="Con --from-template: donde escribir la receta "
                                 "(default: execution/marcadores/<ASEG>/<plantilla>.json)")
    return p.parse_args()


def run(args: argparse.Namespace) -> dict:
    if args.from_template:
        src = Path(args.from_template)
        out = Path(args.out) if args.out else (
            HERE / "marcadores" / src.parent.parent.name / f"{src.stem}.json")
        previa = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else None
        recipe = extract_recipe(src, previa)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(recipe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        log.info("Receta escrita en %s (%d marcas)", out, len(recipe["marcas"]))
        return {"ok": True, "receta": out.as_posix(), "marcas": len(recipe["marcas"])}

    path = Path(args.recipe)
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    if not files:
        raise FileNotFoundError(f"No se encontro ninguna receta en {path}")

    aplicadas, fallidas = [], []
    for f in files:
        try:
            aplicadas.append(apply_recipe(json.loads(f.read_text(encoding="utf-8")),
                                          Path(args.templates_root), receta=f.name))
        except Exception as exc:
            log.error("Receta %s: %s", f.name, exc)
            fallidas.append({"receta": f.name, "motivo": str(exc)})
    return {"ok": not fallidas, "recetas": len(aplicadas),
            "plantillas": aplicadas, "fallidas": fallidas}


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception:
        log.exception("Fallo insert_markers")
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
