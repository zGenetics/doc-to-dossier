import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Font
from openpyxl.worksheet.formula import ArrayFormula

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _fill_common import celdas_existentes
from _xlsx_bloques import bloques_del_libro, definir_bloque
from _xlsx_parche import (_partes_de_hojas, cambios_entre, controles_de_hoja,
                          guardar_parcheando, partes_distintas)


EXTRA = {"xl/media/logo.png": b"\x89PNG\r\n\x1a\nlogo-falso",
         "customXml/item1.xml": b"<x>dato propio</x>",
         "xl/vbaProject.bin": b"proyecto-vba-falso"}


def libro_base(ruta: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "FICHA Ñ"
    ws["B2"] = "Razón social:"
    ws["C2"].font = Font(bold=True)
    ws.merge_cells("C4:F4")
    ws["B6"] = 10
    ws["B7"] = "=B6*2"
    ws["B9"] = "{{tomador.ruc}}"
    for fila in range(15, 18):
        ws[f"B{fila}"] = f"{fila - 14}."
    otra = wb.create_sheet("OTRA")
    otra["A1"] = "intacta"
    otra["A2"] = "=1+1"
    otra["D10"] = ArrayFormula("D10:D11", "=A2*2")
    wb.save(ruta)

    with zipfile.ZipFile(ruta, "a") as z:
        for nombre, datos in EXTRA.items():
            z.writestr(nombre, datos)
    return ruta


CT = "application/vnd.openxmlformats-officedocument.spreadsheetml.calcChain+xml"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/calcChain"


def con_calc_chain(ruta: Path, celdas: str) -> Path:

    with zipfile.ZipFile(ruta) as z:
        partes = {n: z.read(n) for n in z.namelist()}
    partes["xl/calcChain.xml"] = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                                  '<calcChain xmlns="http://schemas.openxmlformats.org/'
                                  f'spreadsheetml/2006/main">{celdas}</calcChain>').encode()
    partes["[Content_Types].xml"] = partes["[Content_Types].xml"].replace(
        b"</Types>", f'<Override PartName="/xl/calcChain.xml" ContentType="{CT}"/></Types>'.encode())
    partes["xl/_rels/workbook.xml.rels"] = partes["xl/_rels/workbook.xml.rels"].replace(
        b"</Relationships>",
        f'<Relationship Id="rIdCalc" Type="{REL}" Target="calcChain.xml"/></Relationships>'.encode())
    with zipfile.ZipFile(ruta, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in partes.items():
            z.writestr(n, d)
    return ruta


def parchear(src: Path, dst: Path, cambiar) -> dict:
    original, wb = openpyxl.load_workbook(src), openpyxl.load_workbook(src)
    cambiar(wb)
    return guardar_parcheando(src, dst, cambios_entre(original, wb))


class Parche(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = libro_base(self.tmp / "plantilla.xlsx")
        self.dst = self.tmp / "salida.xlsx"

    def test_lo_que_no_se_toca_sale_byte_a_byte(self):
        def cambiar(wb):
            wb["FICHA Ñ"]["C2"] = "CORPORACIÓN EJEMPLO S.A.C."
        r = parchear(self.src, self.dst, cambiar)
        self.assertEqual(partes_distintas(self.src, self.dst), ["xl/worksheets/sheet1.xml"])
        self.assertEqual(r["partes_reescritas"], ["xl/worksheets/sheet1.xml"])
        with zipfile.ZipFile(self.dst) as z:
            for nombre, datos in EXTRA.items():
                self.assertEqual(z.read(nombre), datos, nombre)

    def test_lo_escrito_se_lee_igual(self):
        def cambiar(wb):
            ws = wb["FICHA Ñ"]
            ws["C2"] = "  Prueba «Ñ» \n segunda línea  "
            ws["C4"] = "ancla del combinado"
            ws["B9"] = None
            ws["Z40"] = "celda y fila nuevas"
            ws["D6"] = "=SUMA(1;2)"
            ws["D7"] = 3.5
        parchear(self.src, self.dst, cambiar)
        ws = openpyxl.load_workbook(self.dst)["FICHA Ñ"]
        self.assertEqual(ws["C2"].value, "  Prueba «Ñ» \n segunda línea  ")
        self.assertEqual(ws["C4"].value, "ancla del combinado")
        self.assertIsNone(ws["B9"].value)
        self.assertEqual(ws["Z40"].value, "celda y fila nuevas")
        self.assertEqual(ws["D6"].value, "=SUMA(1;2)")
        self.assertEqual(ws["D6"].data_type, "s")
        self.assertEqual(ws["D7"].value, 3.5)
        self.assertEqual(ws["B7"].value, "=B6*2")
        self.assertTrue(ws["C2"].font.bold)
        self.assertIn("C4:F4", [str(m) for m in ws.merged_cells.ranges])

    def test_reducir_clona_el_estilo_sin_tocar_las_demas(self):
        def cambiar(wb):
            ws = wb["FICHA Ñ"]
            ws["C2"] = "un nombre muy largo"
            ws["C2"].alignment = Alignment(shrink_to_fit=True, wrap_text=False)
        parchear(self.src, self.dst, cambiar)
        self.assertEqual(partes_distintas(self.src, self.dst),
                         ["xl/styles.xml", "xl/worksheets/sheet1.xml"])
        ws = openpyxl.load_workbook(self.dst)["FICHA Ñ"]
        self.assertTrue(ws["C2"].alignment.shrink_to_fit)
        self.assertTrue(ws["C2"].font.bold)
        self.assertFalse(ws["B2"].alignment.shrink_to_fit)

    def test_fuente_pt_cambia_solo_el_tamano_de_esa_celda(self):

        import insert_markers

        def cambiar(wb):
            ws = wb["FICHA Ñ"]
            ws["C2"].font = Font(bold=True, sz=5)
            insert_markers.apply_xlsx(wb, [{"tipo": "celda_xlsx", "hoja": "FICHA Ñ", "coord": "C2",
                                            "texto": "{{cobertura.plazo_dias}} DÍAS", "fuente_pt": 9}])
        parchear(self.src, self.dst, cambiar)
        ws = openpyxl.load_workbook(self.dst)["FICHA Ñ"]
        self.assertEqual((ws["C2"].font.sz, ws["C2"].font.b), (9, True))
        self.assertEqual(ws["C2"].value, "{{cobertura.plazo_dias}} DÍAS")
        self.assertNotEqual(ws["B2"].font.sz, 9)
        with self.assertRaises(ValueError):
            insert_markers.apply_xlsx(openpyxl.load_workbook(self.src), [
                {"tipo": "celda_xlsx", "hoja": "FICHA Ñ", "coord": "C2", "texto": "x", "fuente_pt": 200}])

    def test_el_bloque_queda_definido_y_se_encuentra(self):
        marca = {"tipo": "bloque_xlsx", "hoja": "FICHA Ñ", "lista": "accionistas",
                 "fila_inicial": 15, "capacidad": 3, "columnas": {"C": "nombre", "D": "documento"}}

        def cambiar(wb):
            definir_bloque(wb, marca)
        parchear(self.src, self.dst, cambiar)
        self.assertIn("xl/workbook.xml", partes_distintas(self.src, self.dst))
        bloques = bloques_del_libro(openpyxl.load_workbook(self.dst))
        self.assertEqual([(b["lista"], b["fila_inicial"], b["capacidad"]) for b in bloques],
                         [("accionistas", 15, 3)])

    def test_reemplaza_una_formula_y_la_saca_de_la_cadena_de_calculo(self):

        con_calc_chain(self.src, '<c r="B7" i="1"/><c r="A2" i="2"/>')

        def cambiar(wb):
            wb["FICHA Ñ"]["B7"] = "12/10/2026"
        parchear(self.src, self.dst, cambiar)
        ws = openpyxl.load_workbook(self.dst)["FICHA Ñ"]
        self.assertEqual((ws["B7"].value, ws["B7"].data_type), ("12/10/2026", "s"))
        with zipfile.ZipFile(self.dst) as z:
            cadena = z.read("xl/calcChain.xml").decode()
        self.assertNotIn('r="B7"', cadena)
        self.assertIn('<c r="A2" i="2"/>', cadena)

    def test_una_cadena_de_calculo_vacia_se_quita_con_sus_referencias(self):
        con_calc_chain(self.src, '<c r="B7" i="1"/>')

        def cambiar(wb):
            wb["FICHA Ñ"]["B7"] = None
        parchear(self.src, self.dst, cambiar)
        with zipfile.ZipFile(self.dst) as z:
            self.assertNotIn("xl/calcChain.xml", z.namelist())
            self.assertNotIn(b"calcChain", z.read("[Content_Types].xml"))
            self.assertNotIn(b"calcChain", z.read("xl/_rels/workbook.xml.rels"))
        self.assertIsNone(openpyxl.load_workbook(self.dst)["FICHA Ñ"]["B7"].value)

    def test_no_toca_una_formula_matricial(self):
        def cambiar(wb):
            wb["OTRA"]["D10"] = "texto"
        with self.assertRaisesRegex(ValueError, "matricial"):
            parchear(self.src, self.dst, cambiar)

    def test_rechaza_un_valor_que_no_sabe_escribir(self):
        import datetime as dt

        def cambiar(wb):
            wb["FICHA Ñ"]["C2"] = dt.datetime(2026, 10, 12)
        with self.assertRaises(TypeError):
            parchear(self.src, self.dst, cambiar)

    def test_es_idempotente_y_admite_la_misma_ruta(self):
        def cambiar(wb):
            wb["FICHA Ñ"]["C2"] = "X"
        parchear(self.src, self.dst, cambiar)
        primera = self.dst.read_bytes()
        parchear(self.src, self.dst, cambiar)
        self.assertEqual(self.dst.read_bytes(), primera)
        copia = self.tmp / "misma.xlsx"
        copia.write_bytes(self.src.read_bytes())
        parchear(copia, copia, cambiar)
        self.assertEqual(openpyxl.load_workbook(copia)["FICHA Ñ"]["C2"].value, "X")
        self.assertFalse((self.tmp / "misma.xlsx.parcial").exists())

    def test_sin_cambios_es_el_mismo_contenido(self):
        parchear(self.src, self.dst, lambda wb: None)
        self.assertEqual(partes_distintas(self.src, self.dst), [])

    def test_recorrer_las_hojas_sin_escribir_no_las_reescribe(self):

        def recorrer(wb):
            for ws in wb.worksheets:
                for fila in ws.iter_rows():
                    for celda in fila:
                        celda.value
        parchear(self.src, self.dst, recorrer)
        self.assertEqual(partes_distintas(self.src, self.dst), [])

    def test_celdas_existentes_no_crea_celdas(self):
        wb = openpyxl.load_workbook(self.src)
        antes = {ws.title: len(ws._cells) for ws in wb.worksheets}
        for ws in wb.worksheets:
            celdas_existentes(ws)
        self.assertEqual({ws.title: len(ws._cells) for ws in wb.worksheets}, antes)


X14 = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
VML = (b'<xml xmlns:v="urn:schemas-microsoft-com:vml" xmlns:x="urn:schemas-microsoft-com:office:excel">'
       b'<v:shape id="_x0000_s1025" type="#_x0000_t201"><x:ClientData ObjectType="Drop">'
       b'<x:FmlaRange>OTRA!$A$1:$A$2</x:FmlaRange><x:Sel>1</x:Sel><br>'
       b'</x:ClientData></v:shape>'
       b'<v:shape id="_x0000_s1026" type="#_x0000_t201"><x:ClientData ObjectType="Drop">'
       b'<x:Sel>2</x:Sel></x:ClientData></v:shape></xml>')


def con_lista(ruta: Path) -> Path:
    with zipfile.ZipFile(ruta) as z:
        partes = {n: z.read(n) for n in z.namelist()}
    hoja = "xl/worksheets/sheet1.xml"
    partes[hoja] = partes[hoja].replace(
        b"</worksheet>",
        f'<legacyDrawing xmlns:r="{R}" r:id="rIdV"/><controls xmlns:r="{R}">'
        f'<control shapeId="1025" r:id="rIdC1" name="Drop Down 1"/>'
        f'<control shapeId="1026" r:id="rIdC2" name="Drop Down 2"/></controls></worksheet>'.encode())
    partes["xl/worksheets/_rels/sheet1.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rIdV" Type="{R}/vmlDrawing" Target="../drawings/vmlDrawing1.vml"/>'
        f'<Relationship Id="rIdC1" Type="{R}/ctrlProp" Target="../ctrlProps/ctrlProp1.xml"/>'
        f'<Relationship Id="rIdC2" Type="{R}/ctrlProp" Target="../ctrlProps/ctrlProp2.xml"/>'
        '</Relationships>').encode()
    for n, sel in ((1, 1), (2, 2)):
        partes[f"xl/ctrlProps/ctrlProp{n}.xml"] = (
            f'<formControlPr xmlns="{X14}" objectType="Drop" dropStyle="combo" '
            f'fmlaRange="OTRA!$A$1:$A$2" sel="{sel}" val="0"/>').encode()
    partes["xl/drawings/vmlDrawing1.vml"] = VML
    with zipfile.ZipFile(ruta, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in partes.items():
            z.writestr(n, d)
    return ruta


class ListaDeFormulario(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = con_lista(libro_base(self.tmp / "plantilla.xlsx"))
        self.dst = self.tmp / "salida.xlsx"

    def _controles(self, ruta):
        with zipfile.ZipFile(ruta) as z:
            contenido = {n: z.read(n) for n in z.namelist()}
            return contenido, controles_de_hoja(contenido, _partes_de_hojas(z)["FICHA Ñ"])

    def test_lee_los_controles(self):
        _, controles = self._controles(self.src)
        self.assertEqual({k: (v["tipo"], v["sel"]) for k, v in controles.items()},
                         {"Drop Down 1": ("Drop", 1), "Drop Down 2": ("Drop", 2)})

    def test_sin_seleccion_toca_solo_ese_control(self):
        guardar_parcheando(self.src, self.dst, {"controles": {("FICHA Ñ", "Drop Down 1"): 0}})
        self.assertEqual(partes_distintas(self.src, self.dst),
                         ["xl/ctrlProps/ctrlProp1.xml", "xl/drawings/vmlDrawing1.vml"])
        contenido, controles = self._controles(self.dst)
        self.assertIsNone(controles["Drop Down 1"]["sel"])
        self.assertEqual(controles["Drop Down 2"]["sel"], 2)
        vml = contenido["xl/drawings/vmlDrawing1.vml"]

        self.assertEqual(vml, VML.replace(b"<x:Sel>1</x:Sel>", b""))

    def test_elige_otra_opcion(self):
        guardar_parcheando(self.src, self.dst, {"controles": {("FICHA Ñ", "Drop Down 2"): 1}})
        contenido, controles = self._controles(self.dst)
        self.assertEqual(controles["Drop Down 2"]["sel"], 1)
        self.assertEqual(contenido["xl/drawings/vmlDrawing1.vml"].count(b"<x:Sel>1</x:Sel>"), 2)

    def test_control_inexistente_falla(self):
        with self.assertRaises(KeyError):
            guardar_parcheando(self.src, self.dst, {"controles": {("FICHA Ñ", "Drop Down 9"): 0}})


class VerificacionDeListaYReemplazo(unittest.TestCase):

    def setUp(self):
        self.src = con_lista(libro_base(Path(self.enterContext(tempfile.TemporaryDirectory())) / "plantilla.xlsx"))

    def _problemas(self, marca):
        from verify_markers import check_xlsx
        return [h["problema"] for h in check_xlsx({"marcas": [marca]}, self.src)]

    def test_lista_correcta(self):
        marca = {"tipo": "control_xlsx", "hoja": "FICHA Ñ", "control": "Drop Down 1", "seleccion": 0}
        self.assertEqual(self._problemas(marca), [])

    def test_lista_inexistente_o_seleccion_fuera_de_rango(self):
        for control, sel in (("Drop Down 9", 0), ("Drop Down 1", 3)):
            marca = {"tipo": "control_xlsx", "hoja": "FICHA Ñ", "control": control, "seleccion": sel}
            self.assertEqual(self._problemas(marca), ["CONTROL_AUSENTE"], control)

    def test_reemplaza_declara_el_texto_que_se_borra(self):
        marca = {"tipo": "celda_xlsx", "hoja": "FICHA Ñ", "coord": "B2", "texto": ""}
        self.assertIn("PISA_TEXTO", self._problemas(marca))
        self.assertNotIn("PISA_TEXTO", self._problemas(dict(marca, reemplaza="Razón social:")))

        self.assertIn("PISA_TEXTO", self._problemas(dict(marca, reemplaza="RUC:")))

        formula = {"tipo": "celda_xlsx", "hoja": "FICHA Ñ", "coord": "B7", "texto": ""}
        self.assertNotIn("PISA_TEXTO", self._problemas(formula))
        self.assertIn("PISA_TEXTO", self._problemas(dict(formula, reemplaza="=B6*3")))


if __name__ == "__main__":
    unittest.main()
