import sys
import unittest
from pathlib import Path

import docx
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _docx_paginacion import ajustar_tabla_al_ancho, compactar_final, fundir_seccion_vacia, tabla_en_linea


def _flotante(tabla):
    tbl_pr = tabla._tbl.find(qn("w:tblPr"))
    pos = OxmlElement("w:tblpPr")
    pos.set(qn("w:vertAnchor"), "page")
    tbl_pr.append(pos)
    tbl_pr.append(OxmlElement("w:tblOverlap"))


class Paginacion(unittest.TestCase):

    def test_tabla_ancha_cabe_sin_perder_celdas_combinadas_ni_texto(self):
        d = docx.Document()
        t = d.add_table(rows=2, cols=3)
        t.cell(0, 0).merge(t.cell(0, 1)).text = "Cabecera combinada"
        t.cell(1, 2).text = "Ultima columna visible"
        antes = [p.text for row in t.rows for cell in row.cells for p in cell.paragraphs]
        self.assertTrue(ajustar_tabla_al_ancho(t._tbl, 5000))
        grid = [int(c.get(qn("w:w"))) for c in t._tbl.find(qn("w:tblGrid"))]
        self.assertEqual(sum(grid), 5000)
        self.assertEqual(int(t.cell(0, 0)._tc.find(".//" + qn("w:tcW")).get(qn("w:w"))), sum(grid[:2]))
        self.assertEqual([p.text for row in t.rows for cell in row.cells for p in cell.paragraphs], antes)
        self.assertFalse(ajustar_tabla_al_ancho(t._tbl, 5000))

    def test_tabla_flotante_pasa_a_estar_en_linea(self):
        d = docx.Document()
        t = d.add_table(rows=1, cols=1)
        _flotante(t)
        self.assertTrue(tabla_en_linea(t._tbl))
        self.assertIsNone(t._tbl.find(qn("w:tblPr") + "/" + qn("w:tblpPr")))
        self.assertIsNone(t._tbl.find(qn("w:tblPr") + "/" + qn("w:tblOverlap")))
        self.assertFalse(tabla_en_linea(t._tbl))

    def test_compacta_solo_los_parrafos_vacios_del_final(self):
        d = docx.Document()
        d.add_paragraph("contenido")
        d.add_paragraph("")
        d.add_paragraph("")
        self.assertEqual(compactar_final(d.element.body), 2)
        ultimo = d.paragraphs[-1]._p
        self.assertEqual(ultimo.find(".//" + qn("w:sz")).get(qn("w:val")), "2")
        self.assertIsNone(d.paragraphs[0]._p.find(".//" + qn("w:sz")))
        self.assertEqual(d.paragraphs[0].text, "contenido")

    def test_una_ultima_seccion_vacia_se_funde_con_la_anterior(self):
        d = docx.Document()
        d.add_paragraph("pagina con contenido")
        d.add_section()
        d.add_paragraph("")
        body = d.element.body
        antes = len(body.findall(".//" + qn("w:sectPr")))
        self.assertTrue(fundir_seccion_vacia(body))
        self.assertEqual(len(body.findall(".//" + qn("w:sectPr"))), antes - 1)
        self.assertEqual(body[-1].tag, qn("w:sectPr"))
        self.assertIsNone(body.find(".//" + qn("w:pPr") + "/" + qn("w:sectPr")))
        self.assertEqual(d.paragraphs[0].text, "pagina con contenido")

    def test_una_seccion_con_contenido_no_se_toca(self):
        d = docx.Document()
        d.add_paragraph("uno")
        d.add_section()
        d.add_paragraph("dos")
        self.assertFalse(fundir_seccion_vacia(d.element.body))


if __name__ == "__main__":
    unittest.main()
