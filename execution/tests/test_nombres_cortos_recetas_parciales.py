import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import generar_entrega

INSURER = "ASEGURADORA_FICTICIA"


def _asignacion(id_, template):
    return {"id": id_, "insurer": INSURER, "template": template, "scope": "tomador"}


def _receta(carpeta, template, nombre_corto=None):
    doc = {"salida": f"{template}.docx"}
    if nombre_corto:
        doc["nombre_corto"] = nombre_corto
    ruta = Path(carpeta) / INSURER
    ruta.mkdir(parents=True, exist_ok=True)
    (ruta / f"{template}.json").write_text(json.dumps(doc), encoding="utf-8")


class NombresCortosRecetasParciales(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_no_pedida_sin_receta_no_falla_y_queda_sin_nombre_corto(self):
        _receta(self.dir, "Solicitud", "SolicitudCorta")
        manifiesto = [_asignacion("A1", "Solicitud"), _asignacion("A2", "Declaracion")]
        with self.assertLogs("generar_entrega", level="WARNING") as cap:
            salida = generar_entrega._con_nombre_corto(manifiesto, ["A1"], self.dir)
        self.assertEqual(salida[0]["nombre_corto"], "SolicitudCorta")
        self.assertNotIn("nombre_corto", salida[1])
        self.assertEqual(salida[1]["template"], "Declaracion")
        self.assertTrue(any("A2" in linea for linea in cap.output))

    def test_pedida_sin_receta_falla(self):
        _receta(self.dir, "Solicitud", "SolicitudCorta")
        manifiesto = [_asignacion("A1", "Solicitud"), _asignacion("A2", "Declaracion")]
        with self.assertRaises(ValueError):
            generar_entrega._con_nombre_corto(manifiesto, ["A2"], self.dir)

    def test_con_receta_las_dos_reciben_nombre_corto(self):
        _receta(self.dir, "Solicitud", "SolicitudCorta")
        _receta(self.dir, "Declaracion", "DeclaracionCorta")
        manifiesto = [_asignacion("A1", "Solicitud"), _asignacion("A2", "Declaracion")]
        salida = generar_entrega._con_nombre_corto(manifiesto, ["A1", "A2"], self.dir)
        self.assertEqual([a["nombre_corto"] for a in salida],
                         ["SolicitudCorta", "DeclaracionCorta"])


if __name__ == "__main__":
    unittest.main()
