import logging
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import dump_client_text
import extract_client_data
from _ocr_cache import CacheOcr


class OcrFalso:

    def __init__(self, texto="TEXTO LEIDO", reintento="no_hacia_falta", error=None):
        self.texto, self.reintento, self.error = texto, reintento, error
        self.llamadas = 0

    def __call__(self, detalles: dict) -> str:
        self.llamadas += 1
        if self.error:
            raise self.error
        detalles.update({"rotacion": 90, "motor": "ppocrv6", "reintento": self.reintento})
        return self.texto


def cache(carpeta, **cambios) -> CacheOcr:
    config = {"lang": "spa", "tessdata_dir": None, "reintento_min_chars": 400,
              "tesseract_cmd": "tesseract", "poppler_bin": None, **cambios}
    return CacheOcr(carpeta, **config)


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        raiz = Path(self._td.name)
        self.dir_cache = raiz / "ocr"
        self.doc = raiz / "cliente" / "DNI.pdf"
        self.doc.parent.mkdir()
        self.doc.write_bytes(b"%PDF-1.4 contenido del documento")

    def tearDown(self):
        self._td.cleanup()


class Aciertos(Base):
    def test_la_segunda_lectura_no_llama_al_ocr_y_devuelve_lo_mismo(self):
        ocr = OcrFalso()
        d1, d2 = {}, {}
        t1 = cache(self.dir_cache).leer(self.doc, 3, d1, ocr)

        segunda = cache(self.dir_cache)
        t2 = segunda.leer(self.doc, 3, d2, ocr)
        self.assertEqual(ocr.llamadas, 1)
        self.assertEqual(t1, t2)
        self.assertEqual({k: d2[k] for k in ("rotacion", "motor")}, {"rotacion": 90, "motor": "ppocrv6"})
        self.assertEqual(segunda.aciertos, 1)

    def test_otra_unidad_del_mismo_documento_si_va_al_ocr(self):
        ocr = OcrFalso()
        c = cache(self.dir_cache)
        c.leer(self.doc, 1, {}, ocr)
        c.leer(self.doc, 2, {}, ocr)
        self.assertEqual(ocr.llamadas, 2)

    def test_la_clave_es_el_contenido_no_el_nombre_ni_la_carpeta(self):
        ocr = OcrFalso()
        cache(self.dir_cache).leer(self.doc, 1, {}, ocr)
        copia = self.doc.parent.parent / "otra carpeta" / "renombrado.pdf"
        copia.parent.mkdir()
        copia.write_bytes(self.doc.read_bytes())
        cache(self.dir_cache).leer(copia, 1, {}, ocr)
        self.assertEqual(ocr.llamadas, 1)

    def test_un_documento_cambiado_no_reutiliza_lo_leido(self):
        ocr = OcrFalso()
        cache(self.dir_cache).leer(self.doc, 1, {}, ocr)
        self.doc.write_bytes(b"%PDF-1.4 otra version del documento")
        cache(self.dir_cache).leer(self.doc, 1, {}, ocr)
        self.assertEqual(ocr.llamadas, 2)


class Firma(Base):
    def test_otra_configuracion_de_ocr_no_reutiliza_y_reemplaza(self):
        ocr = OcrFalso()
        cache(self.dir_cache).leer(self.doc, 1, {}, ocr)
        cache(self.dir_cache, lang="eng").leer(self.doc, 1, {}, ocr)
        cache(self.dir_cache, reintento_min_chars=0).leer(self.doc, 1, {}, ocr)
        self.assertEqual(ocr.llamadas, 3)

        cache(self.dir_cache).leer(self.doc, 1, {}, ocr)
        self.assertEqual(ocr.llamadas, 4)

    def test_los_dos_scripts_calculan_la_misma_firma_con_sus_defaults(self):
        argv_dump = ["dump", "--client-dir", "c", "--out-dir", "o", "--ocr-cache", str(self.dir_cache)]
        argv_extract = ["extract", "--client-dir", "c", "--out", "o.json", "--ocr-cache", str(self.dir_cache)]
        with mock.patch.object(sys, "argv", argv_dump):
            a = dump_client_text.parse_args()
        with mock.patch.object(sys, "argv", argv_extract):
            b = extract_client_data.parse_args()
        self.assertEqual(CacheOcr.desde_args(a, "tesseract").firma,
                         CacheOcr.desde_args(b, "tesseract").firma)


class LoQueNoSeGuarda(Base):
    def test_una_pagina_que_pedia_el_segundo_motor_y_no_lo_habia_se_relee(self):
        ocr = OcrFalso(texto="PER<<", reintento="sin_motor")
        cache(self.dir_cache).leer(self.doc, 1, {}, ocr)
        cache(self.dir_cache).leer(self.doc, 1, {}, ocr)
        self.assertEqual(ocr.llamadas, 2)

    def test_una_excepcion_se_propaga_y_no_se_guarda(self):
        roto = OcrFalso(error=RuntimeError("poppler"))
        with self.assertRaises(RuntimeError):
            cache(self.dir_cache).leer(self.doc, 1, {}, roto)
        ocr = OcrFalso()
        cache(self.dir_cache).leer(self.doc, 1, {}, ocr)
        self.assertEqual(ocr.llamadas, 1)

    def test_un_json_danado_se_descarta_y_se_sigue(self):
        ocr = OcrFalso()
        c = cache(self.dir_cache)
        c.leer(self.doc, 1, {}, ocr)
        for archivo in self.dir_cache.glob("*.json"):
            archivo.write_text("{roto", encoding="utf-8")
        with self.assertLogs(level=logging.WARNING):
            texto = cache(self.dir_cache).leer(self.doc, 1, {}, ocr)
        self.assertEqual((texto, ocr.llamadas), ("TEXTO LEIDO", 2))

    def test_sin_carpeta_siempre_va_al_ocr_y_no_escribe_nada(self):
        ocr = OcrFalso()
        c = cache(None)
        c.leer(self.doc, 1, {}, ocr)
        c.leer(self.doc, 1, {}, ocr)
        self.assertEqual((ocr.llamadas, c.aciertos), (2, 0))
        self.assertFalse(self.dir_cache.exists())


class Plan(Base):
    def test_guardadas_cuenta_solo_lo_de_esta_firma(self):
        ocr = OcrFalso()
        cache(self.dir_cache).leer(self.doc, 1, {}, ocr)
        cache(self.dir_cache).leer(self.doc, 2, {}, ocr)
        self.assertEqual(cache(self.dir_cache).guardadas(self.doc, [1, 2, 3]), 2)
        self.assertEqual(cache(self.dir_cache, lang="eng").guardadas(self.doc, [1, 2, 3]), 0)
        self.assertEqual(cache(None).guardadas(self.doc, [1, 2, 3]), 0)

    def test_guardado_lee_sin_hacer_ocr_ni_escribir(self):
        ocr = OcrFalso()
        cache(self.dir_cache).leer(self.doc, 1, {}, ocr)
        c = cache(self.dir_cache)
        self.assertIsNotNone(c.guardado(self.doc, 1))
        self.assertIsNone(c.guardado(self.doc, 2))
        self.assertEqual(cache(self.dir_cache).guardadas(self.doc, [2]), 0)
        self.assertEqual(ocr.llamadas, 1)
        self.assertIsNone(cache(None).guardado(self.doc, 1))


if __name__ == "__main__":
    unittest.main()
