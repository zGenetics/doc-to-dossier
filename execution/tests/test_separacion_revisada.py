import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _expediente_zip as ez


class SeparacionRevisadaTests(unittest.TestCase):
    def setUp(self):
        self.source = Path('originales/oferta.pdf')
        self.originals = [{'archivo': 'oferta.pdf', 'origen': self.source}]
        self.entries = [{'fuente': self.source, 'destino': '03 Legal/mixto.pdf'},
                        {'origen': self.source, 'destino': 'oferta.pdf'},
                        {'origen': Path('solicitud.pdf'), 'destino': '02 Formatos/solicitud.pdf'}]
        self.plan = {'formato': 'separacion-revisada-1', 'documentos': [{
            'archivo': 'oferta.pdf', 'sha256': 'huella',
            'entero': {'destino': 'oferta.pdf', 'carpeta': None},
            'recortes': [{'desde': 2, 'hasta': 3, 'destino': '03 Legal/A/Ficha.pdf',
                          'carpeta': '03 Legal', 'de': 'A'}]}]}

    def apply(self):
        return ez.aplicar_separacion_revisada(self.entries, self.originals, self.plan,
            {'oferta.pdf': 4}, {str(self.source): 'huella'})

    def test_conserva_original_y_formato_y_sustituye_solo_recorte(self):
        result = self.apply()
        self.assertEqual(len(result), 3)
        self.assertNotIn('03 Legal/mixto.pdf', [e['destino'] for e in result])
        self.assertTrue(any(e.get('origen') == self.source for e in result))
        cut = next(e for e in result if e.get('fuente'))
        self.assertEqual((cut['desde'], cut['hasta'], cut['de']), (2, 3, 'A'))

    def test_no_acepta_original_modificado(self):
        self.plan['documentos'][0]['sha256'] = 'otra'
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.apply()

    def test_no_acepta_rangos_fuera_del_pdf_o_no_enteros(self):
        original = copy.deepcopy(self.plan)
        for start, end in [(0, 1), (3, 2), (1, 5), (True, 2), (1, 2.0)]:
            with self.subTest(start=start, end=end):
                self.plan = copy.deepcopy(original)
                self.plan['documentos'][0]['recortes'][0].update(desde=start, hasta=end)
                with self.assertRaisesRegex(ValueError, 'Rango'):
                    self.apply()

    def test_no_acepta_rutas_fuera_del_zip(self):
        for path in ['../ficha.pdf', '/ficha.pdf', 'C:/ficha.pdf']:
            with self.subTest(path=path):
                self.plan['documentos'][0]['entero']['destino'] = path
                with self.assertRaises(ValueError):
                    self.apply()

    def test_no_acepta_destino_repetido_ni_por_mayusculas(self):
        self.plan['documentos'][0]['entero']['destino'] = '02 FORMATOS/SOLICITUD.PDF'
        with self.assertRaisesRegex(ValueError, 'repetidos'):
            self.apply()

    def test_exige_copia_integra(self):
        del self.plan['documentos'][0]['entero']
        with self.assertRaisesRegex(ValueError, 'Destino'):
            self.apply()

    def test_admite_recorte_revisado_sin_mandar_original_al_zip(self):
        self.plan['documentos'][0]['conservar_original'] = False
        self.plan['documentos'][0].pop('entero')
        omitidos = set()
        result = ez.aplicar_separacion_revisada(self.entries, self.originals, self.plan,
            {'oferta.pdf': 4}, {str(self.source): 'huella'}, omitidos=omitidos)
        self.assertEqual(omitidos, {str(self.source)})
        self.assertNotIn(self.source, [e.get('origen') for e in result])
        self.assertEqual([e['destino'] for e in result if e.get('fuente')], ['03 Legal/A/Ficha.pdf'])

    def test_rechaza_original_desconocido(self):
        self.plan['documentos'][0]['archivo'] = 'otro.pdf'
        with self.assertRaisesRegex(ValueError, 'desconocido'):
            self.apply()

    def test_rechaza_asociacion_a_obra_desconocida(self):
        self.plan['documentos'][0]['recortes'][0]['obra'] = 'no existe'
        with self.assertRaisesRegex(ValueError, 'Obra'):
            self.apply()


if __name__ == '__main__':
    unittest.main()
