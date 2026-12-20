import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from seleccionar_paginas import es_dni, seleccionar


def volcado(raiz: Path, docs: dict[str, list[str]]) -> None:
    index = []
    for i, (nombre, paginas) in enumerate(docs.items()):
        txt = f"d{i}.txt"
        (raiz / txt).write_text("".join(f"=== PAGINA {n} ===\n{p}\n" for n, p in enumerate(paginas, 1)), encoding="utf-8")
        index.append({"file": nombre, "txt": txt, "pages_total": len(paginas)})
    (raiz / "index.json").write_text(json.dumps({"documentos": index}), encoding="utf-8")


def paginas_de(resultado, nombre):
    return next(d for d in resultado["documentos"] if d["file"] == nombre)


class DocumentosEnteros(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.raiz = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_dni_legalizado_entra_entero_aunque_el_presupuesto_este_justo(self):

        largo = ["representante legal con domicilio y correo " * 12 for _ in range(8)]
        volcado(self.raiz, {"Vigencia de poder.pdf": largo,
                            "DNI representante ficticio - legalizado.pdf": ["X" * 600, "ESTA CARILLA ESTA EN BLANCO"]})
        r = seleccionar(self.raiz, ["representante.dni"], max_chars=1200)
        self.assertEqual(paginas_de(r, "DNI representante ficticio - legalizado.pdf")["paginas"], [1, 2])
        self.assertLessEqual(r["caracteres"], 1200)

    def test_documento_corto_que_no_cabe_no_entra_a_medias(self):
        volcado(self.raiz, {"Carta corta.pdf": ["domicilio " * 40, "correo"]})
        r = seleccionar(self.raiz, [], max_chars=100)
        doc = paginas_de(r, "Carta corta.pdf")
        self.assertEqual(doc["paginas"], [])
        self.assertIn("no incluido entero por presupuesto", doc["motivo"])

    def test_dni_por_nombre_o_por_texto(self):
        self.assertTrue(es_dni("DNI Dato Ficticio.pdf", ""))
        self.assertTrue(es_dni("copia.pdf", "REPÚBLICA DEL PERÚ DOCUMENTO NACIONAL DE IDENTIDAD"))
        self.assertFalse(es_dni("Condiciones.pdf", "el adenda indica"))


if __name__ == "__main__":
    unittest.main()
