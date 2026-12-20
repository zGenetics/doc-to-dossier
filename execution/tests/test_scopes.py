import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import _scopes
from _scopes import (comprobar_existe, ident, partes, personas_de, participantes_de,
                     proyectar, raiz_canonica, valido, visible)


RUTAS = [
    "obra.denominacion",
    "beneficiario.nombre_entidad",
    "consorcio.razon_social",
    "participants.01_empresa.tomador.ruc",
    "participants.01_empresa.tomador.razon_social",
    "participants.01_empresa.representante.nombre",
    "participants.01_empresa.experiencia_ejecutadas",
    "participants.01_empresa.personas.rep_a.representante.nombre",
    "participants.01_empresa.personas.rep_a.representante.dni",
    "participants.01_empresa.personas.rep_b.representante.nombre",
    "participants.02_natural.tomador.nombre_natural",
    "participants.02_natural.tomador.dni",
]


class TestAmbitosValidos(unittest.TestCase):
    def test_los_cuatro_ambitos(self):
        for scope in ("tomador", "consorcio", "participant:01_empresa",
                      "persona:01_empresa/rep_a"):
            self.assertTrue(valido(scope), scope)

    def test_lo_que_no_es_un_ambito(self):
        for scope in ("", "participante:01", "persona:01_empresa", "otro", None):
            self.assertFalse(valido(scope), repr(scope))

    def test_partes_falla_ruidoso(self):
        with self.assertRaises(ValueError):
            partes("persona:sin_barra")

    def test_el_id_es_el_mismo_que_escribe_el_manifiesto(self):

        self.assertEqual(ident("participant:01_empresa", "DEMO", "Debida Diligencia"),
                         "participant_01_empresa_demo_debida_diligencia")


class TestAislamiento(unittest.TestCase):
    def proyeccion(self, scope):
        return proyectar(RUTAS, scope)

    def test_un_participante_no_ve_al_otro(self):

        p1 = self.proyeccion("participant:01_empresa")
        self.assertIn("tomador.ruc", p1)
        for origen in p1.values():
            self.assertNotIn("02_natural", origen)

        p2 = self.proyeccion("participant:02_natural")
        self.assertIn("tomador.dni", p2)
        self.assertNotIn("tomador.ruc", p2)

    def test_el_consorcio_no_toma_el_dato_de_ningun_miembro(self):
        p = self.proyeccion("consorcio")
        self.assertEqual(p.get("razon_social"), "consorcio.razon_social")
        for origen in p.values():
            self.assertFalse(origen.startswith("participants."), origen)

    def test_el_consorcio_no_hereda_el_ruc_aunque_le_falte(self):

        p = self.proyeccion("consorcio")
        self.assertNotIn("ruc", p)

    def test_todos_ven_lo_compartido(self):
        for scope in ("tomador", "consorcio", "participant:01_empresa",
                      "persona:01_empresa/rep_a"):
            p = proyectar(RUTAS, scope)
            self.assertEqual(p.get("obra.denominacion"), "obra.denominacion", scope)
            self.assertIn("beneficiario.nombre_entidad", p, scope)

    def test_el_ambito_historico_no_ve_participantes(self):
        p = self.proyeccion("tomador")
        for origen in p.values():
            self.assertFalse(origen.startswith("participants."), origen)


class TestPersonaDentroDeParticipante(unittest.TestCase):

    def test_cada_persona_se_proyecta_en_representante(self):
        rep_a = proyectar(RUTAS, "persona:01_empresa/rep_a")
        self.assertEqual(rep_a["representante.nombre"],
                         "participants.01_empresa.personas.rep_a.representante.nombre")
        self.assertIn("representante.dni", rep_a)

    def test_una_persona_no_ve_a_la_otra(self):
        rep_a = proyectar(RUTAS, "persona:01_empresa/rep_a")
        for origen in rep_a.values():
            self.assertNotIn("rep_b", origen)

    def test_la_persona_hereda_la_empresa_pero_no_su_representante_suelto(self):
        rep_a = proyectar(RUTAS, "persona:01_empresa/rep_a")

        self.assertEqual(rep_a["tomador.ruc"], "participants.01_empresa.tomador.ruc")

        self.assertNotEqual(rep_a["representante.nombre"],
                            "participants.01_empresa.representante.nombre")

    def test_el_participante_no_ve_a_sus_personas(self):

        p = proyectar(RUTAS, "participant:01_empresa")
        for origen in p.values():
            self.assertNotIn(".personas.", origen)


class TestListasYRutas(unittest.TestCase):
    def test_la_experiencia_del_participante_viaja_con_el(self):
        p = proyectar(RUTAS, "participant:01_empresa")
        self.assertEqual(p["experiencia_ejecutadas"],
                         "participants.01_empresa.experiencia_ejecutadas")

    def test_raiz_canonica_salta_los_prefijos(self):
        self.assertEqual(raiz_canonica("participants.01.tomador.ruc"), "tomador")
        self.assertEqual(raiz_canonica("participants.01.personas.rep_a.representante.dni"),
                         "representante")
        self.assertEqual(raiz_canonica("tomador.ruc"), "tomador")


class TestExistencia(unittest.TestCase):

    def test_un_participante_inventado_falla(self):
        with self.assertRaises(ValueError) as ctx:
            comprobar_existe("participant:03_fantasma", RUTAS)
        self.assertIn("03_fantasma", str(ctx.exception))

    def test_una_persona_inventada_falla(self):
        with self.assertRaises(ValueError):
            comprobar_existe("persona:01_empresa/fantasma", RUTAS)

    def test_los_ambitos_sin_participante_no_comprueban_nada(self):
        comprobar_existe("tomador", RUTAS)
        comprobar_existe("consorcio", RUTAS)

    def test_enumera_lo_que_si_hay(self):
        self.assertEqual(participantes_de(RUTAS), ["01_empresa", "02_natural"])
        self.assertEqual(personas_de(RUTAS, "01_empresa"), ["rep_a", "rep_b"])
        self.assertEqual(personas_de(RUTAS, "02_natural"), [])


class TestVisibleDevuelveLaRutaCanonica(unittest.TestCase):
    def test_la_ruta_llega_con_la_forma_que_pide_el_marcador(self):
        self.assertEqual(
            visible("participants.01.tomador.ruc", "participant:01"), "tomador.ruc")
        self.assertIsNone(visible("participants.02.tomador.ruc", "participant:01"))

    def test_el_namespace_consorcio_pierde_su_prefijo(self):
        self.assertEqual(visible("consorcio.razon_social", "consorcio"), "razon_social")

    def test_un_dato_del_consorcio_se_decide_con_su_ruta_de_expediente(self):

        self.assertEqual(_scopes.ruta_canonica("consorcio.tomador.ruc"), "tomador.ruc")
        self.assertEqual(_scopes.ruta_canonica("consorcio.representante.dni"), "representante.dni")
        self.assertEqual(_scopes.ruta_canonica("consorcio.nombre"), "consorcio.nombre")
        import _campos
        self.assertTrue(_campos.conocida("consorcio.tomador.ruc"))
        self.assertTrue(_campos.conocida("consorcio.nombre"))
        self.assertFalse(_campos.conocida("consorcio.tomador.inventado"))


if __name__ == "__main__":
    unittest.main()


class TestHerenciaDelRepresentanteComun(unittest.TestCase):

    RUTAS = ["consorcio.tomador.razon_social",
             "participants.A.tomador.ruc",
             "participants.A.tomador.telefono",
             "participants.A.tomador.dni",
             "participants.A.experiencia_ejecutadas",
             "participants.B.tomador.telefono"]

    def test_solo_los_campos_de_la_lista(self):
        self.assertEqual(_scopes.heredable("participants.A.tomador.telefono", "A"),
                         "tomador.telefono")
        self.assertIsNone(_scopes.heredable("participants.A.tomador.dni", "A"))

    def test_solo_del_participante_declarado(self):

        self.assertIsNone(_scopes.heredable("participants.B.tomador.telefono", "A"))

    def test_sin_declaracion_la_proyeccion_no_cambia(self):
        sin = _scopes.proyectar(self.RUTAS, "consorcio")
        self.assertNotIn("tomador.telefono", sin)

    def test_con_declaracion_entra_lo_de_la_lista_y_solo_eso(self):
        con = _scopes.proyectar(self.RUTAS, "consorcio", "A")
        self.assertEqual(con["tomador.telefono"], "participants.A.tomador.telefono")
        self.assertNotIn("tomador.dni", con)
        self.assertNotIn("experiencia_ejecutadas", con)

    def test_lo_propio_del_consorcio_no_se_pisa(self):
        rutas = self.RUTAS + ["consorcio.tomador.telefono"]
        con = _scopes.proyectar(rutas, "consorcio", "A")
        self.assertEqual(con["tomador.telefono"], "consorcio.tomador.telefono")

    def test_los_demas_ambitos_no_se_enteran(self):

        b = _scopes.proyectar(self.RUTAS, "participant:B", "A")
        self.assertNotIn("participants.A.tomador.ruc", b.values())
