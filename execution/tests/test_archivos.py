import io
import logging
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _archivos import escribir_json, leer_json_o_nada, progreso


LINEA_PROGRESO = re.compile(r" INFO Progreso (\w+): (\d+)/(\d+)$")


class EscrituraAtomica(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.ruta = Path(self._td.name) / "_ocr_cache.json"

    def tearDown(self):
        self._td.cleanup()

    def test_ida_y_vuelta_sin_temporal_sobrante(self):
        escribir_json(self.ruta, {"huella": "1-2", "tercio": {"1": ["SEÑORES"]}})
        self.assertEqual(leer_json_o_nada(self.ruta, logging.getLogger("t")), {"huella": "1-2", "tercio": {"1": ["SEÑORES"]}})
        self.assertEqual([p.name for p in Path(self._td.name).iterdir()], ["_ocr_cache.json"])

    def test_corte_a_mitad_de_escritura_conserva_el_anterior(self):

        escribir_json(self.ruta, {"huella": "vieja", "tercio": {}})
        original = Path.write_text

        def a_medias(self_path, texto, *a, **k):
            original(self_path, texto[: len(texto) // 2], *a, **k)
            raise KeyboardInterrupt

        with mock.patch.object(Path, "write_text", a_medias), self.assertRaises(KeyboardInterrupt):
            escribir_json(self.ruta, {"huella": "nueva", "tercio": {str(n): ["x" * 40] for n in range(50)}})
        self.assertEqual(leer_json_o_nada(self.ruta, logging.getLogger("t"))["huella"], "vieja")

    def test_json_danado_se_descarta_con_aviso(self):
        self.ruta.write_text('{"huella": "1-2", "tercio": {"1": [', encoding="utf-8")
        with self.assertLogs("t", level="WARNING") as aviso:
            self.assertIsNone(leer_json_o_nada(self.ruta, logging.getLogger("t")))
        self.assertIn("dañado", aviso.output[0])

    def test_inexistente_es_none_sin_aviso(self):
        self.assertIsNone(leer_json_o_nada(self.ruta, logging.getLogger("t")))


class Progreso(unittest.TestCase):
    def test_linea_con_el_formato_de_los_scripts(self):
        salida = io.StringIO()
        manejador = logging.StreamHandler(salida)
        manejador.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log = logging.getLogger("progreso-test")
        log.addHandler(manejador)
        log.setLevel(logging.INFO)
        try:
            progreso(log, "tercio", 50, 1124)
        finally:
            log.removeHandler(manejador)
        m = LINEA_PROGRESO.search(salida.getvalue().strip())
        self.assertIsNotNone(m, salida.getvalue())
        self.assertEqual(m.groups(), ("tercio", "50", "1124"))


if __name__ == "__main__":
    unittest.main()
