"""Rellena un formato a partir de datos aprobados y su informe de validación."""
import argparse
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

from _fill_common import MODOS_FALTANTE

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


LLENADORES = {".docx": "fill_docx_template.py", ".xlsx": "fill_xlsx_template.py",
              ".xlsm": "fill_xlsx_template.py"}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--validation", required=True, help="validation.json de validate_case.py")
    p.add_argument("--approved", required=True, help="approved.json proyectado")
    p.add_argument("--template", required=True, help="Plantilla con marcadores")
    p.add_argument("--out", required=True, help="Ruta del entregable")
    p.add_argument("--receta",
                   help="Receta de marcadores de la que sale esta plantilla. Es la"
                        " identidad con la que validate_case.py anoto lo validado; sin"
                        " ella se compara por el nombre del archivo, que no siempre"
                        " coincide.")
    p.add_argument("--permitir-sin-borrador", action="store_true",
                   help="Permite un nombre de salida sin BORRADOR. Quitarlo es decision del"
                        " responsable de la revisión.")
    p.add_argument("--faltantes", choices=tuple(MODOS_FALTANTE), default="blanco",
                   help="Que se escribe en un hueco sin dato: [FALTA] (marca) o nada"
                        " (blanco por defecto). Se pasa al llenador; el conteo sale igual.")
    p.add_argument("--firmas-dir", default=None,
                   help="Carpeta con <documento>.png de cada firmante (preparar_firma.py). Sin"
                        " ella, o sin la imagen de alguien, su hueco de firma queda en blanco")
    return p.parse_args()


def cargar(ruta: str, etiqueta: str) -> dict:
    path = Path(ruta)
    if not path.is_file():
        raise FileNotFoundError(f"No existe el JSON de {etiqueta}: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"El JSON de {etiqueta} no es valido ({path}): {exc}") from exc


def _identidad_de_receta(valor: str) -> str:
    return re.sub(r"\.json$", "", valor.replace("\\", "/").rsplit("/", 1)[-1],
                  flags=re.IGNORECASE).lower()


def comprobar_puerta(validation: dict, approved: dict, args: argparse.Namespace) -> None:
    politica = validation.get("policy")
    if politica not in ("revision_ia", "revision_guiada"):
        raise ValueError(f"El validation.json no declara una politica valida: {politica!r}")

    v_cliente, a_cliente = validation.get("cliente_dir"), approved.get("cliente_dir")
    if v_cliente and a_cliente and v_cliente != a_cliente:
        raise ValueError(f"La validacion es de {v_cliente!r} y los datos de {a_cliente!r}.")

    if politica == "revision_guiada" and not validation.get("can_generate_reviewed_draft"):
        raise PermissionError(
            f"revision_guiada con {validation.get('blocking_issues')} incidencia(s) sin"
            " resolver. Registralas con apply_decisions.py y vuelve a validar.")

    validadas = validation.get("plantillas")
    if validadas:

        conocidos = {_identidad_de_receta(v) for v in validadas}

        tallo = (_identidad_de_receta(args.receta) if args.receta
                 else Path(args.template).stem.lower())
        if tallo not in conocidos:
            raise PermissionError(
                f"La validacion se hizo con {sorted(conocidos)} y esta plantilla es"
                f" {tallo!r}. Vuelve a validar incluyendola: lo que bloquea depende de lo"
                " que el formato pide.")

    if "BORRADOR" not in Path(args.out).name.upper() and not args.permitir_sin_borrador:
        raise ValueError(
            f"El nombre de salida no lleva BORRADOR: {Path(args.out).name!r}."
            " Todo lo que produce este flujo es un borrador.")


def run(args: argparse.Namespace) -> dict:
    validation = cargar(args.validation, "validacion")
    approved = cargar(args.approved, "datos aprobados")
    comprobar_puerta(validation, approved, args)

    sufijo = Path(args.template).suffix.lower()
    if sufijo not in LLENADORES:
        raise ValueError(f"No hay llenador para {sufijo!r}."
                         f" Conocidos: {', '.join(LLENADORES)}")

    cmd = [sys.executable, str(Path(__file__).parent / LLENADORES[sufijo]),
           "--template", args.template, "--data", args.approved, "--out", args.out,
           "--faltantes", args.faltantes]
    if args.firmas_dir:
        cmd += ["--firmas-dir", args.firmas_dir]
    log.info("Llenando con %s", LLENADORES[sufijo])
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if proc.stderr:
        sys.stderr.write(proc.stderr)
    if proc.returncode != 0:
        raise RuntimeError(f"{LLENADORES[sufijo]} salio con {proc.returncode}")

    salida = json.loads(proc.stdout)
    faltas = salida.get("missing", 0)
    faltas = len(faltas) if isinstance(faltas, list) else faltas

    return {
        "ok": True,
        "policy": validation["policy"],
        "out": salida.get("out", args.out),
        "template": args.template,
        "filled": salida.get("filled"),

        "marcadores_en_falta": faltas,

        "faltantes": args.faltantes,

        "casillas": salida.get("casillas", []),

        "listas": salida.get("listas", {}),

        "firmas": salida.get("firmas", {"puestas": 0, "imagenes": [], "sin_imagen": []}),
        "decisiones_aplicadas": validation.get("decisiones_aplicadas", 0),
        "blocking_issues": validation.get("blocking_issues", 0),
    }


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except PermissionError as exc:
        log.error("Puerta cerrada: %s", exc)
        return 2
    except Exception as exc:

        log.exception("Traza del fallo")
        log.error("%s", exc)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    if result["marcadores_en_falta"]:
        if result["faltantes"] == "blanco":
            log.warning("El borrador salio con %d hueco(s) sin dato, en blanco (--faltantes"
                        " blanco).", result["marcadores_en_falta"])
        else:
            log.warning("El borrador salio con %d marcador(es) en [FALTA].",
                        result["marcadores_en_falta"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
