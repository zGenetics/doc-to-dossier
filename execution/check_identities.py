"""Busca identidades incompatibles en el texto extraído antes de fusionar documentos."""
import argparse
import json
import logging
import os
import re
import sys
from pathlib import Path

from _extract_common import sin_tildes
from _parse_identidad_legal import parse_constancia_0710, parse_declaracion_postor, parse_vigencia

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


RE_RUC = re.compile(r"(?<!\d)(?:10|15|16|17|20)\d{9}(?!\d)")


RE_DNI = re.compile(
    r"(?:D\.?N\.?I\.?|(?:DOCUMENTO|DOC\.?)\s+(?:NACIONAL\s+)?DE\s+IDENTIDAD|LIBRETA\s+ELECTORAL)"
    r"[^0-9\n]{0,24}(?<!\d)(\d{8})(?!\d)",
    re.IGNORECASE,
)


VENTANA_ANTES = 140
VENTANA_DESPUES = 60
RE_NUMERO_LARGO = re.compile(r"\d{8,}")


NAMESPACES_PROPIOS = ("tomador", "representante", "consorcio", "participantes_consorcio")


SENAL_TOMADOR = (
    "FICHA RUC", "NUMERO DE RUC", "NRO DE RUC", "N DE RUC", "RUC DEL CONTRIBUYENTE",
    "RAZON SOCIAL", "NOMBRE COMERCIAL", "TOMADOR", "SOLICITANTE",
    "AFIANZADO", "DATOS DEL CLIENTE", "DATOS DEL SOLICITANTE",
    "VIGENCIA DE PODER", "PARTIDA ELECTRONICA", "EL CONTRATISTA", "EL POSTOR",
    "REPRESENTANTE LEGAL", "REPRESENTANTE COMUN DEL CONSORCIO", "GERENTE GENERAL",
)


SENAL_EXTERNA = (
    "ENTIDAD CONTRATANTE", "LA ENTIDAD", "CONTRATANTE", "ENTIDAD :", "ENTIDAD:",
    "COMITE DE SELECCION", "MUNICIPALIDAD", "GOBIERNO REGIONAL", "MINISTERIO",
    "UNIDAD EJECUTORA", "PROGRAMA NACIONAL", "PROYECTO ESPECIAL", "UNIVERSIDAD NACIONAL",
    "SUNAT", "NOTARIA", "COMPANIA DE SEGUROS", "ASEGURADORA", "AFIANZADORA",
    "BANCO ", "SEGURO SOCIAL", "ESSALUD",
)


RUTA_EXTERNA = (
    "EXPERIENCIA", "CONSTANCIA", "CONFORMIDAD", "BASES", "ACTA", "CERTIFICAD",
    "ADJUDICACION", "BUENA PRO", "CONTRATO",

    "PROYECTO", "FORMULARIO", "ASEGURADORA",
)


SENAL_TOMADOR_FUERTE = ("DATOS DE LA PERSONA NATURAL",)
RUTAS_NO_DECLARANTES = ("BASES", "EXPERIENCIA", "CONFORMIDAD", "BUENA PRO")


CARPETA_COMPARTIDA = ("COMUN", "COMPARTIDO", "GENERAL", "PARTICIPANTES")

SEP_PAGINA = re.compile(r"^=== PAGINA (\d+) ===$", re.MULTILINE)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dump-dir", required=True,
                   help="Carpeta del volcado (la que produjo dump_client_text.py)")
    p.add_argument("--extracted", default=None,
                   help="extracted_regex.json del paso 2, para comprobar que sus identidades"
                        " salen del expediente con senal de tomador")
    p.add_argument("--max-evidencias", type=int, default=3,
                   help="Ocurrencias que se guardan por identidad y clase (default: 3)")
    p.add_argument("--permitir-identidades-multiples", action="store_true",
                   help="No fallar aunque haya varios participantes plausibles. Usalo solo"
                        " tras mirar los documentos y confirmar de quien es cada identidad.")
    p.add_argument("--out", default=None,
                   help="Ruta donde persistir el resultado completo. Obligatoria con"
                        " --resumen para no perder evidencias ni valores detectados.")
    p.add_argument("--resumen", action="store_true",
                   help="Imprime a stdout un resumen operativo; exige --out y conserva alli"
                        " el resultado completo.")
    return p.parse_args()


def paginas_de(txt: str) -> list[tuple[int, str]]:
    marcas = list(SEP_PAGINA.finditer(txt))
    if not marcas:
        return [(1, txt)]
    paginas = []
    for i, m in enumerate(marcas):
        fin = marcas[i + 1].start() if i + 1 < len(marcas) else len(txt)
        paginas.append((int(m.group(1)), txt[m.end():fin]))
    return paginas


def clasificar(ventana: str, rel_path: str) -> str:
    ruta = sin_tildes(rel_path).upper()
    if any(clave in ruta for clave in RUTA_EXTERNA):
        return "externo"
    v = sin_tildes(ventana).upper()
    if any(clave in v for clave in SENAL_TOMADOR_FUERTE):
        return "tomador"
    if any(clave in v for clave in SENAL_EXTERNA):
        return "externo"
    if any(clave in v for clave in SENAL_TOMADOR):
        return "tomador"
    return "sin_senal"


def carpeta_de(rel_path: str) -> str:
    partes = re.split(r"[\\/]", rel_path)
    return partes[0] if len(partes) > 1 else ""


def carpetas_de_participante(identidades: list[dict]) -> list[str]:
    candidatas: dict[str, int] = {}
    for reg in identidades:
        carpetas = [c for c in reg.get("carpetas", []) if c]
        if len(carpetas) != 1:
            continue
        carpeta = carpetas[0]
        nombre = sin_tildes(carpeta).upper()
        if any(k in nombre for k in RUTA_EXTERNA) or nombre in CARPETA_COMPARTIDA:
            continue
        candidatas[carpeta] = candidatas.get(carpeta, 0) + 1
    return sorted(candidatas)


def ventana_de(texto: str, ini: int, fin: int) -> str:
    antes = texto[max(0, ini - VENTANA_ANTES):ini]
    previos = list(RE_NUMERO_LARGO.finditer(antes))
    if previos:
        antes = antes[previos[-1].end():]
    return antes + texto[ini:fin + VENTANA_DESPUES]


def evidencia_de(texto: str, ini: int, fin: int) -> str:
    linea_ini = texto.rfind("\n", 0, ini) + 1
    linea_fin = texto.find("\n", fin)
    if linea_fin == -1:
        linea_fin = len(texto)
    return re.sub(r"\s+", " ", texto[linea_ini:linea_fin]).strip()[:160]


def recoger(dump_dir: Path, max_evidencias: int) -> dict:
    index_path = dump_dir / "index.json"
    if not index_path.is_file():
        raise FileNotFoundError(
            f"No existe {index_path}. Corre antes dump_client_text.py sobre esta carpeta.")
    index = json.loads(index_path.read_text(encoding="utf-8"))

    identidades: dict[tuple[str, str], dict] = {}

    def anotar(tipo: str, valor: str, clase: str, rel: str, pagina: int, evidencia: str):
        reg = identidades.setdefault((tipo, valor), {
            "tipo": tipo, "valor": valor,
            "tomador": 0, "externo": 0, "sin_senal": 0,
            "documentos": [], "evidencias": [],
        })
        reg[clase] += 1
        if rel not in reg["documentos"]:
            reg["documentos"].append(rel)
        if sum(1 for e in reg["evidencias"] if e["clase"] == clase) < max_evidencias:
            reg["evidencias"].append({"clase": clase, "file": rel, "page": pagina,
                                      "evidence": evidencia})

    documentos = index.get("documentos", [])
    if not documentos:
        log.warning("El index.json del volcado no lista ningun documento.")

    for doc in documentos:
        rel = doc.get("file", doc.get("txt", "?"))
        txt_path = dump_dir / doc["txt"]
        if not txt_path.is_file():
            log.warning("Falta el .txt de %s (%s); se salta.", rel, doc["txt"])
            continue
        contenido = txt_path.read_text(encoding="utf-8")
        extraer_roles = not any(tipo in sin_tildes(rel).upper() for tipo in RUTAS_NO_DECLARANTES)
        for pagina, texto in paginas_de(contenido):

            rucs_propios = dnis_propios = ()
            if extraer_roles:
                constancia = parse_constancia_0710([texto], rel, "text")
                vigencia = parse_vigencia([texto], rel, "text")
                postor, representante = parse_declaracion_postor([texto], rel, "text")
                rucs_propios = tuple(d["ruc"]["value"] for d in (constancia, postor) if "ruc" in d)
                dnis_propios = tuple(d["dni"]["value"] for d in (vigencia, representante) if "dni" in d)
            for m in RE_RUC.finditer(texto):
                anotar("ruc", m.group(0),
                       "tomador" if m.group(0) in rucs_propios else
                       clasificar(ventana_de(texto, m.start(), m.end()), rel), rel, pagina,
                       evidencia_de(texto, m.start(), m.end()))
            for m in RE_DNI.finditer(texto):

                anotar("dni", m.group(1),
                       "tomador" if m.group(1) in dnis_propios else
                       clasificar(ventana_de(texto, m.start(), m.end()), rel), rel, pagina,
                       evidencia_de(texto, m.start(), m.end()))

    for reg in identidades.values():
        reg["carpetas"] = sorted({carpeta_de(d) for d in reg["documentos"]})

    return {
        "cliente_dir": index.get("cliente_dir"),
        "identidades": sorted(identidades.values(),
                              key=lambda r: (r["tipo"], -r["tomador"], r["valor"])),
    }


def valores_consolidados(extracted_path: Path) -> list[dict]:
    data = json.loads(extracted_path.read_text(encoding="utf-8"))
    fuera = {"_raw_documents", "warnings", "experiencia_ejecutadas", "experiencia_en_ejecucion"}
    encontrados: list[dict] = []

    def visita(nodo, ruta: str):
        if isinstance(nodo, dict):
            if "value" in nodo and isinstance(nodo["value"], str):
                if ruta.rsplit(".", 1)[-1] == "partida_registral":
                    return
                bruto = nodo["value"].replace(" ", "").replace("-", "")
                propio = ruta.split(".")[0] in NAMESPACES_PROPIOS
                if RE_RUC.fullmatch(bruto):
                    encontrados.append({"campo": ruta, "tipo": "ruc", "valor": bruto,
                                        "propio": propio})
                elif re.fullmatch(r"\d{8}", bruto):
                    encontrados.append({"campo": ruta, "tipo": "dni", "valor": bruto,
                                        "propio": propio})
                return
            for k, v in nodo.items():
                if k in fuera:
                    continue
                visita(v, f"{ruta}.{k}" if ruta else k)
        elif isinstance(nodo, list):
            for i, v in enumerate(nodo):
                visita(v, f"{ruta}[{i}]")

    visita(data, "")
    return encontrados


def evaluar(recogido: dict, consolidados: list[dict] | None) -> dict:
    identidades = recogido["identidades"]
    por_valor = {(r["tipo"], r["valor"]): r for r in identidades}

    candidatos = [r for r in identidades if r["tipo"] == "ruc" and r["tomador"] > 0]
    carpetas = carpetas_de_participante(identidades)
    incidencias: list[dict] = []

    if len(candidatos) > 1:
        incidencias.append({
            "tipo": "multiples_participantes",
            "severidad": "bloqueante",
            "mensaje": (f"{len(candidatos)} RUC distintos aparecen con senal de tomador."
                        " El expediente puede tener mas de un participante."),
            "valores": [r["valor"] for r in candidatos],
        })

    if len(carpetas) > 1:
        incidencias.append({
            "tipo": "estructura_multiparticipante",
            "severidad": "bloqueante",
            "mensaje": (f"{len(carpetas)} subcarpetas tienen identidades propias:"
                        f" {', '.join(carpetas)}. El expediente esta organizado por"
                        " participante y el pipeline consolida un solo tomador."),
            "valores": carpetas,
        })

    for c in consolidados or []:
        reg = por_valor.get((c["tipo"], c["valor"]))
        if reg is None:
            incidencias.append({
                "tipo": "consolidado_sin_evidencia",
                "severidad": "bloqueante",
                "campo": c["campo"],
                "mensaje": (f"{c['campo']} no aparece en el volcado. El valor no se puede"
                            " respaldar con evidencia literal."),
                "valores": [c["valor"]],
            })
        elif c.get("propio") and reg["tomador"] == 0:
            incidencias.append({
                "tipo": "consolidado_sin_senal_de_tomador",
                "severidad": "bloqueante",
                "campo": c["campo"],
                "mensaje": (f"{c['campo']} solo aparece en documentos de terceros"
                            f" ({', '.join(reg['documentos'][:3])}). Puede ser el dato de"
                            " la entidad contratante o de un cliente de experiencia."),
                "valores": [c["valor"]],
            })

    bloqueantes = [i for i in incidencias if i["severidad"] == "bloqueante"]
    return {
        "cliente_dir": recogido["cliente_dir"],
        "identidades": identidades,
        "ruc_candidatos_a_tomador": [r["valor"] for r in candidatos],
        "carpetas_de_participante": carpetas,
        "consolidados": consolidados or [],
        "incidencias": incidencias,
        "bloqueantes": len(bloqueantes),
    }


def run(args: argparse.Namespace) -> dict:
    dump_dir = Path(args.dump_dir)
    if not dump_dir.is_dir():
        raise FileNotFoundError(f"No existe la carpeta del volcado: {dump_dir}")

    consolidados = None
    if args.extracted:
        extracted_path = Path(args.extracted)
        if not extracted_path.is_file():
            raise FileNotFoundError(f"No existe el extracted.json: {extracted_path}")
        consolidados = valores_consolidados(extracted_path)

    resultado = evaluar(recoger(dump_dir, args.max_evidencias), consolidados)
    resultado["ok"] = resultado["bloqueantes"] == 0 or args.permitir_identidades_multiples
    resultado["aceptado_a_conciencia"] = bool(
        resultado["bloqueantes"] and args.permitir_identidades_multiples)
    return resultado


def resumir(resultado: dict, detalle: Path) -> dict:
    incidencias = []
    for incidencia in resultado["incidencias"]:
        corta = {k: incidencia[k] for k in ("tipo", "severidad", "campo", "mensaje")
                 if k in incidencia}
        corta["valores_detectados"] = len(incidencia.get("valores", []))
        incidencias.append(corta)
    return {
        "ok": resultado["ok"],
        "detalle": str(detalle),
        "identidades_detectadas": len(resultado["identidades"]),
        "ruc_candidatos_a_tomador": len(resultado["ruc_candidatos_a_tomador"]),
        "carpetas_de_participante": len(resultado["carpetas_de_participante"]),
        "bloqueantes": resultado["bloqueantes"],
        "aceptado_a_conciencia": resultado["aceptado_a_conciencia"],
        "incidencias": incidencias,
    }


def guardar_resultado(path: Path, resultado: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    args = parse_args()
    try:
        if args.resumen and not args.out:
            raise ValueError("--resumen exige --out para persistir el resultado completo")
        result = run(args)
        out = Path(args.out) if args.out else None
        if out:
            guardar_resultado(out, result)
    except Exception:
        log.exception("Fallo el chequeo de identidades")
        return 1
    stdout = resumir(result, out) if args.resumen else result
    print(json.dumps(stdout, ensure_ascii=False, indent=2))
    if not result["ok"]:
        for inc in result["incidencias"]:
            log.error("%s: %s", inc["tipo"], inc["mensaje"])
        log.error("No llenes plantillas con este expediente hasta separar los participantes"
                  " (ver 'Expedientes con varias personas o entidades' en la directiva)."
                  " Pasa --permitir-identidades-multiples solo si ya miraste los documentos"
                  " y confirmaste de quien es cada identidad.")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
