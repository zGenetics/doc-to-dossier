"""Organiza documentos y formatos por participante y categoría en un ZIP con índice."""
import argparse
import datetime as dt
import hashlib
import io
import json
import logging
import os
import sys
import zipfile
from pathlib import Path

import _expediente_zip as ez
import _expediente_actores as actores
from _formatos_pdf import completar

logging.basicConfig(
    stream=sys.stderr,
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger(Path(__file__).stem)
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


IGNORAR = ("~$", ".~lock")
EXT_IGNORADAS = (".zip", ".parcial", ".tmp", ".json")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--originales", required=True, help="Carpeta con los originales del expediente")
    p.add_argument("--inventario", required=True, help="inventario_documentos.json (inventariar_documentos.py)")
    p.add_argument("--proyecto", help="Selección dossier-proyecto-1 de los PDF y su orden; originales conservados en el expediente fuente")
    p.add_argument("--formatos-dir", default=None,
                   help="Carpeta de la generación (generar_entrega.py: <expediente>/<ASEG>/…)")
    p.add_argument("--requisitos", default=None, help="requisitos.json del checklist (opcional)")
    p.add_argument("--documentos", default=None,
                   help="JSON [{archivo, nombre, de}]: qué originales entran, con su nombre visible y la"
                        " empresa dueña en un consorcio. Sin él, todo lo de --originales con su nombre.")
    p.add_argument("--approved", default=None,
                   help="approved.json de validate_case: las obras y lo que cita cada una. Sin él, no"
                        " hay carpetas por obra (los PDF mixtos se separan igual)")
    p.add_argument("--compilacion", default=None,
                   help="approved/_compilacion.json: qué obras van en el formato y cuáles no (índice)")
    p.add_argument("--empresas", default=None,
                   help="JSON {id: nombre} de las empresas de un consorcio, para nombrar sus carpetas")
    p.add_argument("--formatos", default=None,
                   help="JSON [{archivo, aseguradora, nombre, estado, editado, scope?}]: los formatos exactos de la"
                        " generación que se deben incluir."
                        " Reemplaza el recorrido de --formatos-dir, que queda para la ruta relativa.")
    p.add_argument("--separacion", default=None,
                   help="JSON de separación revisada: por original y SHA-256, ruta de su copia íntegra"
                        " y recortes con páginas físicas, destino y titular. Reemplaza solo la"
                        " separación automática que se solapa con las páginas revisadas. Con"
                        " conservar_original=false el original no entra al ZIP (queda en el"
                        " expediente fuente) y el índice lo avisa.")
    p.add_argument("--aviso", action="append", default=[], help="Línea de aviso para el índice (repetible)")
    p.add_argument("--registro", default=None,
                   help="Registro de versiones del ZIP de esta generación (expediente-zip-1). Con él, una"
                        " entrada igual reutiliza el ZIP y una distinta hace una versión nueva sin pisar")
    p.add_argument("--comprobar", action="store_true",
                   help="Con --registro: solo dice si el último ZIP está al día y qué cambió; no escribe nada")
    p.add_argument("--sin-pdf", action="store_true", help="Omitir conversión automática de editables a PDF")
    p.add_argument("--nombres-originales", action="store_true", help="Conservar los nombres recibidos en el ZIP")
    p.add_argument("--cliente", required=True, help="Nombre del cliente: actor principal del expediente")
    p.add_argument("--expediente", default="", help="Nombre del expediente, para el índice")
    p.add_argument("--generacion", default="", help="Id de la generación de los formatos, para el índice")
    p.add_argument("--fecha", required=True, help="Fecha de la entrega, AAAA-MM-DD")
    p.add_argument("--out", required=True, help="Ruta del ZIP")
    return p.parse_args()


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    return h.hexdigest()


def originales_de(raiz: Path, documentos: list[dict] | None) -> list[dict]:
    if documentos is not None:
        salida = []
        for d in documentos:
            origen = raiz / d["archivo"]
            if not origen.is_file():
                raise FileNotFoundError(f"No está el original {d['archivo']!r} en {raiz}")
            salida.append({"archivo": d["archivo"], "nombre": d.get("nombre") or d["archivo"],
                           "de": d.get("de"), "origen": origen})
        return salida
    salida = []
    for p in sorted(raiz.rglob("*")):
        rel = p.relative_to(raiz)
        if not p.is_file() or any(parte.startswith("_") or parte in ez.INTERNOS for parte in rel.parts[:-1]):
            continue
        if p.name.startswith(IGNORAR):
            continue
        salida.append({"archivo": rel.as_posix(), "nombre": p.name, "de": None, "origen": p})
    return salida


def paginas_de(path: Path) -> int | None:
    from pypdf import PdfReader
    try:
        lector = PdfReader(str(path))
        if lector.is_encrypted:
            return None
        return len(lector.pages)
    except Exception as exc:
        log.warning("No se pudo abrir %s para recortarlo: %s", path.name, exc)
        return None


class Recortador:

    def __init__(self):
        self._lectores = {}

    def _lector(self, path: Path):
        from pypdf import PdfReader
        if path not in self._lectores:
            self._lectores[path] = PdfReader(str(path))
        return self._lectores[path]

    def recortar(self, path: Path, desde: int, hasta: int) -> bytes:
        from pypdf import PdfWriter
        lector = self._lector(path)
        escritor = PdfWriter()
        for n in range(desde, hasta + 1):
            escritor.add_page(lector.pages[n - 1])
        buffer = io.BytesIO()
        escritor.write(buffer)
        datos = buffer.getvalue()
        comprobar_recorte(datos, lector, desde, hasta, path.name)
        return datos


def _huella_pagina(pagina) -> tuple:
    contenido = pagina.get_contents()
    return (tuple(round(float(x), 2) for x in pagina.mediabox),
            hashlib.sha256(contenido.get_data() if contenido is not None else b"").hexdigest())


def comprobar_recorte(datos: bytes, lector, desde: int, hasta: int, nombre: str) -> None:
    from pypdf import PdfReader
    recorte = PdfReader(io.BytesIO(datos))
    if len(recorte.pages) != hasta - desde + 1:
        raise ValueError(f"El recorte de {nombre} (págs. {desde}-{hasta}) salió con {len(recorte.pages)} páginas")
    for i, n in enumerate(range(desde, hasta + 1)):
        if _huella_pagina(recorte.pages[i]) != _huella_pagina(lector.pages[n - 1]):
            raise ValueError(f"La página {i + 1} del recorte de {nombre} no es la pág. {n} del original")


NOMBRE_FALTA = {"contrato": "contrato", "culminacion": "conformidad o acta",
                "consorcio": "contrato de consorcio", "rol_consorcio": "rol en el consorcio",
                "mismo_contrato": "conformidad del mismo contrato"}


def avisos_inventario(inventario: dict) -> list[str]:
    import _clasificar_documentos as clasificar
    if inventario.get("reglas_huella") == clasificar.huella_reglas(clasificar.cargar_reglas()):
        return []
    return ["El inventario usa reglas anteriores. Actualízalo con inventariar_documentos.py."]


def avisos_revision_manual(path: Path | None, aseguradoras: set[str]) -> list[str]:
    if path is None or not path.is_file():
        return []
    doc = json.loads(path.read_text(encoding="utf-8"))
    avisos = []
    for a in doc.get("asignaciones", []):
        if a.get("insurer") and a["insurer"].casefold() not in aseguradoras:
            continue
        for nota in a.get("revision_manual", []):
            if not isinstance(nota, str):
                raise ValueError("Aviso de revisión manual no válido en la compilación")
            texto = f"Revisión manual de {a.get('template') or a['id']} ({a.get('scope', '')}): {nota}"
            if texto not in avisos:
                avisos.append(texto)
    return avisos


def estados_de_compilacion(path: Path | None) -> dict:
    if path is None or not path.is_file():
        return {}
    compilacion = json.loads(path.read_text(encoding="utf-8"))
    estados: dict = {}

    def id_de(fila: dict) -> str | None:
        hoja = fila.get("_id")
        hoja = hoja.get("value") if isinstance(hoja, dict) else hoja
        return str(hoja) if hoja else None

    excluidas, provisionales = [], []
    for a in compilacion.get("asignaciones", []):
        scope = str(a.get("scope", ""))
        if scope.startswith("persona:"):
            continue
        pid = scope.split(":", 1)[1] if scope.startswith("participant:") else None
        for seleccion in (a.get("seleccion_experiencias") or {}).values():
            for ident in seleccion.get("incluidas") or []:
                estados[(pid, str(ident))] = "en el formato"
            excluidas += [(pid, {"registro": {"_id": {"value": e["id"]}}, "motivo": e["motivo"]})
                          for e in seleccion.get("excluidas") or []]

        compilado = path.parent / Path(str(a.get("out") or "").replace("\\", "/")).name
        if a.get("out") and compilado.is_file():
            datos = json.loads(compilado.read_text(encoding="utf-8"))
            for lista in ("experiencia_ejecutadas", "obras_en_ejecucion"):
                for fila in datos.get(lista) or []:
                    if isinstance(fila, dict) and id_de(fila):
                        estados[(pid, id_de(fila))] = "en el formato"
        excluidas += [(pid, e) for e in a.get("experiencia_excluidas") or []]
        provisionales += [(pid, p) for p in a.get("experiencia_provisionales") or []]
    for pid, p in provisionales:
        if p.get("id") and estados.get((pid, str(p["id"]))) == "en el formato":
            pedir = ", ".join(NOMBRE_FALTA.get(f, f) for f in p.get("faltan") or []) or p.get("motivo")
            estados[(pid, str(p["id"]))] = f"en el formato, PROVISIONAL: pedir {pedir}"
    for pid, e in excluidas:
        obra = id_de(e.get("registro") or {})
        if obra and (pid, obra) not in estados:
            estados[(pid, obra)] = f"fuera del formato: {e.get('motivo') or 'excluida'}"
    return estados


def formatos_de(raiz: Path | None, out: Path) -> list[dict]:
    if raiz is None:
        return []
    if not raiz.is_dir():
        raise FileNotFoundError(f"No existe la carpeta de la generación: {raiz}")
    salida = []
    aseguradoras = {p.name.casefold() for p in (Path(__file__).parent / "marcadores").glob("*") if p.is_dir()}
    for p in sorted(raiz.rglob("*")):
        if not p.is_file() or p.name.startswith(IGNORAR) or p.suffix.lower() in EXT_IGNORADAS:
            continue
        if p.resolve() == out.resolve() or p.name == ez.INDICE:
            continue
        partes = p.relative_to(raiz).parts
        if len(partes) < 2:
            continue
        primera_es_aseguradora = partes[0].casefold() in aseguradoras
        nivel = 1 if len(partes) >= 3 and not primera_es_aseguradora else 0
        aseg, resto = partes[nivel], partes[nivel + 1:]
        salida.append({"origen": p, "aseguradora": aseg, "resto": "/".join(resto)})
    return salida


def _resto(p: Path, raiz: Path | None, aseguradora: str) -> str:
    if raiz is not None:
        try:
            partes = p.resolve().relative_to(raiz.resolve()).parts
        except ValueError:
            partes = ()
        for indice, parte in enumerate(partes[:2]):
            if parte.casefold() == aseguradora.casefold() and indice + 1 < len(partes):
                return "/".join(partes[indice + 1:])
    return p.name


def formatos_de_lista(lista: list[dict], raiz: Path | None) -> tuple[list[dict], list[dict]]:
    formatos, no_salieron = [], []
    for f in lista:
        aseg = str(f.get("aseguradora") or "").strip()
        if not aseg:
            raise ValueError(f"Formato sin aseguradora en la lista: {f.get('nombre')!r}")
        if not f.get("archivo"):
            no_salieron.append({"aseguradora": aseg, "nombre": f.get("nombre") or "—",
                                "estado": f.get("estado") or "sin archivo"})
            continue
        p = Path(f["archivo"])
        if not p.is_file():
            raise FileNotFoundError(
                f"El formato «{f.get('nombre') or p.name}» de {aseg} ya no está en {p}: se borró o se"
                " movió después de generar. Vuelve a generar o restáuralo antes de preparar el ZIP.")
        formatos.append({"origen": p, "aseguradora": aseg, "resto": _resto(p, raiz, aseg),
                         "scope": f.get("scope"),
                         "editado": bool(f.get("editado"))})
    return formatos, no_salieron


FORMATO_REGISTRO = "expediente-zip-1"


VERSION_ZIP = "expediente-zip-carpetas-planas-10"


def _huella(valor) -> str:
    return hashlib.sha256(json.dumps(valor, ensure_ascii=False, sort_keys=True, default=str)
                          .encode("utf-8")).hexdigest()


def _sha_o_vacio(path: str | None) -> str:
    return _sha(Path(path)) if path and Path(path).is_file() else ""


def huellas_de(args, originales: list[dict], formatos: list[dict], no_salieron: list[dict],
               estados: dict, empresas: dict | None, shas: dict) -> dict:

    resultado = {
        "originales": _huella(sorted((o["archivo"], o.get("nombre"), o.get("de"), shas[str(o["origen"])])
                                     for o in originales)),
        "inventario": _sha_o_vacio(args.inventario),
        "reglas_experiencia": _sha_o_vacio(Path(__file__).parent / "rules/sustento_experiencia_v1.json"),
        "obras": _huella([_sha_o_vacio(args.approved), sorted((str(k), v) for k, v in estados.items())]),
        "checklist": _sha_o_vacio(args.requisitos),
        "formatos": _huella([sorted((f["aseguradora"], f["resto"], shas[str(f["origen"])], f.get("editado", False), f.get("scope") or "")
                                    for f in formatos),
                             sorted((n["aseguradora"], n["nombre"], n["estado"]) for n in no_salieron)]),
        "configuracion": _huella([VERSION_ZIP, args.cliente, args.expediente, args.generacion, args.fecha,
                                  empresas, list(args.aviso), bool(getattr(args, 'sin_pdf', False)),
                                  bool(getattr(args, 'nombres_originales', False))]),
    }
    if getattr(args, "separacion", None):
        resultado["separacion_revisada"] = _sha_o_vacio(args.separacion)
    if getattr(args, "proyecto", None):
        resultado["proyecto"] = _sha_o_vacio(args.proyecto)
    return resultado


def leer_registro(path: Path | None) -> dict:
    vacio = {"formato": FORMATO_REGISTRO, "versiones": []}
    if path is None or not path.is_file():
        return vacio
    try:
        registro = json.loads(path.read_text(encoding="utf-8"))
        if registro.get("formato") != FORMATO_REGISTRO or not isinstance(registro.get("versiones"), list):
            raise ValueError("formato desconocido")
        return registro
    except Exception as exc:

        log.warning("Registro de versiones ilegible (%s): %s; se arma una versión nueva", path, exc)
        return vacio


def escribir_registro(path: Path, registro: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def ruta_version(out: Path, n: int) -> Path:
    return out if n == 1 else out.with_name(f"{out.stem}__v{n}{out.suffix}")


def siguiente_version(out: Path, registro: dict) -> tuple[int, Path]:
    n = max([v.get("version", 0) for v in registro["versiones"]] + [0]) + 1
    while ruta_version(out, n).exists():
        n += 1
    return n, ruta_version(out, n)


def escribir(out: Path, raiz_zip: str, entradas: list[dict], indice: str,
             directorios: list[str] | None = None) -> None:
    parcial = out.with_name(out.name + ".parcial")
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(parcial, "w", zipfile.ZIP_DEFLATED) as z:
            for c in directorios if directorios is not None else ez.CARPETAS:
                z.writestr(zipfile.ZipInfo(ez.ruta_segura(raiz_zip, c) + "/", date_time=(2026, 1, 1, 0, 0, 0)), b"")
            for e in entradas:
                info = zipfile.ZipInfo(ez.ruta_segura(raiz_zip, e["destino"]),
                                       date_time=_fecha_zip(e.get("origen") or e["fuente"]))
                info.compress_type = zipfile.ZIP_DEFLATED
                if "datos" in e:
                    z.writestr(info, e["datos"])
                    continue
                with open(e["origen"], "rb") as src, z.open(info, "w") as dst:
                    for bloque in iter(lambda: src.read(1 << 20), b""):
                        dst.write(bloque)
            z.writestr(zipfile.ZipInfo(ez.ruta_segura(raiz_zip, ez.INDICE), date_time=(2026, 1, 1, 0, 0, 0)),
                       indice.encode("utf-8"))
        verificar(parcial, raiz_zip, entradas)
        os.replace(parcial, out)
    finally:
        if parcial.exists():
            parcial.unlink()


def _fecha_zip(path: Path) -> tuple:
    import time
    t = time.localtime(max(path.stat().st_mtime, 315532800))
    return t[:6]


def verificar(path: Path, raiz_zip: str, entradas: list[dict]) -> None:
    with zipfile.ZipFile(path) as z:
        malo = z.testzip()
        if malo:
            raise ValueError(f"El ZIP quedó dañado en {malo}")
        nombres = set(z.namelist())
        for n in nombres:
            if n.startswith("/") or ".." in n.split("/") or ":" in n:
                raise ValueError(f"Entrada insegura en el ZIP: {n}")
        for e in entradas:
            nombre = ez.ruta_segura(raiz_zip, e["destino"])
            if nombre not in nombres:
                raise ValueError(f"Falta en el ZIP: {nombre}")
            h = hashlib.sha256()
            with z.open(nombre) as f:
                for bloque in iter(lambda: f.read(1 << 20), b""):
                    h.update(bloque)
            if h.hexdigest() != e["sha256"]:
                raise ValueError(f"{nombre} no coincide con su original")
            if "datos" in e:
                from pypdf import PdfReader
                if len(PdfReader(io.BytesIO(z.read(nombre))).pages) != e["hasta"] - e["desde"] + 1:
                    raise ValueError(f"{nombre}: el recorte no tiene las páginas {e['desde']}-{e['hasta']}")
                if e.get("paginas_fuente"):
                    from _expediente_experiencias import verificar_paginas
                    verificar_paginas(z.read(nombre), e["paginas_fuente"], _huella_pagina)


def verificar_originales(originales: list[dict], entradas: list[dict]) -> None:
    enteros = {str(e["origen"]) for e in entradas if e.get("origen")}
    faltan = [o["archivo"] for o in originales if str(o["origen"]) not in enteros]
    if faltan:
        raise ValueError(f"Quedarían fuera del ZIP: {', '.join(faltan)}")


def run(args: argparse.Namespace) -> dict:
    inventario_path = Path(args.inventario)
    if not inventario_path.is_file():
        raise FileNotFoundError(
            f"No hay inventario de documentos ({inventario_path}): sin él no se sabe a qué carpeta va"
            " cada archivo. Vuelve a «Revisar documentos» (no repite el OCR).")
    inventario = json.loads(inventario_path.read_text(encoding="utf-8"))
    raiz = Path(args.originales)
    if not raiz.is_dir():
        raise FileNotFoundError(f"No existe la carpeta de originales: {raiz}")
    documentos = (json.loads(Path(args.documentos).read_text(encoding="utf-8"))
                  if args.documentos else None)
    requisitos = None
    if args.requisitos and Path(args.requisitos).is_file():
        requisitos = json.loads(Path(args.requisitos).read_text(encoding="utf-8"))
    approved = None
    if args.approved and Path(args.approved).is_file():
        approved = json.loads(Path(args.approved).read_text(encoding="utf-8"))
    empresas = (json.loads(Path(args.empresas).read_text(encoding="utf-8"))
                if args.empresas and Path(args.empresas).is_file() else None)
    out = Path(args.out)
    registro_path = Path(args.registro) if args.registro else None
    if args.comprobar and registro_path is None:
        raise ValueError("--comprobar necesita --registro: sin él no hay con qué comparar")
    formatos_dir = Path(args.formatos_dir) if args.formatos_dir else None

    originales = originales_de(raiz, documentos)
    import _expediente_proyecto
    proyecto = _expediente_proyecto.leer(getattr(args, "proyecto", None), originales)
    if args.formatos:
        formatos, no_salieron = formatos_de_lista(
            json.loads(Path(args.formatos).read_text(encoding="utf-8")), formatos_dir)
    else:
        formatos, no_salieron = formatos_de(formatos_dir, out), []
    estados = estados_de_compilacion(Path(args.compilacion) if args.compilacion else None)
    notas = avisos_revision_manual(Path(args.compilacion) if args.compilacion else None,
                                  {f.get("aseguradora", "").casefold() for f in formatos})

    args = argparse.Namespace(**{**vars(args), "aviso": list(dict.fromkeys([*(args.aviso or []), *notas]))})
    shas = {str(p): _sha(p) for p in {o["origen"] for o in originales} | {f["origen"] for f in formatos}}

    huellas = huellas_de(args, originales, formatos, no_salieron, estados, empresas, shas)
    huella_total = _huella(huellas)
    registro = leer_registro(registro_path)
    ultima = registro["versiones"][-1] if registro["versiones"] else None
    zip_ultima = out.parent / ultima["zip"] if ultima and ultima.get("zip") else None
    if args.comprobar:
        if zip_ultima is None or not zip_ultima.is_file():
            return {"ok": True, "al_dia": False, "cambios": ["sin_zip"], "zip": None, "version": None,
                    "versiones": len(registro["versiones"])}
        cambios = [k for k, v in huellas.items() if (ultima.get("huellas") or {}).get(k) != v]
        return {"ok": True, "al_dia": not cambios, "cambios": cambios, "zip": str(zip_ultima),
                "version": ultima.get("version"), "versiones": len(registro["versiones"])}
    if (ultima and ultima.get("huella_entradas") == huella_total and zip_ultima is not None
            and zip_ultima.is_file() and _sha(zip_ultima) == ultima.get("sha256_zip")):
        log.info("Nada cambió desde la versión %s: se reutiliza %s", ultima.get("version"), zip_ultima)
        return {**(ultima.get("resumen") or {}), "ok": True, "out": str(zip_ultima), "reutilizado": True,
                "version": ultima.get("version"), "versiones": len(registro["versiones"])}
    version, destino = siguiente_version(out, registro) if registro_path else (1, out)

    if not getattr(args, 'sin_pdf', False):
        formatos = completar(formatos, Path(__file__).resolve().parents[1] / '.tmp/pdf_formatos')

    lista_obras = ez.obras(approved, estados, empresas, dt.date.fromisoformat(args.fecha))
    paginas_pdf = {ez.clave_de(o["archivo"]): paginas_de(o["origen"])
                   for o in originales if str(o["origen"]).lower().endswith(".pdf")}
    entradas = ez.plan(originales, inventario, formatos, lista_obras, paginas_pdf,
                       ez.titulares_por_ruc(approved))
    originales_fuera_zip = set()
    if getattr(args, "separacion", None):
        revisada = json.loads(Path(args.separacion).read_text(encoding="utf-8"))
        entradas = ez.aplicar_separacion_revisada(entradas, originales, revisada, paginas_pdf,
                                                  shas, lista_obras, originales_fuera_zip)
    estructura = actores.estructura(args.cliente, approved, empresas, originales)
    entradas = actores.organizar(entradas, lista_obras, estructura,
                                 not getattr(args, 'nombres_originales', False))
    entradas = ez.filtrar_experiencias_revisadas(entradas, lista_obras, args.aviso)
    recortador = Recortador()
    for e in entradas:
        if e.get("fuente"):
            e["datos"] = recortador.recortar(e["fuente"], e["desde"], e["hasta"])
            e["sha256"] = hashlib.sha256(e["datos"]).hexdigest()
        else:
            e["sha256"] = shas.get(str(e["origen"])) or _sha(e["origen"])
    recortes = sum(1 for e in entradas if e.get("fuente"))
    from _expediente_experiencias import consolidar
    entradas = consolidar(entradas, lista_obras, _huella_pagina)
    from _expediente_finanzas import unir as unir_rentas
    entradas, rentas_fuera_zip, avisos_rentas = unir_rentas(entradas, _huella_pagina)
    args.aviso += avisos_rentas
    fuera_rentas = [o["archivo"] for o in originales if str(o["origen"]) in rentas_fuera_zip]
    if fuera_rentas:
        args.aviso.append("Originales de Finanzas conservados fuera del ZIP, en el expediente fuente"
                          " (todas sus páginas están en las rentas unidas): " + "; ".join(fuera_rentas))
    proyecto_registro = None
    if proyecto:
        entradas, proyecto_registro = _expediente_proyecto.aplicar(entradas, originales, proyecto,
            Path(__file__).resolve().parents[1] / ".tmp/proyecto_zip", lista_obras)
        args.aviso += proyecto_registro["avisos"]
        args.aviso += ["Original de Proyecto conservado fuera del ZIP, en el expediente fuente: " + a
                       for a in proyecto_registro["originales_fuera_del_zip"]]
    ez.avisar_originales_fuera(entradas, originales, originales_fuera_zip, args.aviso)
    omitidos_archivo = {o["archivo"] for o in originales if str(o["origen"]) in originales_fuera_zip}
    retirados = (omitidos_archivo | set((proyecto_registro or {}).get("originales_fuera_del_zip", []))
                 | {o["archivo"] for o in originales if str(o["origen"]) in rentas_fuera_zip})
    verificar_originales([o for o in originales if o["archivo"] not in retirados], entradas)
    if any(_sha(o["origen"]) != shas[str(o["origen"])] for o in originales):
        raise ValueError("Un original cambió mientras se preparaba el ZIP; vuelve a comprobar el expediente")
    texto = ez.indice(entradas, requisitos, {"cliente": args.cliente, "expediente": args.expediente,
                                             "generacion": args.generacion, "fecha": args.fecha},
                      lista_obras, list(args.aviso) + avisos_inventario(inventario), no_salieron,
                      estructura)
    raiz_zip = ""
    escribir(destino, raiz_zip, entradas, texto, estructura["directorios"])
    out = destino

    carpetas = {c: sum(e["carpeta"] == c for e in entradas) for c in ez.CARPETAS}
    faltan = verificar_ = 0
    if requisitos:
        lineas = [l for p in requisitos.get("participantes", []) for l in p.get("requisitos", [])]
        lineas += (requisitos.get("comun") or {}).get("requisitos", [])
        faltan = sum(l.get("estado") in ("falta", "vencido") for l in lineas)
        verificar_ = sum(l.get("estado") == "verificar" for l in lineas)
    resultado = {"ok": True, "out": str(out), "carpeta_raiz": raiz_zip, "carpetas": carpetas,
                 "estructura": VERSION_ZIP,
                 "actores": [{"nombre": a["carpeta"], "tipo": a["tipo"]} for a in estructura["actores"]],
                 "raiz": 0, "originales_sin_categoria": sum(e["carpeta"] is None for e in entradas),
                 "formatos": carpetas[ez.FORMATOS], "originales": len(originales),
                 "faltantes": faltan, "verificar": verificar_, "con_checklist": requisitos is not None,
                 "con_obras": approved is not None,
                 "obras": len({e["obra"] for e in entradas if e.get("obra")}),
                 "obras_total": len(lista_obras),
                 "recortes": recortes,
                 "experiencias_consolidadas": sum(bool(e.get("paginas_fuente")) and e["carpeta"] == ez.EXPERIENCIA_DIR for e in entradas),
                 "separados": sum(1 for e in entradas if e.get("separado")),
                 "sin_asociar": sum(e.get("sin_asociar", 0) for e in entradas),
                 "avisos_obras": sum(len(o["notas"]) for o in lista_obras),
                 "formatos_no_salieron": len(no_salieron),
                 "reutilizado": False, "version": version,
                 "versiones": len(registro["versiones"]) + (1 if registro_path else 0)}
    if proyecto_registro:
        resultado["proyecto"] = proyecto_registro
    if registro_path:
        registro["versiones"].append({
            "version": version, "zip": destino.name,
            "fecha": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "huella_entradas": huella_total, "huellas": huellas, "sha256_zip": _sha(destino),
            "resumen": {k: v for k, v in resultado.items() if k not in ("ok", "out")}})
        escribir_registro(registro_path, registro)
    log.info("ZIP %s: %s; %d en la raíz; %d de %d obra(s) con documentos; %d recorte(s)", out,
             ", ".join(f"{k} {v}" for k, v in carpetas.items()), resultado["raiz"], resultado["obras"],
             resultado["obras_total"], resultado["recortes"])
    return resultado


def main() -> int:
    args = parse_args()
    try:
        result = run(args)
    except Exception as exc:
        log.exception("Falló el expediente ZIP")
        log.error("%s", exc)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
