import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _document_text import unidades, imagenes_ocr


class DocumentText(unittest.TestCase):
    def test_docx_tabla_e_imagen_son_unidades_separadas(self):
        from docx import Document
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            raiz = Path(td)
            image = raiz / "dni.png"
            Image.new("RGB", (300, 100), "white").save(image)
            document = Document()
            document.add_paragraph("Conformidad ficticia: prestación culminada")
            table = document.add_table(rows=2, cols=2)
            table.cell(0, 0).text = "Entidad"
            table.cell(0, 1).text = "Monto"
            table.cell(1, 0).text = "Entidad ficticia"
            table.cell(1, 1).text = "S/ 200.00"
            document.add_picture(str(image))
            path = raiz / "conformidad.docx"
            document.save(path)
            before = hashlib.sha256(path.read_bytes()).hexdigest()
            result = unidades(path)
            self.assertIn("Entidad ficticia | S/ 200.00", result[0][0])
            self.assertIn("no página impresa", result[0][0])
            self.assertEqual(imagenes_ocr(path), [1])
            self.assertIsNotNone(result[1][1])
            self.assertEqual(before, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_docx_con_capa_hdphoto_se_lee_y_otra_imagen_desconocida_sigue_fallando(self):

        import zipfile
        from docx import Document
        with tempfile.TemporaryDirectory() as td:
            raiz = Path(td)
            base = raiz / "bases.docx"
            document = Document()
            document.add_paragraph("Bases ficticias")
            document.save(base)

            def con_media(nombre_zip, media):
                salida = raiz / nombre_zip
                with zipfile.ZipFile(base) as zin, zipfile.ZipFile(salida, "w") as zout:
                    for item in zin.infolist():
                        zout.writestr(item, zin.read(item.filename))
                    zout.writestr(media, b"datos")
                return salida

            ok = unidades(con_media("con_wdp.docx", "word/media/hdphoto1.wdp"))
            self.assertIn("Bases ficticias", ok[0][0])
            self.assertTrue(all(img is None for _, img in ok))
            with self.assertRaises(ValueError):
                unidades(con_media("con_emf.docx", "word/media/image1.emf"))

    def test_copia_byte_a_byte_se_lista_aparte(self):

        from _document_text import documentos
        with tempfile.TemporaryDirectory() as td:
            raiz = Path(td)
            (raiz / "sub").mkdir()
            (raiz / "orden (1).PDF").write_bytes(b"%PDF-1.4 misma orden")
            (raiz / "orden.PDF").write_bytes(b"%PDF-1.4 misma orden")
            (raiz / "sub" / "otra.pdf").write_bytes(b"%PDF-1.4 otra")
            (raiz / "notas.txt").write_bytes(b"no es documento")
            unicos, copias = documentos(raiz)
            self.assertEqual([p.name for p in unicos], ["orden.PDF", "otra.pdf"])
            self.assertEqual([(c.name, o.name) for c, o in copias], [("orden (1).PDF", "orden.PDF")])

    def test_excel_vuelca_numeros_y_fechas_como_se_ven(self):

        import datetime as dt
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as td:
            book = Workbook()
            sheet = book.active
            sheet.append([165551.576, 165551.576, 0.125, dt.datetime(2024, 3, 1), 200, 3.5])
            sheet["A1"].number_format = "#,##0.00"
            sheet["B1"].number_format = "0"
            sheet["C1"].number_format = "0.0%"
            path = Path(td) / "backlog.xlsx"
            book.save(path)
            book.close()
            text = unidades(path)[0][0]
            self.assertIn("A1: 165,551.58 | B1: 165552 | C1: 12.5% | D1: 01/03/2024 | E1: 200 | F1: 3.5", text)

    def test_excel_conserva_hoja_celda_y_formula_sin_cache_como_pendiente(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as td:
            book = Workbook()
            sheet = book.active
            sheet.title = "Contratos"
            sheet.append(["Entidad ficticia", 200, "=B1*2"])
            path = Path(td) / "contratos.xlsx"
            book.save(path)
            book.close()
            text = unidades(path)[0][0]
            self.assertIn("Hoja Contratos", text)
            self.assertIn("A1: Entidad ficticia | B1: 200", text)
            self.assertIn("FÓRMULA SIN RESULTADO GUARDADO", text)
            self.assertNotIn("400", text)
