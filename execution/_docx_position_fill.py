import logging
from pathlib import Path

import docx

from _docx_common import set_cell_text
from _derivados import formato_salida
from _fill_common import NO_APLICA, get_dotted, marca_faltante

log = logging.getLogger(Path(__file__).stem)


def apply_label_value(doc: docx.Document, data: dict, spec: dict, stats: dict) -> None:
    for table_spec in spec["tables"]:
        idx = table_spec["index"]
        if idx >= len(doc.tables):
            log.warning("La plantilla no tiene tabla indice %d (mapping %s)", idx, table_spec.get("_nombre", ""))
            continue
        table = doc.tables[idx]
        for cell_spec in table_spec["cells"]:
            row_i, col_i = cell_spec["row"], cell_spec["col"]
            value_row = cell_spec.get("value_row", row_i)
            value_col = cell_spec.get("value_col", col_i)
            label_row = cell_spec.get("label_row", row_i)
            label_col = cell_spec.get("label_col", 0)
            if max(value_row, label_row) >= len(table.rows) or max(value_col, label_col) >= len(table.columns):
                log.warning("Tabla %d: celda fuera de rango (value=%d,%d label=%d,%d)",
                            idx, value_row, value_col, label_row, label_col)
                continue
            label_cell = table.rows[label_row].cells[label_col]
            target_cell = table.rows[value_row].cells[value_col]
            if target_cell._tc is label_cell._tc:
                log.warning(
                    "Tabla %d fila %d: la celda destino esta fusionada con la etiqueta (misma celda) - se omite para no borrar el texto",
                    idx, value_row,
                )
                continue
            label_cell_text = label_cell.text.strip()
            expect = cell_spec.get("expect_label", "")
            if expect and expect.lower() not in label_cell_text.lower():
                log.warning(
                    "Tabla %d fila %d: se esperaba una etiqueta con '%s' y la celda dice '%s' (revisar mapping o plantilla)",
                    idx, label_row, expect, label_cell_text[:60],
                )
            value = get_dotted(data, cell_spec["field"])
            font_pt = cell_spec.get("font_pt")
            if value is NO_APLICA:
                set_cell_text(target_cell, "", font_pt)
                stats["filled"] += 1
            elif value not in (None, ""):
                set_cell_text(target_cell, value, font_pt)
                stats["filled"] += 1
            else:
                set_cell_text(target_cell, marca_faltante(), font_pt)
                stats["missing"] += 1


def apply_row_records(doc: docx.Document, data: dict, spec: dict, stats: dict) -> None:
    for table_spec in spec["tables"]:
        idx = table_spec["index"]
        if idx >= len(doc.tables):
            log.warning("La plantilla no tiene tabla indice %d (mapping %s)", idx, table_spec.get("_nombre", ""))
            continue
        table = doc.tables[idx]
        records = data.get(table_spec["records_field"], [])
        first_data_row = table_spec["first_data_row"]
        font_pt = table_spec.get("font_pt")
        available = len(table.rows) - first_data_row
        if len(records) > available:
            for _ in range(len(records) - available):
                table.add_row()
        for r_i, record in enumerate(records):
            row = table.rows[first_data_row + r_i]
            for col_spec in table_spec["columns"]:
                col_i = col_spec["col"]
                if col_i >= len(row.cells):
                    continue
                leaf = record.get(col_spec["field"])
                value = (formato_salida(f"{table_spec['records_field']}[].{col_spec['field']}",
                                        leaf) if isinstance(leaf, dict) else None)
                if value not in (None, ""):
                    set_cell_text(row.cells[col_i], value, font_pt)
                    stats["filled"] += 1
                else:
                    set_cell_text(row.cells[col_i], marca_faltante(), font_pt)
                    stats["missing"] += 1
        if not records:
            log.warning("Tabla %d (%s): no hay registros en '%s', se deja la plantilla sin tocar",
                        idx, table_spec.get("_nombre", ""), table_spec["records_field"])
