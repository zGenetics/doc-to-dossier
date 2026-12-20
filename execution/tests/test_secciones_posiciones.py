import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _secciones import caratulas_blancas, es_caratula_blanca, titulo_blanca
import separar_oferta as cli


def linea(t, y0, y1, x0=0.2, x1=0.8):
    return dict(t=t, alto=y1-y0, x0=x0, x1=x1, y0=y0, y1=y1)


class TitulosBlancos(unittest.TestCase):
    def test_sello_variable_mismo_tamano_no_entra_en_el_titulo(self):
        completas = {2: [linea("FICHA RUC", .25, .31), linea("RU03", .50, .56, .7, .9)],
                     8: [linea("VIGENCIA DE PODER", .3, .36), linea("AUC 20XX", .51, .57, .68, .94)]}
        self.assertEqual(caratulas_blancas({}, completas), {2: "FICHA RUC", 8: "VIGENCIA DE PODER"})

    def test_sello_mas_grande_no_descarta_titulo(self):
        ls = [linea("CONTRATO DE OBRA", .3, .34), linea("SELLO VARIABLE", .7, .79)]
        self.assertTrue(es_caratula_blanca(ls, set()))
        self.assertEqual(titulo_blanca(ls, set()), "CONTRATO DE OBRA")

    def test_sello_no_convierte_texto_normal_en_caratula(self):
        ls = [linea("Información del postor", .2, .22), linea("SELLO GRANDE", .52, .61, .7, .9)]
        self.assertFalse(es_caratula_blanca(ls, set()))

    def test_membrete_folio_y_sello_inferior_fuera_del_titulo(self):
        ls = [linea("MEMBRETE", .01, .06), linea("REQUISITOS DE CALIFICACIÓN", .25, .3),
              linea("Página 18", .4, .45), linea("SELLO INFERIOR", .7, .75)]
        self.assertEqual(titulo_blanca(ls, set()), "REQUISITOS DE CALIFICACIÓN")

    def test_subtitulo_centrado_se_conserva(self):
        ls = [linea("CONTRATO DE OBRA", .3, .35), linea("MEJORAMIENTO DEL SERVICIO", .50, .54, .12, .88)]
        self.assertEqual(titulo_blanca(ls, set()), "CONTRATO DE OBRA MEJORAMIENTO DEL SERVICIO")

    def test_titulo_repetido_no_se_confunde_con_sello(self):
        completas = {n: [linea("CONTRATO DE OBRA", .25, .30), linea(f"RU0{n}", .51, .56, .7, .9)] for n in (2, 6)}
        self.assertEqual(caratulas_blancas({}, completas), {2: "CONTRATO DE OBRA", 6: "CONTRATO DE OBRA"})

    def test_solo_sello_o_pagina_vacia_no_es_caratula(self):
        self.assertFalse(es_caratula_blanca([linea("RU03", .51, .6, .7, .9)], set()))
        self.assertFalse(es_caratula_blanca([], set()))

    def test_texto_vertical_de_diploma_no_es_titulo_grande(self):
        ls = [linea("REPÚBLICA DEL PERÚ", .28, .70, .07, .14),
              linea("A NOMBRE DE LA NACIÓN", .31, .61, .32, .37),
              linea("Cusco", .12, .16, .65, .68)]
        self.assertFalse(es_caratula_blanca(ls, set()))
        self.assertEqual(titulo_blanca(ls, set()), "")

    def test_ultima_linea_dentro_de_zona_no_se_corta_por_su_centro(self):
        ls = [linea("ESPECIALISTA EN", .41, .455), linea("MONTAJE DE", .47, .515),
              linea("ESTRUCTURAS", .535, .58), linea("METÁLICAS", .602, .644),
              linea("SELLO VARIABLE", .84, .90, .70, .92)]
        self.assertEqual(titulo_blanca(ls, set()), "ESPECIALISTA EN MONTAJE DE ESTRUCTURAS METÁLICAS")


class CachePosiciones(unittest.TestCase):
    def test_coordenadas_normalizadas_y_orden_lectura(self):
        cajas = [([[100, 500], [350, 500], [350, 550], [100, 550]], "SEGUNDA"),
                 ([[100, 200], [350, 200], [350, 250], [100, 250]], "PRIMERA")]
        ls = cli.a_lineas(cajas, 1000, ancho=500)
        self.assertEqual([l["t"] for l in ls], ["PRIMERA", "SEGUNDA"])
        self.assertEqual(ls[0]["x0"], .2)
        self.assertEqual(ls[0]["y0"], .2)
        self.assertEqual(ls[0]["alto"], .05)

    def test_migracion_selectiva_se_guarda_y_no_se_repite(self):
        from PIL import Image
        antigua = [{"t": "FICHA RUC", "alto": .05}]
        moderna = [linea("CONTRATO", .25, .3)]
        cache = {"tercio": {"2": copy.deepcopy(antigua)}, "medidas": [{"pagina": 2}],
                 "caratula": {"5": "sin cambiar"}, "completa": {"1": copy.deepcopy(antigua), "2": antigua, "5": moderna}}
        otras = copy.deepcopy({k: cache[k] for k in ("tercio", "medidas", "caratula")})
        with tempfile.TemporaryDirectory() as d:
            f = Path(d)/"p-2.png"; Image.new("RGB", (500, 1000), "white").save(f)
            guardados = []
            with patch.object(cli, "renderizar", return_value=[f]) as render, patch.object(cli, "leer", return_value=(
                    [([[100, 200], [350, 200], [350, 250], [100, 250]], "FICHA RUC")], 1000, 500)) as leer:
                cli.actualizar_posiciones("oferta.pdf", "poppler", cache, lambda: guardados.append(copy.deepcopy(cache)))
                self.assertEqual(render.call_args.args[3:5], (2, 2))
                self.assertEqual(leer.call_count, 1)
                self.assertEqual(len(guardados), 1)
                cli.actualizar_posiciones("oferta.pdf", "poppler", cache, lambda: self.fail("No debe guardar de nuevo"))
                self.assertEqual(leer.call_count, 1)
        self.assertEqual(cache["completa"]["1"], [{"t": "FICHA RUC", "alto": .05}])
        self.assertEqual(cache["completa"]["5"], moderna)
        self.assertEqual({k: cache[k] for k in otras}, otras)

    def test_interrupcion_preserva_el_avance_y_reanuda_solo_pendiente(self):
        from PIL import Image
        cache = {"completa": {"2": [{"t": "A", "alto": .05}], "3": [{"t": "B", "alto": .05}]}}
        cajas = [([[100, 200], [350, 200], [350, 250], [100, 250]], "CONTRATO")]
        with tempfile.TemporaryDirectory() as d:
            f = Path(d)/"p.png"; Image.new("RGB", (500, 1000), "white").save(f)
            guardados = []
            with patch.object(cli, "renderizar", return_value=[f]), patch.object(cli, "leer", side_effect=[(cajas, 1000, 500), RuntimeError("interrumpido")]):
                with self.assertRaisesRegex(RuntimeError, "interrumpido"):
                    cli.actualizar_posiciones("oferta.pdf", "poppler", cache, lambda: guardados.append(copy.deepcopy(cache)))
            self.assertEqual(len(guardados), 1)
            reiniciada = guardados[0]
            with patch.object(cli, "renderizar", return_value=[f]) as render, patch.object(cli, "leer", return_value=(cajas, 1000, 500)):
                cli.actualizar_posiciones("oferta.pdf", "poppler", reiniciada, lambda: None)
                self.assertEqual(render.call_count, 1)
                self.assertEqual(render.call_args.args[3:5], (3, 3))


if __name__ == "__main__": unittest.main()
