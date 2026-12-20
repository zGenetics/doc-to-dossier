import io
import sys
import unittest
from pathlib import Path

import docx
from docx.oxml.ns import qn
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _docx_common import (control_texto, controles, opcion_de_lista,
                          paragraph_text, raw_cells)
from _docx_marker_fill import fill_markers_everywhere
from insert_markers import apply_docx, extract_docx
from verify_markers import check_docx

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W14 = "http://schemas.microsoft.com/office/word/2010/wordml"
NSDECL = f'xmlns:w="{W}" xmlns:w14="{W14}"'
AVISO = '<w:r><w:rPr><w:rStyle w:val="TextoDeAviso"/></w:rPr><w:t>Haga clic aqui.</w:t></w:r>'
FORMATO = '<w:rPr><w:rFonts w:ascii="Century Gothic" w:hAnsi="Century Gothic"/><w:sz w:val="20"/></w:rPr>'


def _sdt(tipo_pr: str, contenido: str, alias: str | None = None, aviso: bool = True) -> str:
    alias_xml = f'<w:alias w:val="{alias}"/>' if alias else ""
    plc = "<w:showingPlcHdr/>" if aviso else ""
    return (f"<w:sdt {NSDECL}><w:sdtPr>{FORMATO}{alias_xml}{plc}{tipo_pr}</w:sdtPr>"
            f"<w:sdtContent>{contenido}</w:sdtContent></w:sdt>")


TEXTO = "<w:text/>"
LISTA_CIVIL = ('<w:dropDownList><w:listItem w:value="Elija un elemento."/>'
               '<w:listItem w:displayText="Casado" w:value="Casado"/>'
               '<w:listItem w:displayText="Soltero" w:value="Soltero"/></w:dropDownList>')
LISTA_REGIMEN = ('<w:dropDownList><w:listItem w:displayText="Sociedad de Gananciales" '
                 'w:value="Sociedad de Gananciales"/><w:listItem w:displayText="Separación de '
                 'Patrimonios" w:value="Separación de Patrimonios"/></w:dropDownList>')
FECHA = '<w:date><w:dateFormat w:val="d/MM/yyyy"/></w:date>'
CASILLA = "<w14:checkbox><w14:checked w14:val=\"0\"/></w14:checkbox>"


def _celda(contenido: str) -> str:
    return f'<w:tc {NSDECL}><w:tcPr/><w:p>{contenido}</w:p></w:tc>'


def documento() -> docx.Document:

    doc = docx.Document()
    p = doc.add_paragraph()
    p.add_run("Yo, ")
    p._p.append(etree.fromstring(_sdt(TEXTO, AVISO, alias="Nombre")))
    p.add_run(" declaro {{tomador.razon_social}}")
    p._p.append(etree.fromstring(_sdt(CASILLA, "<w:r><w:t>☐</w:t></w:r>", aviso=False)))
    tabla = doc.add_table(rows=1, cols=2)
    tr = tabla._tbl.findall(qn("w:tr"))[0]
    for tc in tr.findall(qn("w:tc")):
        tr.remove(tc)
    tr.append(etree.fromstring(_sdt(FECHA, _celda(AVISO))))
    tr.append(etree.fromstring(_celda("<w:r><w:t>DNI</w:t></w:r>")))
    tr.append(etree.fromstring(_sdt(LISTA_CIVIL, _celda(AVISO), alias="Estado civil")))
    tr.append(etree.fromstring(_sdt(LISTA_REGIMEN, _celda(AVISO), alias="Regimen")))
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return docx.Document(buf)


MARCAS = [
    {"tipo": "control", "indice": 0, "alias": "Nombre", "texto": "{{representante.nombre}}"},
    {"tipo": "control", "indice": 2, "texto": "{{representante.fecha_nacimiento}}", "fuente_pt": 8.0},
    {"tipo": "control", "indice": 3, "alias": "Estado civil",
     "texto": "{{representante.estado_civil}}"},
    {"tipo": "control", "indice": 4, "alias": "Regimen", "texto": "{{representante.regimen_bienes}}"},
]


def _h(v):
    return {"value": v}


DATOS = {"tomador": {"razon_social": _h("EMPRESA DE PRUEBA S.A.C.")},
         "representante": {"nombre": _h("PERSONA DE PRUEBA"), "fecha_nacimiento": _h("03/05/1980"),
                           "estado_civil": _h("CASADA"),
                           "regimen_bienes": _h("SOCIEDAD DE GANANCIALES")}}


def marcado() -> docx.Document:
    doc = documento()
    apply_docx(doc, MARCAS)
    return doc


class CeldasDeControl(unittest.TestCase):

    def test_la_celda_control_cuenta_en_su_sitio(self):
        celdas = raw_cells(documento().tables[0], 0)
        self.assertEqual(len(celdas), 4)
        self.assertEqual(paragraph_text(celdas[1].find(qn("w:p"))), "DNI")


class MarcadoDeControles(unittest.TestCase):

    def test_casilla_condicional_conserva_el_control_y_el_simbolo(self):
        marca = "{{x:tomador.origen_fondos=ACTIVIDAD EMPRESARIAL}}"
        for origen, activo, nativo, literal in (
            ("ACTIVIDAD EMPRESARIAL", "1", "☒", "☒"),
            ("DONACIÓN", "0", "☐", "□"),
        ):
            with self.subTest(origen=origen):
                doc = docx.Document()
                parrafo = doc.add_paragraph("Giro del Negocio")
                casilla = ('<w14:checkbox><w14:checked w14:val="0"/>'
                           '<w14:checkedState w14:val="2612"/>'
                           '<w14:uncheckedState w14:val="2610"/></w14:checkbox>')
                parrafo._p.append(etree.fromstring(
                    _sdt(casilla, "<w:r><w:t>☐</w:t></w:r>", aviso=False)))
                linea = doc.add_paragraph("Giro □\tOtra opción □")
                apply_docx(doc, [
                    {"tipo": "control_casilla", "indice": 0,
                     "etiqueta": "Giro del Negocio", "texto": marca},
                    {"tipo": "parrafo_texto", "indice": 1,
                     "patron_hueco": "□", "huecos": ["□" + marca, None]},
                ])
                stats = {"filled": 0, "missing": 0}
                fill_markers_everywhere(doc, {"tomador": {"origen_fondos": _h(origen)}}, stats)
                sdt = controles(doc.element.body)[0]
                self.assertEqual(control_texto(sdt), nativo)
                checked = next(sdt.iter(f"{{{W14}}}checked"))
                self.assertEqual(checked.get(f"{{{W14}}}val"), activo)
                self.assertIsNone(sdt.find(f"{qn('w:sdtPr')}/{qn('w:tag')}"))
                self.assertEqual(linea.text, f"Giro {literal}\tOtra opción □")
                self.assertEqual(stats, {"filled": 2, "missing": 0})

    def test_el_marcador_reemplaza_el_aviso(self):
        sdt = controles(marcado().element.body)[0]
        self.assertEqual(control_texto(sdt), "{{representante.nombre}}")
        self.assertIsNone(sdt.find(qn("w:sdtPr")).find(qn("w:showingPlcHdr")))
        run = sdt.find(qn("w:sdtContent")).find(qn("w:r"))

        self.assertIsNone(run.find(qn("w:rPr")).find(qn("w:rStyle")))
        self.assertEqual(run.find(qn("w:rPr")).find(qn("w:sz")).get(qn("w:val")), "20")

    def test_fuente_pt_fija_el_tamano(self):
        sdt = controles(marcado().element.body)[2]
        run = next(sdt.iter(qn("w:r")))
        self.assertEqual(run.find(qn("w:rPr")).find(qn("w:sz")).get(qn("w:val")), "16")

    def test_alias_distinto_falla(self):
        with self.assertRaises(ValueError):
            apply_docx(documento(), [dict(MARCAS[0], alias="Otro")])

    def test_una_casilla_no_lleva_texto(self):
        with self.assertRaises(ValueError):
            apply_docx(documento(), [{"tipo": "control", "indice": 1, "texto": "{{x.y}}"}])

    def test_extract_docx_da_las_marcas_control(self):
        buf = io.BytesIO()
        marcado().save(buf)
        ruta = Path(__file__).parent / "_tmp_controles.docx"
        ruta.write_bytes(buf.getvalue())
        try:
            marcas = [m for m in extract_docx(ruta) if m["tipo"] == "control"]
        finally:
            ruta.unlink()
        self.assertEqual([(m["indice"], m.get("alias"), m["texto"]) for m in marcas],
                         [(m["indice"], m.get("alias"), m["texto"]) for m in MARCAS])


class LlenadoDeControles(unittest.TestCase):

    def setUp(self):
        self.doc = marcado()
        self.stats = {"filled": 0, "missing": 0}
        fill_markers_everywhere(self.doc, DATOS, self.stats)
        self.sdts = controles(self.doc.element.body)

    def test_llena_y_cuenta(self):
        self.assertEqual(control_texto(self.sdts[0]), "PERSONA DE PRUEBA")

        self.assertEqual(self.stats, {"filled": 5, "missing": 0})

    def test_el_parrafo_y_su_control_no_se_mezclan(self):
        p = self.doc.paragraphs[0]
        self.assertEqual("".join(r.text for r in p.runs), "Yo,  declaro EMPRESA DE PRUEBA S.A.C.")
        self.assertEqual(control_texto(self.sdts[1]), "☐")

    def test_la_lista_toma_su_opcion(self):
        self.assertEqual(control_texto(self.sdts[3]), "Casado")
        self.assertEqual(control_texto(self.sdts[4]), "Sociedad de Gananciales")

    def test_la_fecha_queda_para_el_selector(self):
        self.assertEqual(control_texto(self.sdts[2]), "03/05/1980")
        fecha = self.sdts[2].find(qn("w:sdtPr")).find(qn("w:date"))
        self.assertEqual(fecha.get(qn("w:fullDate")), "1980-05-03T00:00:00Z")

    def test_sin_dato_cuenta_falta(self):
        doc = marcado()
        stats = {"filled": 0, "missing": 0}
        fill_markers_everywhere(doc, {}, stats)
        self.assertEqual(stats["missing"], 5)


class OpcionDeLista(unittest.TestCase):

    def setUp(self):
        self.civil, self.regimen = controles(documento().element.body)[3:5]

    def test_genero_y_tildes_no_importan(self):
        self.assertEqual(opcion_de_lista(self.civil, "SOLTERA"), "Soltero")
        self.assertEqual(opcion_de_lista(self.regimen, "SEPARACION DE PATRIMONIOS"),
                         "Separación de Patrimonios")

    def test_sin_coincidencia_queda_tal_cual(self):
        self.assertEqual(opcion_de_lista(self.civil, "CONVIVIENTE"), "CONVIVIENTE")
        self.assertEqual(opcion_de_lista(self.civil, ""), "")


class VerificacionDeControles(unittest.TestCase):

    def _check(self, marca):
        buf = io.BytesIO()
        documento().save(buf)
        ruta = Path(__file__).parent / "_tmp_verifica_controles.docx"
        ruta.write_bytes(buf.getvalue())
        try:
            return [h["problema"] for h in check_docx({"marcas": [marca]}, ruta)]
        finally:
            ruta.unlink()

    def test_control_correcto_sin_hallazgos(self):
        self.assertEqual(self._check(MARCAS[2]), [])

    def test_alias_distinto(self):
        self.assertEqual(self._check(dict(MARCAS[0], alias="Otro")), ["CONTROL_DISTINTO"])

    def test_casilla(self):
        self.assertEqual(self._check({"tipo": "control", "indice": 1, "texto": "x"}),
                         ["CONTROL_DISTINTO"])

    def test_indice_inexistente(self):
        self.assertEqual(self._check({"tipo": "control", "indice": 9, "texto": "x"}),
                         ["FUERA_DE_RANGO"])

    def test_celda_que_es_control(self):
        marca = {"tipo": "celda", "tabla": 0, "fila": 0, "col": 2, "texto": "{{a.b}}"}
        self.assertEqual(self._check(marca), ["CONTROL_DISTINTO"])

    def test_reemplaza_un_texto_impreso(self):
        marca = {"tipo": "celda", "tabla": 0, "fila": 0, "col": 1, "texto": ""}
        self.assertEqual(self._check(marca), ["PISA_TEXTO"])
        self.assertEqual(self._check(dict(marca, reemplaza="DNI")), [])
        self.assertEqual(self._check(dict(marca, reemplaza="SI")), ["PISA_TEXTO"])

    def test_celda_normal_de_la_fila(self):
        marca = {"tipo": "celda", "tabla": 0, "fila": 0, "col": 1, "texto": "DNI {{a.b}}"}
        self.assertEqual(self._check(marca), [])


if __name__ == "__main__":
    unittest.main()
