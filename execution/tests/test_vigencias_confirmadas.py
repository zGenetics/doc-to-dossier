import datetime as dt
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _derivados import derivar_cobertura, derivar_entrega, derivar_periodo_cobertura
from _rules import validar_vigencia, APPROVED


def h(v): return {"value": v, "source": "Confirmado en prueba", "method": "approved"}


class VigenciasConfirmadas(unittest.TestCase):
    rules={"pct_suma_asegurada":10,"dias_hasta_vigencia":6,"tipo_fianza":"fiel_cumplimiento"}

    def test_regenerar_otro_dia_conserva_ambas_fechas_y_actualiza_emision(self):
        data={"cobertura.vigencia_desde":h("09/11/2026"),"cobertura.vigencia_hasta":h("09/12/2026"),
              "cobertura.plazo_dias":h("30"),"obra.plazo_dias":h("120")}
        first=derivar_cobertura(data,dt.date(2026,11,3),self.rules)
        second=derivar_cobertura(data,dt.date(2026,11,9),self.rules)
        self.assertEqual(first,second)
        self.assertEqual(second["cobertura.vigencia_desde"]["source"], "Confirmado en prueba")
        self.assertEqual(second["cobertura.vigencia_hasta"]["value"], "09/12/2026")
        self.assertNotEqual(derivar_entrega(dt.date(2026,11,3)),derivar_entrega(dt.date(2026,11,9)))

    def test_sin_acuerdo_conserva_propuesta_por_regla(self):

        data={"cobertura.plazo_dias":h("30")}
        a=derivar_cobertura(data,dt.date(2026,11,3),self.rules)
        b=derivar_cobertura(data,dt.date(2026,11,9),self.rules)
        self.assertEqual(a["cobertura.vigencia_desde"]["value"],"09/11/2026")
        self.assertEqual(b["cobertura.vigencia_desde"]["value"],"15/11/2026")

    def test_solo_el_plazo_de_la_obra_no_da_vigencia(self):

        a=derivar_cobertura({"obra.plazo_dias":h("30")},dt.date(2026,11,3),self.rules)
        for ruta in ("cobertura.vigencia_desde","cobertura.vigencia_hasta","cobertura.vigencia","cobertura.plazo_dias"):
            self.assertNotIn(ruta,a)

        data={"cobertura.vigencia_desde":h("01/02/2028"),"cobertura.vigencia_hasta":h("01/03/2028"),"obra.plazo_dias":h("2")}
        out=derivar_periodo_cobertura(data,dt.date(2026,1,1))
        self.assertEqual(out["cobertura.vigencia"]["value"],"01/02/2028 – 01/03/2028")

    def test_ambas_fechas_prevalecen_sobre_plazo_de_obra(self):
        data={"cobertura.vigencia_desde":h("01/02/2028"),"cobertura.vigencia_hasta":h("01/03/2028"),"obra.plazo_dias":h("120")}
        out=derivar_periodo_cobertura(data,dt.date(2026,1,1))
        self.assertEqual(out["cobertura.plazo_dias"]["value"],"29")

    def test_solo_inicio_acordado_calcula_fin_con_plazo(self):
        out=derivar_periodo_cobertura({"cobertura.vigencia_desde":h("09/11/2026"),"cobertura.plazo_dias":h("30")},dt.date(2027,1,1))
        self.assertEqual(out["cobertura.vigencia_hasta"]["value"],"09/12/2026")

    def test_solo_fin_acordado_calcula_inicio_hacia_atras(self):
        out=derivar_periodo_cobertura({"cobertura.vigencia_hasta":h("09/12/2026"),"cobertura.plazo_dias":h("30")},dt.date(2027,1,1))
        self.assertEqual(out["cobertura.vigencia_desde"]["value"],"09/11/2026")

    def test_fecha_invalida_orden_inverso_y_plazo_incompatible_fallan(self):
        for data in [
            {"cobertura.vigencia_desde":h("31/02/2026")},
            {"cobertura.vigencia_desde":h("09/12/2026"),"cobertura.vigencia_hasta":h("09/11/2026")},
            {"cobertura.vigencia_desde":h("09/11/2026"),"cobertura.vigencia_hasta":h("09/12/2026"),"cobertura.plazo_dias":h("120")},
            {"cobertura.vigencia_hasta":h("09/12/2026")},
        ]:
            with self.subTest(data=data), self.assertRaises(ValueError):derivar_periodo_cobertura(data,dt.date(2026,1,1))

    def test_validacion_detecta_periodo_incoherente_antes_de_compilar(self):
        manual={"cobertura.vigencia_desde":h("09/12/2026"),"cobertura.vigencia_hasta":h("09/11/2026")}
        states={k:{"status":APPROVED,"candidate_id":None} for k in manual}
        issues=validar_vigencia({},states,manual)
        self.assertEqual(issues[0]["type"],"invalid")
        self.assertEqual(states["cobertura.vigencia_hasta"]["status"],"invalid")


if __name__=="__main__":unittest.main()
