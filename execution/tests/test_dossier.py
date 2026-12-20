import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from examples.crear_demo import crear


class Flujo(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory())) / "demo"

    def ejecutar(self, estado, *args, salida="resultado"):
        res = subprocess.run(
            [sys.executable, ROOT / "execution/dossier.py", "entrada", "--perfil", "perfil.json",
             "--formatos", "formatos", "--salida", salida, *args],
            cwd=self.dir, capture_output=True, encoding="utf-8")
        self.assertEqual(res.returncode, estado, res.stdout + res.stderr)
        self.assertIn("estado", json.loads(res.stdout))
        return self.dir / salida

    def test_evidencias_y_entrega(self):
        crear(self.dir)
        out = self.ejecutar(0)
        datos = json.loads((out / "datos.json").read_bytes())
        self.assertEqual(len(datos["caso"]["referencia"]["evidences"]), 2)
        with ZipFile(out / "expediente.zip") as z:
            self.assertEqual(set(z.namelist()), {"indice.txt", "formatos/ficha.docx",
                                                "formatos/control.xlsx"})
            with z.open("formatos/ficha.docx") as f:
                self.assertEqual(Document(f).paragraphs[1].text, "Referencia: DEMO-42")
            with z.open("formatos/control.xlsx") as f:
                self.assertEqual(load_workbook(f).active["B2"].value, "Biblioteca de prueba")
        self.ejecutar(1)
        self.assertTrue((out / "expediente.zip").is_file())

    def test_conflicto_y_decision(self):
        crear(self.dir, conflicto=True)
        out = self.ejecutar(3)
        self.assertFalse((out / "expediente.zip").exists())
        revision = json.loads((out / "revision.json").read_bytes())
        opciones = json.loads((out / "candidatos.json").read_bytes())
        clave = "caso.referencia"
        candidato = next(c for c in opciones["fields"][clave]["candidates"]
                         if c["value"] == "DEMO-99")
        revision["seleccion"][clave] = candidato["id"]
        (self.dir / "decision.json").write_text(json.dumps(revision), encoding="utf8")
        resultado = self.ejecutar(0, "--decisiones", "decision.json", salida="final")
        self.assertEqual(load_workbook(resultado / "formatos/control.xlsx").active["A2"].value,
                         "DEMO-99")
        (self.dir / "entrada/nuevo.txt").write_text("Referencia: DEMO-10", encoding="utf8")
        self.ejecutar(1, "--decisiones", "decision.json", salida="otro")

    def test_duplicados_y_originales(self):
        crear(self.dir)
        shutil.copy(self.dir / "entrada/detalle.xlsx", self.dir / "entrada/duplicado.xlsx")
        out = self.ejecutar(0, "--incluir-originales")
        with ZipFile(out / "expediente.zip") as z:
            self.assertEqual(len([n for n in z.namelist() if n.startswith("originales/")]), 2)
        self.assertEqual(len(json.loads((out / "inventario.json").read_bytes())["duplicados"]), 1)

    def test_entrada_vacia(self):
        crear(self.dir)
        (self.dir / "entrada").rename(self.dir / "otra")
        (self.dir / "entrada").mkdir()
        self.assertFalse(self.ejecutar(1).exists())

    def test_una_copia_no_cuenta_como_segunda_fuente(self):
        crear(self.dir)
        (self.dir / "entrada/detalle.xlsx").unlink()
        shutil.copy(self.dir / "entrada/solicitud.docx", self.dir / "entrada/otra.docx")
        out = self.ejecutar(3)
        pendientes = json.loads((out / "revision.json").read_bytes())["pendientes"]
        self.assertEqual(pendientes["caso.referencia"], "fuentes insuficientes")
        self.assertEqual(pendientes["caso.unidades"], "sin coincidencias")

    def test_campo_sin_valor_en_formato(self):
        crear(self.dir)
        doc = Document()
        doc.add_paragraph("{{caso.inexistente}}")
        doc.save(self.dir / "formatos/incompleto.docx")
        self.assertFalse(self.ejecutar(1).exists())

    def test_pdf_con_texto(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        crear(self.dir)
        writer = PdfWriter()
        page = writer.add_blank_page(width=400, height=300)
        fuente = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F"): fuente})})
        contenido = DecodedStreamObject()
        contenido.set_data(b"BT /F 14 Tf 30 240 Td (Referencia: DEMO-42) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(contenido)
        writer.write(self.dir / "entrada/nota.pdf")
        out = self.ejecutar(0)
        datos = json.loads((out / "datos.json").read_bytes())
        self.assertEqual(len(datos["caso"]["referencia"]["evidences"]), 3)

    def test_empaquetador_sin_catalogo_de_recetas(self):
        sys.path.insert(0, str(ROOT / "execution"))
        try:
            from empaquetar_expediente import formatos_de
        finally:
            sys.path.pop(0)
        salida = self.dir / "formatos"
        local = salida / "LOCAL"
        local.mkdir(parents=True)
        doc = Document()
        doc.add_paragraph("Proyecto de prueba")
        doc.save(local / "Ficha.docx")
        archivos = formatos_de(salida, self.dir / "entrega.zip")
        self.assertEqual([a["resto"] for a in archivos], ["Ficha.docx"])
        self.assertEqual(archivos[0]["aseguradora"], "LOCAL")
