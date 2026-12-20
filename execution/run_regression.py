"""Compara el llenado de formatos locales con una ejecución de referencia."""
import argparse
import glob
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

HERE = Path(__file__).parent
SOFFICE_GLOBS = [
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
]


def find_soffice(cli_value: str | None) -> str | None:
    if cli_value:
        return cli_value
    for pattern in SOFFICE_GLOBS:
        matches = glob.glob(pattern)
        if matches:
            return matches[0]
    return shutil.which("soffice")


def discover(root: Path) -> list[dict]:
    found = []
    for pat in ("*/con_marcadores/*.docx", "*/con_marcadores/*.xlsx"):
        for path in sorted(root.glob(pat)):
            if path.name.startswith("~$"):
                continue

            found.append({"key": f"{path.parent.parent.name}/{path.parent.name}/{path.name}",
                          "template": path.as_posix()})
    return found


def fill_one(entry: dict, data: str, out_dir: Path) -> dict:
    tpl = Path(entry["template"])
    script = "fill_xlsx_template.py" if tpl.suffix == ".xlsx" else "fill_docx_template.py"
    out = out_dir / f"{entry['key'].replace('/', '__')}"
    cmd = [sys.executable, str(HERE / script), "--template", entry["template"],
           "--data", data, "--out", str(out)]
    if entry.get("mapping"):
        cmd += ["--mapping", entry["mapping"]]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.run(cmd, capture_output=True, env=env, timeout=300)
    if proc.returncode != 0:
        return {"error": proc.stderr.decode("utf-8", "replace").strip().splitlines()[-1][:200]}
    res = json.loads(proc.stdout.decode("utf-8"))
    out_row = {"filled": res["filled"], "missing": res["missing"], "_out": out}
    huella = font_fingerprint(out)
    if huella is not None:
        out_row["fuentes"] = huella
    return out_row


def font_fingerprint(path: Path) -> dict[str, int] | None:
    if path.suffix != ".docx":
        return None
    from docx import Document
    from collections import Counter
    counts: Counter = Counter()
    for table in Document(str(path)).tables:
        for row in table.rows:
            for cell in row.cells:
                for para in cell.paragraphs:
                    for run in para.runs:
                        if run.text.strip():
                            counts[str(run.font.size.pt) if run.font.size else "heredado"] += 1
    return dict(sorted(counts.items()))


def page_counts(docs: list[Path], soffice: str, pdf_dir: Path) -> dict[str, int]:
    from pypdf import PdfReader
    subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", str(pdf_dir)]
                   + [str(d) for d in docs], capture_output=True, timeout=900)
    pages = {}
    for doc in docs:
        pdf = pdf_dir / f"{doc.stem}.pdf"
        if pdf.exists():
            try:
                pages[doc.name] = len(PdfReader(str(pdf)).pages)
            except Exception:
                log.warning("No se pudo leer el PDF de %s", doc.name)
    return pages


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", required=True,
                   help="Ruta de un JSON de prueba para los formatos locales")
    p.add_argument("--expected", default=str(HERE / "regression.json"),
                   help="JSON con la linea base (default: execution/regression.json)")
    p.add_argument("--templates-root", default="plantillas",
                   help="Raiz donde viven las carpetas por aseguradora (default: plantillas)")
    p.add_argument("--no-pdf", action="store_true",
                   help="Salta la conversion a PDF y el chequeo de paginas (mas rapido)")
    p.add_argument("--update", action="store_true",
                   help="Reescribe --expected con los resultados actuales en vez de comparar")
    p.add_argument("--soffice-cmd", help="Ruta a soffice.exe (si no se detecta sola)")
    return p.parse_args()


def run(args: argparse.Namespace) -> dict:
    data_path = Path(args.data)
    if not data_path.is_file():
        raise FileNotFoundError(
            f"No existe {data_path}. Regeneralo con:\n"
            f"  python execution/extract_client_data.py --client-dir \"clientes/<Cliente>\" --out {data_path}"
        )
    expected = Path(args.expected)
    if args.update and not expected.exists():
        base = {"plantillas": []}
    else:
        base = json.loads(expected.read_text(encoding="utf-8"))
    declared = {e["key"]: e for e in base.get("plantillas", [])}
    discovered = {e["key"]: e for e in discover(Path(args.templates_root))}

    if not discovered and not declared:
        raise ValueError("No hay formatos locales ni una referencia de prueba")
    entries = []
    for key, e in declared.items():
        entries.append({**e, **discovered.get(key, {}), "key": key})
    nuevas = sorted(set(discovered) - set(declared))
    for key in nuevas:
        entries.append({**discovered[key], "_nueva": True})

    tmp = Path(tempfile.mkdtemp(prefix="regresion_"))
    resultados = []
    try:
        for entry in entries:
            log.info("Llenando %s", entry["key"])
            resultados.append({"key": entry["key"], "_nueva": entry.get("_nueva", False),
                               "expected": entry.get("expected", {}), **fill_one(entry, args.data, tmp)})

        if not args.no_pdf:
            soffice = find_soffice(args.soffice_cmd)
            if not soffice:
                log.warning("No se encontro LibreOffice: no se comprueba el numero de paginas.")
            else:
                docs = [r.pop("_out") for r in resultados if "_out" in r]
                pages = page_counts(docs, soffice, tmp / "pdf")
                for r in resultados:
                    r["paginas"] = pages.get(f"{r['key'].replace('/', '__')}")
        for r in resultados:
            r.pop("_out", None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if args.update:
        if any("error" in result for result in resultados):
            raise ValueError("Hay formatos con errores. Revisa el llenado antes de actualizar la referencia.")
        nueva_base = []
        for r in resultados:
            if "error" in r:
                continue
            spec = declared.get(r["key"]) or {"key": r["key"],
                                              "template": discovered[r["key"]]["template"]}
            expected = {k: r[k] for k in ("filled", "missing", "paginas", "fuentes")
                        if r.get(k) is not None}

            for campo, viejo in (spec.get("expected") or {}).items():
                expected.setdefault(campo, viejo)
            nueva_base.append({
                **{k: v for k, v in spec.items() if k != "expected"},
                "expected": expected,
            })
        base["plantillas"] = nueva_base
        Path(args.expected).write_text(json.dumps(base, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
        log.info("Linea base reescrita en %s (%d plantillas)", args.expected, len(base["plantillas"]))
        return {"ok": True, "actualizado": args.expected, "plantillas": len(base["plantillas"])}

    fallos = []
    for r in resultados:
        if "error" in r:
            fallos.append({"key": r["key"], "motivo": r["error"]})
            continue
        if r["_nueva"]:
            log.warning("%s no tiene linea base todavia (correr --update para congelarla)", r["key"])
            continue
        for campo, esperado in r["expected"].items():
            actual = r.get(campo)
            if actual is not None and actual != esperado:
                fallos.append({"key": r["key"], "campo": campo,
                               "esperado": esperado, "actual": actual})
    return {
        "ok": not fallos,
        "plantillas": len(resultados),
        "sin_linea_base": sorted(r["key"] for r in resultados if r["_nueva"]),
        "fallos": fallos,
    }


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception:
        log.exception("Fallo la regresion")
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
