"""Consolida extracciones y listas por participante conservando las evidencias."""
import argparse
import json
import logging
import os
import sys
from pathlib import Path

from _case import RESERVADAS, build, flatten
from _parse_dni import CAMPOS_DNI, numeros_del_titular
from _scopes import PREFIJO_PARTICIPANTE, PREFIJO_PERSONA
from _socios import personas_de_fuente
from _sustento import cargar_reglas as cargar_reglas_sustento

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--regex", required=True,
                   help="Salida de extract_client_data.py (extracted_regex.json)")
    p.add_argument("--llm", default=None,
                   help="Salida de la capa 2 (extracted_llm.json). Opcional.")
    p.add_argument("--participant", action="append", default=[], metavar="ID=RUTA.json",
                   help="Extraccion de UN participante, que entra bajo"
                        " participants.<ID>.*. Repetible. Sin este flag el expediente es"
                        " de ambito unico y sale exactamente igual que antes.")
    p.add_argument("--out", required=True, help="Ruta del candidates.json a escribir")
    p.add_argument("--sustento-rules", default=None,
                   help="Reglas de sustento de experiencia para la `revision` de las listas de"
                        " obras (default: execution/rules/sustento_experiencia_v1.json).")
    return p.parse_args()


def cargar(ruta: str, etiqueta: str) -> dict:
    path = Path(ruta)
    if not path.is_file():
        raise FileNotFoundError(f"No existe el JSON de {etiqueta}: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"El JSON de {etiqueta} no es valido ({path}): {exc}") from exc


def envolver(pid: str, data: dict) -> dict:
    datos = {k: v for k, v in data.items()
             if k not in RESERVADAS and not k.startswith("_")}
    if data.get("_personas_ficha_ruc"):
        datos["_personas_ficha_ruc"] = data["_personas_ficha_ruc"]
    return {"cliente_dir": data.get("cliente_dir"),
            "warnings": data.get("warnings", []),
            PREFIJO_PARTICIPANTE: {pid: datos}}


def parse_participante(texto: str) -> tuple[str, str]:
    if "=" not in texto:
        raise ValueError(f"--participant necesita ID=RUTA.json, y llego {texto!r}")
    pid, ruta = texto.split("=", 1)
    pid, ruta = pid.strip(), ruta.strip()
    if not pid or not ruta:
        raise ValueError(f"--participant necesita ID=RUTA.json, y llego {texto!r}")
    return pid, ruta


IDENTIDADES_CON_DNI = ("tomador", "representante", "conyuge")


def agregar_socios(fuentes: list[tuple[str, dict]]) -> list[str]:
    creadas = []

    def dni_rep(datos) -> str | None:
        hoja = (datos.get("representante") or {}).get("dni") if isinstance(datos, dict) else None
        return hoja.get("value") if isinstance(hoja, dict) else hoja

    reps: dict[str, str] = {}
    for _, data in fuentes:
        if dni_rep(data):
            reps.setdefault("", dni_rep(data))
        for pid, datos in (data.get(PREFIJO_PARTICIPANTE) or {}).items():
            if dni_rep(datos):
                reps.setdefault(f"{PREFIJO_PARTICIPANTE}.{pid}.", dni_rep(datos))

    def en(datos: dict, donde: str) -> None:
        nuevas = personas_de_fuente(datos, reps.get(donde))
        if not nuevas:
            return
        personas = datos.setdefault(PREFIJO_PERSONA, {})
        for pid, persona in nuevas.items():
            if pid not in personas:
                personas[pid] = persona
                creadas.append(f"{donde}{pid}")

    for _, data in fuentes:
        en(data, "")
        for pid, datos in (data.get(PREFIJO_PARTICIPANTE) or {}).items():
            if isinstance(datos, dict):
                en(datos, f"{PREFIJO_PARTICIPANTE}.{pid}.")
    return sorted(set(creadas))


def atribuir_dni(fuentes: list[tuple[str, dict]], dni_docs: list[dict]) -> list[str]:
    avisos: list[str] = []
    if not dni_docs:
        return avisos
    destino = next((data for metodo, data in fuentes if metodo == "regex"), None)
    if destino is None:
        return [f"{d['file']}: sin fuente regex donde atribuir lo leido del DNI" for d in dni_docs]

    identidades: dict[str, str] = {}
    for _, data in fuentes:
        hojas, _ = flatten(data)
        for ruta, hoja in hojas.items():
            partes = ruta.split(".")
            if len(partes) >= 2 and partes[-1] == "dni" and partes[-2] in IDENTIDADES_CON_DNI:
                numero = "".join(ch for ch in str(hoja.get("value", "")) if ch.isdigit())
                if numero:
                    identidades[".".join(partes[:-1])] = numero

    for doc in dni_docs:
        hojas = {campo: doc[campo] for campo in CAMPOS_DNI if doc.get(campo)}
        if not hojas:
            continue
        leido = ", ".join(f"{k} {v['value']}" for k, v in hojas.items())
        numeros = numeros_del_titular(doc)
        coinciden = sorted(r for r, n in identidades.items() if n in numeros)
        if len(coinciden) != 1:
            if coinciden:
                motivo = f"coincide con mas de una identidad ({', '.join(coinciden)})"
            elif doc.get("numero_mrz"):
                motivo = "el numero de su MRZ no es el de ninguna identidad conocida"
            else:
                motivo = "ningun DNI identificado aparece en su OCR"
            avisos.append(f"{doc['file']}: {leido} sin atribuir: {motivo}."
                          " Lo pone la capa 2 si tiene evidencia.")
            continue
        nodo = destino
        for parte in coinciden[0].split("."):
            nodo = nodo.setdefault(parte, {})
        nodo.update(hojas)
        log.info("%s: %s atribuido a %s", doc["file"], leido, coinciden[0])
    return avisos


def run(args: argparse.Namespace) -> dict:
    fuentes = [("regex", cargar(args.regex, "regex"))]
    if args.llm:
        fuentes.append(("llm", cargar(args.llm, "llm")))
    else:
        log.warning("Sin --llm: el expediente solo llevara lo que sacaron los parsers.")

    dni_docs: list[dict] = list(fuentes[0][1].get("_dni_documentos", []) or [])
    vistos: set[str] = set()
    for texto in args.participant:
        pid, ruta = parse_participante(texto)
        if pid in vistos:
            raise ValueError(f"El participante {pid!r} viene dos veces en --participant")
        vistos.add(pid)
        datos = cargar(ruta, f"participante {pid}")

        dni_docs.extend(datos.get("_dni_documentos", []) or [])
        fuentes.append(("regex", envolver(pid, datos)))
    if vistos:
        log.info("Participantes: %s", ", ".join(sorted(vistos)))

    socios = agregar_socios(fuentes)
    if socios:
        log.info("Socios con persona propia (DJ Patrimonial): %s", ", ".join(socios))
    avisos = atribuir_dni(fuentes, dni_docs)
    for aviso in avisos:
        log.warning(aviso)
    fuentes[0][1].setdefault("warnings", []).extend(avisos)

    case = build(fuentes, cargar_reglas_sustento(args.sustento_rules))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Escrito %s", out)

    conflictos = [r for r, c in case["fields"].items() if c["status"] == "conflict"]
    conflictos_listas = [n for n, e in case["lists"].items() if e["status"] == "conflict"]
    for ruta in conflictos:
        valores = [c["value"] for c in case["fields"][ruta]["candidates"]]
        log.warning("conflicto en %s: %s", ruta, " | ".join(repr(v) for v in valores))

    return {
        "ok": True,
        "out": str(out),
        "fuentes": [m for m, _ in fuentes],
        "campos": len(case["fields"]),
        "resueltos": sum(1 for c in case["fields"].values() if c["status"] == "resolved"),
        "conflictos": len(conflictos),
        "socios": socios,
        "campos_en_conflicto": conflictos,
        "listas": len(case["lists"]),
        "listas_en_conflicto": conflictos_listas,
        "warnings": len(case["warnings"]),
    }


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception:
        log.exception("Fallo la construccion del expediente")
        return 1
    print(json.dumps(result, ensure_ascii=False))

    return 0


if __name__ == "__main__":
    sys.exit(main())
