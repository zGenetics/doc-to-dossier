import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pypdf import PdfReader, PdfWriter
from preparar_proyecto import preparar


class ProyectoCompleto(unittest.TestCase):
    def fuentes(self, root):
        paths = []
        for i in range(4):
            path = root / f"fuente{i}.pdf"
            writer = PdfWriter()
            writer.add_blank_page(width=100+i, height=200+i)
            writer.write(path)
            paths.append(path)
        return {"buena_pro": paths[:1], "bases": paths[1:2], "oferta": paths[2:]}

    def test_tres_documentos_orden_fuentes_y_repeticion(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp);grupos = self.fuentes(root)
            antes = {p: p.read_bytes() for partes in grupos.values() for p in partes}
            salida = root / 'Proyecto'
            result = preparar(grupos, salida)
            self.assertTrue(result['oferta_completa'])
            self.assertEqual(len(list(salida.iterdir())), 3)
            oferta = PdfReader(salida / 'Oferta completa.pdf')
            self.assertEqual([float(p.mediabox.width) for p in oferta.pages], [102, 103])
            hashes = [a['sha256'] for a in result['archivos']]
            self.assertEqual(hashes, [a['sha256'] for a in preparar(grupos, salida)['archivos']])
            self.assertTrue(all(p.read_bytes() == datos for p, datos in antes.items()))

    def test_parcial_no_se_llama_completa(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            result = preparar(self.fuentes(root), root / 'Proyecto', True)
            self.assertFalse(result['oferta_completa'])
            self.assertTrue((root / 'Proyecto' / 'Oferta recibida - incompleta.pdf').exists())
            self.assertFalse((root / 'Proyecto' / 'Oferta completa.pdf').exists())

    def test_falta_o_duplicado_no_publica(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp);grupos = self.fuentes(root);dest = root / 'Proyecto'
            grupos['oferta'] = []
            with self.assertRaises(ValueError):preparar(grupos, dest)
            self.assertFalse(dest.exists())
            grupos['oferta'] = grupos['bases']
            with self.assertRaisesRegex(ValueError, 'duplicada'):preparar(grupos, dest)
            self.assertFalse(dest.exists())

    def test_no_borra_archivos_ajenos(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp);grupos = self.fuentes(root);dest = root / 'Proyecto';dest.mkdir()
            ajeno = dest / 'Anexo.pdf';ajeno.write_bytes(b'original')
            with self.assertRaisesRegex(ValueError, 'ajenos'):preparar(grupos, dest)
            self.assertEqual(ajeno.read_bytes(), b'original')
            self.assertEqual(len(list(dest.iterdir())), 1)


if __name__ == '__main__':unittest.main()
