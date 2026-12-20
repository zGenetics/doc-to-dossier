import datetime as dt
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from revisar_experiencias import revisar


def h(value, source="Doc.pdf"):
    return {"value": value, "source": source, "method": "text"}


def doc(titulo, source="Contrato.pdf", page=1, method="llm", **extra):

    return {"value": titulo, "source": source, "page": page, "method": method,
            "evidencia": titulo, **extra}


def fila(entidad, monto=None, fecha_fin=None, relevancia=None, avance=None,
         contrato="CONTRATO N° 001-2024", culminacion="ACTA DE RECEPCIÓN DE OBRA"):

    f = {"entidad": h(entidad), "licitacion_objeto": h(f"OBRA {entidad}")}
    if monto is not None:
        f["monto_contrato"] = h(monto)
    if fecha_fin is not None:
        f["fecha_fin"] = h(fecha_fin)
    if relevancia is not None:
        f["relevancia"] = h(relevancia)
    if avance is not None:
        f["avance_pct"] = h(avance)
    if contrato is not None:
        f["soporte_contrato"] = doc(contrato, "Contrato.pdf", 1)
    if culminacion is not None:
        f["soporte_culminacion"] = doc(culminacion, "Conformidad.pdf", 3)
    return f


class RevisionExperiencias(unittest.TestCase):
    def case(self, filas, prefijo=""):
        return {"lists": {prefijo + "experiencia_ejecutadas": {"candidates": [{"id": "l1", "rows": filas}]}}}

    def revisar(self, case, decisions=None):
        return revisar(case, {}, decisions or {"filas": {}}, dt.date(2026, 11, 4))["listas"]

    def test_cuatro_obras_solo_tres_elegidas_con_motivo(self):
        rows = [dict(fila(str(i), f"S/ {i * 1000}", "01/10/2026"), _id=h(str(i))) for i in range(1, 5)]
        res = self.revisar(self.case(rows))["experiencia_ejecutadas"]["filas"]
        self.assertEqual(sum(r["estado"] == "seleccionada" for r in res), 3)
        self.assertIn("tres", res[0]["motivo"].replace("3", "tres"))
        self.assertEqual(res[-1]["fuentes"]["soporte_contrato"]["source"], "Contrato.pdf")

    def test_provisional_y_decision_exclusion(self):
        row = dict(fila("A", "S/ 1000", "01/10/2026", culminacion=None), _id=h("a"))
        self.assertEqual(self.revisar(self.case([row]))["experiencia_ejecutadas"]["filas"][0]["estado"], "provisional")
        decision = {"filas": {"experiencia_ejecutadas#a": {"lista": "experiencia_ejecutadas", "id": "a",
            "accion": "dejar_fuera", "motivo": "no corresponde"}}}
        self.assertEqual(self.revisar(self.case([row]), decision)["experiencia_ejecutadas"]["filas"][0]["estado"], "fuera")

    def test_conflicto_no_se_resuelve_por_el_primero(self):
        case = self.case([])
        case["lists"]["experiencia_ejecutadas"]["candidates"].append({"id": "l2", "rows": []})
        self.assertFalse(self.revisar(case)["experiencia_ejecutadas"]["determinada"])

    def test_integrantes_separados_y_vacio(self):
        case = self.case([dict(fila("A", "S/ 1000"), _id=h("a"))], "participants.a.")
        case["lists"].update(self.case([dict(fila("B", "S/ 2000"), _id=h("a"))], "participants.b.")["lists"])
        r = self.revisar(case)
        self.assertEqual(r["participants.a.experiencia_ejecutadas"]["filas"][0]["id"], "a")
        self.assertEqual(len(r["participants.b.experiencia_ejecutadas"]["filas"]), 1)
        self.assertEqual(self.revisar({}), {})

    def test_decision_de_otra_entidad_no_se_aplica(self):
        row = dict(fila("NUEVA", "S/ 1000"), _id=h("a"))
        d = {"filas": {"experiencia_ejecutadas#a": {"lista": "experiencia_ejecutadas", "id": "a",
            "accion": "dejar_fuera", "entidad": "ANTERIOR", "motivo": "otra obra"}}}
        result = self.revisar(self.case([row]), d)["experiencia_ejecutadas"]["filas"][0]
        self.assertEqual(result["estado"], "seleccionada")
        self.assertTrue(result["decision_obsoleta"])

    def test_movimiento_de_lista_conserva_origen_y_aplica_filtro_destino(self):
        row = dict(fila("A", "S/ 1000"), _id=h("a"))
        case = {"lists": {"obras_en_ejecucion": {"candidates": [{"id": "l", "rows": [row]}]}}}
        d = {"filas": {"obras_en_ejecucion#a": {"lista": "obras_en_ejecucion", "id": "a",
            "accion": "a_experiencia", "entidad": "A", "motivo": "terminada"}}}
        result = self.revisar(case, d)
        self.assertEqual(result["obras_en_ejecucion"]["filas"], [])
        self.assertEqual(result["experiencia_ejecutadas"]["filas"][0]["origen"], "obras_en_ejecucion")


if __name__ == "__main__":
    unittest.main()
