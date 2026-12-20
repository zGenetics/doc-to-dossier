import sys
import unittest
from pathlib import Path

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _xlsx_presentacion import aplicar


def libro():
    wb = Workbook()
    wb.active.title = "HOJA"
    return wb


class AjustarPaginas(unittest.TestCase):
    def test_ajusta_a_una_pagina_y_quita_la_escala_fija(self):
        wb = libro()
        ws = wb["HOJA"]
        ws.page_setup.scale = 36
        aplicar(wb, {"HOJA": {"area": "A1:N83", "ajustar_paginas": {"ancho": 1, "alto": 1}}})
        self.assertTrue(ws.sheet_properties.pageSetUpPr.fitToPage)
        self.assertIsNone(ws.page_setup.scale)
        self.assertEqual((ws.page_setup.fitToWidth, ws.page_setup.fitToHeight), (1, 1))
        self.assertIn("$N$83", str(ws.print_area))

    def test_cero_es_sin_limite_y_el_default_es_una_pagina(self):
        wb = libro()
        aplicar(wb, {"HOJA": {"ajustar_paginas": {"ancho": 1, "alto": 0}}})
        self.assertEqual((wb["HOJA"].page_setup.fitToWidth, wb["HOJA"].page_setup.fitToHeight), (1, 0))
        wb = libro()
        aplicar(wb, {"HOJA": {"ajustar_paginas": {}}})
        self.assertEqual((wb["HOJA"].page_setup.fitToWidth, wb["HOJA"].page_setup.fitToHeight), (1, 1))

    def test_rechaza_lo_mal_formado_y_lo_que_excel_ignoraria(self):
        for spec in ({"ajustar_paginas": 1}, {"ajustar_paginas": {"largo": 1}},
                     {"ajustar_paginas": {"ancho": -1}}, {"ajustar_paginas": {"alto": 11}},
                     {"ajustar_paginas": {"alto": True}}, {"ajustar_paginas": {"alto": "1"}},
                     {"ajustar_paginas": {"alto": 1}, "saltos_despues": [10]},
                     {"ajustar_paginas": {"alto": 1}, "escala": 50}):
            with self.assertRaises(ValueError, msg=repr(spec)):
                aplicar(libro(), {"HOJA": spec})


if __name__ == "__main__":
    unittest.main()
