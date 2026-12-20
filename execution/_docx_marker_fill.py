import copy
import logging
from pathlib import Path

import docx
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

from _docx_casillas import llenar_casillas
from _docx_common import (MC_FALLBACK, control_texto, control_tipo, controles, escribir_en_control,
                          escribir_control_casilla, fijar_fecha_de_control,
                          marcador_control_casilla, opcion_de_lista, paragraph_text_runs,
                          set_cell_text, text_boxes)
from _derivados import formato_salida
from _docx_paginacion import tabla_en_linea
from _fill_common import CASILLA_RE, LIST_MARKER_RE, es_opcional, marca_faltante, resolve_markers

log = logging.getLogger(Path(__file__).stem)


def iter_block_paragraphs(container):
    if hasattr(container, "paragraphs"):
        yield from container.paragraphs
    if hasattr(container, "tables"):
        for table in container.tables:
            for row in table.rows:
                for cell in row.cells:
                    yield from iter_block_paragraphs(cell)


def fill_inline_list_markers(paragraph, data: dict, stats: dict, es_copia: bool = False) -> None:
    ts = paragraph_text_runs(paragraph._p)
    text = "".join(t.text or "" for t in ts)
    matches = list(LIST_MARKER_RE.finditer(text))
    if not matches:
        return
    names = {m.group(1) for m in matches}
    if len(names) != 1 or any(m.group(3) for m in matches):
        raise ValueError("Una lista en un párrafo debe usar una sola lista y campos sin modificador")
    name = matches[0].group(1)
    prefix, pattern = text[:matches[0].start()], text[matches[0].start():]
    records = data.get(name, [])
    filled, missing = 0, []
    if isinstance(records, dict) and records.get("no_aplica"):
        result, filled = prefix, len(matches)
    elif not records:
        result = prefix + marca_faltante()
        missing.append(name + "[]")
    else:
        if not isinstance(records, list) or any(not isinstance(r, dict) for r in records):
            raise ValueError("La lista de un párrafo debe contener registros")
        fragments = []
        for record in records:
            def replace(match):
                nonlocal filled
                field = match.group(2)
                leaf = record.get(field)
                if isinstance(leaf, dict) and leaf.get("no_aplica"):
                    filled += 1
                    return ""
                value = formato_salida(f"{name}[].{field}", leaf) if isinstance(leaf, dict) else leaf
                if value not in (None, ""):
                    filled += 1
                    return str(value)
                missing.append(f"{name}[].{field}")
                return marca_faltante()
            fragments.append(LIST_MARKER_RE.sub(replace, pattern))
        result = prefix + "; ".join(fragments)
    ts[0].text = result
    ts[0].set(qn("xml:space"), "preserve")
    for t in ts[1:]:
        t.text = ""
    if not es_copia:
        stats["filled"] += filled
        stats["missing"] += len(missing)
        for field in missing:
            log.warning("Lista en párrafo sin dato: %s", field)


def fill_paragraph_markers(paragraph, data: dict, stats: dict, es_copia: bool = False) -> None:
    fill_inline_list_markers(paragraph, data, stats, es_copia)
    full_text = "".join(run.text for run in paragraph.runs)
    if "{{" not in full_text:
        return

    filled, missing = 0, []
    for run in paragraph.runs:
        if "{{" in run.text and "}}" in run.text:
            run.text, f, m = resolve_markers(run.text, data)
            filled += f
            missing.extend(m)
    full_text = "".join(run.text for run in paragraph.runs)
    if "{{" in full_text:

        new_text, f, m = resolve_markers(full_text, data)
        filled += f
        missing.extend(m)
        ts = paragraph_text_runs(paragraph._p)
        if ts:
            ts[0].text = new_text
            ts[0].set(qn("xml:space"), "preserve")
            for t in ts[1:]:
                t.text = ""
        else:
            paragraph.add_run(new_text)
    if es_copia:
        return
    stats["filled"] += filled
    stats["missing"] += len(missing)
    for path in missing:
        log.warning("Marcador '{{%s}}' sin dato en el JSON", path)


def detect_list_row(row) -> tuple[str, dict[int, str]] | None:
    list_name = None
    col_fields: dict[int, str] = {}
    for col_i, cell in enumerate(row.cells):
        text = "".join(run.text for p in cell.paragraphs for run in p.runs)
        m = LIST_MARKER_RE.search(text)
        if m:
            list_name = list_name or m.group(1)
            col_fields[col_i] = m.group(2)
    return (list_name, col_fields) if col_fields else None


def marker_font_pt(cell) -> float | None:
    for paragraph in cell.paragraphs:
        for run in paragraph.runs:
            if run.font.size is not None:
                return run.font.size.pt
    return None


def expand_list_row(table, row_idx: int, list_name: str, col_fields: dict[int, str],
                     data: dict, stats: dict) -> None:
    records = data.get(list_name, [])
    row = table.rows[row_idx]
    sources = {i: marker_font_pt(row.cells[i]) for i in col_fields}
    fallback = next((size for size in sources.values() if size is not None), None)
    fonts = {i: size if size is not None else fallback for i, size in sources.items()}
    if isinstance(records, dict) and records.get("no_aplica"):

        for col_i in col_fields:
            set_cell_text(row.cells[col_i], "", fonts[col_i])
        return
    if not records:
        log.warning("Fila con {{%s[].*}}: la lista no tiene registros, se marca como falta", list_name)
        for col_i, field in col_fields.items():
            if es_opcional(list_name, field):
                set_cell_text(row.cells[col_i], "", fonts[col_i])
                continue
            set_cell_text(row.cells[col_i], marca_faltante(), fonts[col_i])
            stats["missing"] += 1
        return

    available = len(table.rows) - row_idx
    if len(records) > available:

        prototype = table.rows[row_idx]._tr
        last = table.rows[-1]._tr
        for _ in range(len(records) - available):
            new_tr = copy.deepcopy(prototype)
            last.addnext(new_tr)
            last = new_tr
    for r_i, record in enumerate(records):
        target_row = table.rows[row_idx + r_i]
        for col_i, field in col_fields.items():
            font_pt = fonts[col_i]
            leaf = record.get(field)
            if isinstance(leaf, dict) and leaf.get("no_aplica"):

                set_cell_text(target_row.cells[col_i], "", font_pt)
                stats["filled"] += 1
                continue
            value = (formato_salida(f"{list_name}[].{field}", leaf)
                     if isinstance(leaf, dict) else None)
            if value not in (None, ""):
                set_cell_text(target_row.cells[col_i], value, font_pt)
                stats["filled"] += 1
            else:
                set_cell_text(target_row.cells[col_i], marca_faltante(), font_pt)
                stats["missing"] += 1


def apply_list_tables(doc: docx.Document, data: dict, stats: dict) -> None:
    for table in doc.tables:
        for row_idx, row in enumerate(table.rows):
            detected = detect_list_row(row)
            if detected:
                list_name, col_fields = detected
                expand_list_row(table, row_idx, list_name, col_fields, data, stats)

                tabla_en_linea(table._tbl)
                break


def iter_text_box_paragraphs(container):
    element = getattr(container, "element", None)
    if element is None:
        element = container._element
    for _, choice, fallback in text_boxes(element):
        for txbx, es_copia in ((choice, False), (fallback, True)):
            if txbx is None:
                continue
            for p in txbx.findall(qn("w:p")):
                yield Paragraph(p, container), es_copia


def fill_control_markers(element, data: dict, stats: dict) -> None:
    for sdt in controles(element):
        marca = marcador_control_casilla(sdt)
        casilla = control_tipo(sdt) == "casilla" and CASILLA_RE.fullmatch(marca) is not None
        texto = marca if casilla else control_texto(sdt)
        if "{{" not in texto:
            continue
        nuevo, filled, missing = resolve_markers(texto, data)
        if casilla:
            escribir_control_casilla(sdt, nuevo == "X")
        else:
            nuevo = opcion_de_lista(sdt, nuevo)
            escribir_en_control(sdt, nuevo)
            fijar_fecha_de_control(sdt, nuevo)
        if any(a.tag == MC_FALLBACK for a in sdt.iterancestors()):
            continue
        stats["filled"] += filled
        stats["missing"] += len(missing)
        for path in missing:
            log.warning("Marcador '{{%s}}' sin dato en el JSON", path)


def fill_markers_everywhere(doc: docx.Document, data: dict, stats: dict) -> None:
    apply_list_tables(doc, data, stats)
    containers = [doc]
    for section in doc.sections:
        containers.extend([section.header, section.footer])
    for container in containers:
        for paragraph in iter_block_paragraphs(container):
            fill_paragraph_markers(paragraph, data, stats)
        for paragraph, es_copia in iter_text_box_paragraphs(container):
            fill_paragraph_markers(paragraph, data, stats, es_copia)
        element = getattr(container, "element", None)
        if element is None:
            element = container._element
        fill_control_markers(element, data, stats)

        resumen = llenar_casillas(element, data, stats)
        if resumen:
            stats.setdefault("casillas", []).extend(resumen)
