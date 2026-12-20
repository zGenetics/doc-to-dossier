from copy import copy
from openpyxl.worksheet.pagebreak import Break
import json


def aplicar(wb, hojas):
    for nombre, spec in hojas.items():
        ws = wb[nombre]
        for rango in spec.get("combinar", []):
            from openpyxl.worksheet.cell_range import CellRange
            celdas = CellRange(rango)
            if any(not celdas.isdisjoint(existente) for existente in ws.merged_cells.ranges):
                raise ValueError(f"El rango {rango} se superpone con celdas combinadas")
            if any(ws.cell(fila, col).value is not None for fila, col in list(celdas.cells)[1:]):
                raise ValueError(f"Combinar {rango} eliminaría datos de la plantilla")
            ws.merge_cells(rango)
        if 'area' in spec:
            ws.print_area = spec['area']
        if 'orientacion' in spec:
            if spec['orientacion'] not in ('landscape', 'portrait'):
                raise ValueError('Orientación de impresión desconocida')
            ws.page_setup.orientation = spec['orientacion']
        if 'escala' in spec:
            if not 10 <= spec['escala'] <= 100:
                raise ValueError('Escala de impresión fuera de rango')
            ws.page_setup.scale = spec['escala']
            ws.sheet_properties.pageSetUpPr.fitToPage = False

            from openpyxl.workbook.defined_name import DefinedName
            from openpyxl.utils import quote_sheetname
            n = '_dossier_impresion_firma_' + str(wb.worksheets.index(ws) + 1)
            wb.defined_names.add(DefinedName(n, attr_text=quote_sheetname(nombre) + '!$A$1', hidden=True))
        if 'ajustar_paginas' in spec:

            ajuste = spec['ajustar_paginas']
            if not isinstance(ajuste, dict) or set(ajuste) - {'ancho', 'alto'}:
                raise ValueError('ajustar_paginas es {"ancho": n, "alto": n}')
            ancho, alto = ajuste.get('ancho', 1), ajuste.get('alto', 1)
            for n in (ancho, alto):
                if isinstance(n, bool) or not isinstance(n, int) or not 0 <= n <= 10:
                    raise ValueError('ajustar_paginas: ancho y alto son enteros entre 0 y 10')
            if spec.get('saltos_despues') or 'escala' in spec:
                raise ValueError('ajustar_paginas no se combina con saltos_despues ni con escala')
            from openpyxl.worksheet.properties import PageSetupProperties
            if ws.sheet_properties.pageSetUpPr is None:
                ws.sheet_properties.pageSetUpPr = PageSetupProperties()
            ws.sheet_properties.pageSetUpPr.fitToPage = True
            ws.page_setup.scale = None
            ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = ancho, alto
            from openpyxl.workbook.defined_name import DefinedName
            from openpyxl.utils import quote_sheetname
            n = '_dossier_impresion_paginas_' + str(wb.worksheets.index(ws) + 1)
            wb.defined_names.add(DefinedName(n, attr_text=quote_sheetname(nombre) + '!$A$1', hidden=True))
        for col, ancho in spec.get('columnas', {}).items():
            if not 0 < ancho <= 255:
                raise ValueError('Ancho de columna fuera de rango')
            ws.column_dimensions[col].width = ancho
        for fila, alto in spec.get('filas', {}).items():
            if not 0 < alto <= 409:
                raise ValueError('Alto de fila fuera de rango')
            ws.row_dimensions[int(fila)].height = alto
        for fila in spec.get('saltos_despues', []):
            if fila < 1:
                raise ValueError('Salto fuera de la hoja')
            ws.row_breaks.append(Break(id=fila))
        for rango in spec.get('texto_envuelto', []):
            for row in ws[rango]:
                for c in row:
                    if type(c).__name__ == 'MergedCell':
                        continue
                    al = copy(c.alignment)
                    al.shrinkToFit = False
                    al.wrapText = True
                    c.alignment = al


def definir_anexos(wb, anexos):
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.utils import quote_sheetname
    for i, spec in enumerate(anexos, 1):
        if spec['hoja'] not in wb.sheetnames or not spec.get('ocultar_si_todos_no'):
            raise ValueError('Anexo condicional sin hoja o declaraciones')
        metadata = {**spec, 'area': str(wb[spec['hoja']].print_area)}
        wb.defined_names.add(DefinedName('_dossier_anexo_' + str(i), hidden=True,
            attr_text=quote_sheetname(spec['hoja']) + '!$A$1', comment=json.dumps(metadata)))


def resolver_anexos(wb, data):
    for name, dn in wb.defined_names.items():
        if not name.startswith('_dossier_anexo_'):
            continue
        spec = json.loads(dn.comment)
        respuestas, completo = [], True
        for ruta in spec['ocultar_si_todos_no']:
            lista, campo = ruta.split('[].', 1)
            filas = data.get(lista)
            if not isinstance(filas, list):
                completo = False
                continue
            for fila in filas:
                valor = fila.get(campo)
                respuestas.append(valor.get('value') if isinstance(valor, dict) else valor)
        todos_no = completo and bool(respuestas) and all(
            isinstance(v, str) and v.strip().casefold() == 'no' for v in respuestas)
        ws = wb[spec['hoja']]
        ws.sheet_state = 'hidden' if todos_no else 'visible'

        ws.print_area = '' if todos_no else spec.get('area', '')
