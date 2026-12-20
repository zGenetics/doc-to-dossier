import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import docx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import estado_plantillas
import insert_markers
from _templates import anotar_huella, huella_receta, leer_huellas

RECETA = {"aseguradora": "ASEG", "template": "Formato.docx", "nombre_corto": "Formato",
          "marcas": [{"tipo": "celda", "tabla": 0, "fila": 0, "col": 1,
                      "texto": "RUC: {{tomador.ruc}}"}]}


def docx_con_tabla(path: Path, filas=1):
    d = docx.Document()
    t = d.add_table(rows=filas, cols=2)
    t.cell(0, 0).text = "RUC"
    d.save(str(path))


class Huellas(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "plantillas"
        self.recetas = Path(self.tmp.name) / "marcadores"
        (self.root / "ASEG" / "original").mkdir(parents=True)
        (self.recetas / "ASEG").mkdir(parents=True)
        docx_con_tabla(self.root / "ASEG" / "original" / "Formato.docx")
        self.receta = self.recetas / "ASEG" / "Formato.json"
        self.escribir_receta(RECETA)

    def escribir_receta(self, doc):
        self.receta.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def regenerar(self):
        return insert_markers.run(SimpleNamespace(
            from_template=None, out=None, recipe=str(self.recetas / "ASEG"),
            templates_root=str(self.root)))

    def estado(self, aseguradora=None):
        return estado_plantillas.run(SimpleNamespace(
            templates_root=str(self.root), recipes=str(self.recetas), aseguradora=aseguradora))

    def fila(self):
        r = self.estado()
        self.assertEqual(len(r["recetas"]), 1)
        return r, r["recetas"][0]

    def test_sin_salida(self):
        r, f = self.fila()
        self.assertEqual(f["estado"], "sin_salida")
        self.assertFalse(r["ok"])
        self.assertEqual(r["originales_sin_receta"], [])

    def test_regenerar_deja_huella_y_queda_al_dia(self):
        self.assertTrue(self.regenerar()["ok"])
        huellas = leer_huellas(self.root / "ASEG" / "con_marcadores")
        h = huellas["Formato.docx"]
        self.assertEqual(h["receta"], "Formato.json")
        self.assertEqual(h["original"], "Formato.docx")
        self.assertEqual(len(h["original_sha256"]), 64)
        self.assertEqual(h["receta_sha256"], huella_receta(RECETA))
        self.assertEqual(h["marcas"], 1)
        r, f = self.fila()
        self.assertEqual(f["estado"], "al_dia")
        self.assertTrue(r["ok"])
        self.assertEqual(r["resumen"], {"al_dia": 1})
        self.assertEqual(len(f["original_sha256"]), 12)

    def test_regenerar_dos_veces_deja_el_mismo_archivo_de_huellas(self):
        self.regenerar()
        antes = (self.root / "ASEG" / "con_marcadores" / "_huellas.json").read_bytes()
        self.regenerar()
        self.assertEqual(antes, (self.root / "ASEG" / "con_marcadores" / "_huellas.json").read_bytes())

    def test_original_cambiado(self):
        self.regenerar()
        docx_con_tabla(self.root / "ASEG" / "original" / "Formato.docx", filas=2)
        r, f = self.fila()
        self.assertEqual(f["estado"], "desfasada")
        self.assertIn("original cambio", f["detalle"])
        self.assertNotIn("receta", f["detalle"])
        self.assertFalse(r["ok"])

    def test_receta_cambiada(self):
        self.regenerar()
        nueva = dict(RECETA, marcas=RECETA["marcas"] + [
            {"tipo": "celda", "tabla": 0, "fila": 0, "col": 0, "texto": "RUC {{tomador.dni}}"}])
        self.escribir_receta(nueva)
        r, f = self.fila()
        self.assertEqual(f["estado"], "desfasada")
        self.assertIn("receta cambio", f["detalle"])

    def test_editar_el_comentario_de_la_receta_no_desfasa(self):
        self.regenerar()
        self.escribir_receta(dict(RECETA, _comentario="una nota", nombre_corto="Otro"))
        _, f = self.fila()
        self.assertEqual(f["estado"], "al_dia")

    def test_salida_sin_huella(self):
        self.regenerar()
        (self.root / "ASEG" / "con_marcadores" / "_huellas.json").unlink()
        r, f = self.fila()
        self.assertEqual(f["estado"], "sin_huella")
        self.assertTrue(r["ok"], "sin_huella informa, no rompe")

    def test_original_desaparecido(self):
        self.regenerar()
        (self.root / "ASEG" / "original" / "Formato.docx").unlink()
        r, f = self.fila()
        self.assertEqual(f["estado"], "sin_original")
        self.assertFalse(r["ok"])

    def test_originales_sin_receta_y_salidas_huerfanas(self):
        self.regenerar()
        docx_con_tabla(self.root / "ASEG" / "original" / "Otro.docx")
        docx_con_tabla(self.root / "ASEG" / "original" / "_borrador.docx")
        (self.root / "ASEG" / "original" / "Viejo.doc").write_bytes(b"x")
        docx_con_tabla(self.root / "ASEG" / "con_marcadores" / "Huerfano.docx")
        r = self.estado()
        self.assertEqual(r["originales_sin_receta"], ["ASEG/Otro.docx"])
        self.assertEqual(r["salidas_huerfanas"], ["ASEG/Huerfano.docx"])
        self.assertTrue(r["ok"])

    def test_receta_manual(self):
        manual = dict(RECETA, template="Manual.docx", marcado="manual",
                      marcas=[{"tipo": "cuadro_texto", "indice": 0, "texto": "{{tomador.ruc}}"}])
        self.receta.unlink()
        (self.recetas / "ASEG" / "Manual.json").write_text(json.dumps(manual), encoding="utf-8")
        r = self.estado()
        self.assertEqual(r["recetas"][0]["estado"], "sin_salida")
        (self.root / "ASEG" / "con_marcadores").mkdir()
        docx_con_tabla(self.root / "ASEG" / "con_marcadores" / "Manual.docx")
        r = self.estado()
        self.assertEqual(r["recetas"][0]["estado"], "manual")
        self.assertTrue(r["ok"])

        insert_markers.run(SimpleNamespace(from_template=None, out=None,
                                           recipe=str(self.recetas / "ASEG"),
                                           templates_root=str(self.root)))
        self.assertEqual(self.estado()["recetas"][0]["estado"], "manual")
        anotar_huella(self.root / "ASEG" / "con_marcadores", "Manual.docx",
                      {"receta": "Manual.json", "manual": True, "receta_sha256": "otra"})
        f = self.estado()["recetas"][0]
        self.assertEqual(f["estado"], "desfasada")
        self.assertIn("from-template", f["detalle"])

    def test_filtro_por_aseguradora(self):
        self.regenerar()
        self.assertEqual(self.estado("OTRA")["recetas"], [])
        self.assertEqual(len(self.estado("ASEG")["recetas"]), 1)


if __name__ == "__main__":
    unittest.main()
