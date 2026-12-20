import datetime as dt
import hashlib
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from _anexo1 import ruc_ok
from _derivados import MESES_NUMERO, parse_fecha
from _document_text import SEPARADOR_CAPA

REGLAS_DEFECTO = Path(__file__).resolve().parent / "rules" / "tipos_documento_v1.json"
FORMATO = "inventario-documentos-1"
SIN_CLASIFICAR = "sin_clasificar"
ETIQUETA_SIN_CLASIFICAR = "Sin reconocer"

ALTA, MEDIA, BAJA = "alta", "media", "baja"

_PAGINA_RE = re.compile(r"^=== PAGINA (\d+) ===[ \t]*\n?", re.M)
_MARCA_RE = re.compile(r"\bPAG(?:INA|\.)?\s*:?\s*(\d{1,3})\s*(?:DE|OF|/)\s*(\d{1,3})\b")


def cargar_reglas(path: str | Path | None = None) -> dict:
    ruta = Path(path) if path else REGLAS_DEFECTO
    reglas = json.loads(ruta.read_text(encoding="utf-8"))
    for clave in ("version", "tipos", "lineas_titulo", "largo_titulo", "inicio_maximo", "lineas_cambio",
                  "largo_mayusculas"):
        if clave not in reglas:
            raise ValueError(f"{ruta}: las reglas de tipos de documento no traen `{clave}`")
    compilado = {}
    for tipo, r in reglas["tipos"].items():
        for clave in ("etiqueta", "encabezados"):
            if not r.get(clave):
                raise ValueError(f"{ruta}: el tipo `{tipo}` no trae `{clave}`")
        if not r.get("categoria") and not r.get("generico"):
            raise ValueError(f"{ruta}: el tipo `{tipo}` no trae `categoria`")
        cuerpo = r.get("cuerpo") or {}
        refina = cuerpo.get("refina") or {}
        for destino in refina:
            if destino not in reglas["tipos"]:
                raise ValueError(f"{ruta}: `{tipo}` refina a `{destino}`, que no es un tipo")
        compilado[tipo] = {
            "encabezados": [re.compile(p) for p in r["encabezados"]],
            "excluye": [re.compile(p, re.M) for p in cuerpo.get("excluye", [])],
            "requiere": [re.compile(p, re.M) for p in cuerpo.get("requiere", [])],
            "refina": {d: [re.compile(p) for p in ps] for d, ps in refina.items()},
            "nombre": [re.compile(p) for p in r.get("nombre", [])],
            "frases": [re.compile(p) for p in r.get("frases", [])],
            "generico": bool(r.get("generico")),
            "no_cede": bool(r.get("no_cede")),
            "incluye_salvo": {d: [re.compile(p) for p in ps]
                              for d, ps in (r.get("incluye_salvo") or {}).items()},
        }
        for otro in r.get("incluye", []):
            if otro not in reglas["tipos"]:
                raise ValueError(f"{ruta}: `{tipo}` incluye `{otro}`, que no es un tipo")
        for otro in r.get("incluye_salvo", {}):
            if otro not in r.get("incluye", []):
                raise ValueError(f"{ruta}: `{tipo}` tiene `incluye_salvo` para `{otro}`, que no incluye")
    reglas["_compilado"] = compilado
    return reglas


def normalizar(texto: str) -> str:
    texto = (texto or "").replace("º", "°")
    plano = "".join(c for c in unicodedata.normalize("NFKD", texto)
                    if not unicodedata.combining(c)).upper()
    return "\n".join(re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in plano.splitlines())


def paginas_de_volcado(texto: str) -> list[tuple[str, str]]:
    partes = _PAGINA_RE.split(texto or "")[1:]
    paginas = []
    for i in range(0, len(partes), 2):
        completa = partes[i + 1]
        paginas.append((completa.split(SEPARADOR_CAPA, 1)[0], completa))
    return paginas


def _lineas_titulo(principal: str, reglas: dict) -> list[tuple[int, str, str]]:
    out = []
    previa = ""
    for pos, original in enumerate(ln for ln in principal.splitlines() if ln.strip()):
        if pos >= reglas["lineas_titulo"]:
            break
        norm = _SELLO.sub("", normalizar(original))
        if norm and not _ETIQUETA_CLAUSULA.search(previa):
            out.append((pos, norm, _SELLO.sub("", original.strip())))
        previa = norm
    return out


_ETIQUETA_CLAUSULA = re.compile(
    r"^\W*CLAUSULA\b[^:]*[:.\-]?\s*$|^\W*(PRIMERA|SEGUNDA|TERCERA|CUARTA|QUINTA|SEXTA|SEPTIMA|SETIMA"
    r"|OCTAVA|NOVENA|DECIMA|UNDECIMA|DUODECIMA)\b[^:]{0,20}[:.\-]+\s*$")


_SELLO = re.compile(r"^(?:\d{1,2}/\d{1,2}/\d{2,4},?\s+\d{1,2}:\d{2}\s*|[A-Z]{1,3}\d{1,5}:\s*)", re.I)


_PREFIJO_OCR = re.compile(r"(?:[^\w\s)]|\b[A-Z]{1,2}\b(?!\))|\s)*")


def _empieza_en_mayuscula(original: str, coincidencia: str) -> bool:
    primera = coincidencia.split()[0] if coincidencia.split() else ""
    for palabra in original.split():
        if primera and normalizar(palabra).startswith(primera[:4]):
            inicial = next((c for c in palabra if c.isalpha()), "")
            return inicial.isupper()
    return True


def es_titulo(norm: str, original: str, m: re.Match, reglas: dict) -> bool:
    if (len(norm) > reglas["largo_titulo"] or m.start() > reglas["inicio_maximo"]
            or _PREFIJO_OCR.fullmatch(norm[:m.start()]) is None):
        return False
    letras = [c for c in original if c.isalpha()]
    if not letras or not _empieza_en_mayuscula(original, m.group(0)):
        return False
    if len(norm) <= reglas["largo_mayusculas"] and sum(c.isupper() for c in letras) >= 0.6 * len(letras):
        return True
    return sum(c.isalpha() for c in m.group(0)) >= 0.6 * sum(c.isalpha() for c in norm)


def tipo_de_pagina(principal: str, completa: str, reglas: dict) -> dict | None:
    cuerpo = None
    generico = None
    for pos, norm, original in _lineas_titulo(principal, reglas):
        if generico and pos > generico["posicion"] + _CEDE_GENERICO:
            return generico
        mejores = []
        for tipo, c in reglas["_compilado"].items():
            for patron in c["encabezados"]:
                m = patron.search(norm)
                if m and es_titulo(norm, original, m, reglas):
                    mejores.append((1, m.end() - m.start(), tipo))
                    break
            else:
                for patron in c["frases"]:
                    m = patron.search(norm)
                    if m:
                        mejores.append((0, m.end() - m.start(), tipo))
                        break
        for titulo, _, tipo in sorted(mejores, key=lambda x: (-x[0], -x[1])):
            c = reglas["_compilado"][tipo]
            if c["excluye"] or c["refina"] or c["requiere"]:
                cuerpo = cuerpo if cuerpo is not None else normalizar(completa)
            if any(p.search(cuerpo) for p in c["excluye"]):
                continue
            if c["requiere"] and not any(p.search(cuerpo) for p in c["requiere"]):
                continue
            confianza = ALTA if titulo else MEDIA
            for destino, patrones in c["refina"].items():
                if any(p.search(cuerpo) for p in patrones):
                    tipo, confianza = destino, MEDIA
                    break
            hallado = {"tipo": tipo, "confianza": confianza, "motivo": original[:120], "posicion": pos}

            if not c["generico"] or c["no_cede"]:
                return hallado
            generico = generico or hallado
    return generico


_CEDE_GENERICO = 3


def marca_de_pagina(principal: str) -> tuple[int, int] | None:
    for m in _MARCA_RE.finditer(normalizar(principal)):
        k, n = int(m.group(1)), int(m.group(2))
        if 1 <= k <= n:
            return k, n
    return None


def tipo_por_nombre(nombre: str, reglas: dict) -> str | None:
    plano = normalizar(Path(nombre).stem.replace("_", " "))
    for tipo, c in reglas["_compilado"].items():
        if any(p.search(plano) for p in c["nombre"]):
            return tipo
    return None


_FECHA = r"(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{1,2}\s+DE\s+[A-Z]+\s+(?:DE|DEL)\s+\d{4})"


_EMISION_RES = [
    re.compile(r"FECHA(?: Y HORA)?(?: DE)? (?:EMISION|IMPRESI[O0]?N|EXPEDICION)\W{0,12}" + _FECHA),
    re.compile(r"HORA Y FECHA\W*(?:A LAS\W*)?" + _FECHA),

    re.compile(r"A LAS\W*\d{1,2}:\d{2}(?::\d{2})?\W*HORAS DEL\s+" + _FECHA),
    re.compile(r"PUBLICIDAD N\W{0,4}\s*\d{4}\s*-\s*\d+\W*" + _FECHA),

    re.compile(r"\bIMPRESI[O0]?N\W{0,4}" + _FECHA),
    re.compile(r"EMITID[OA] EL\W{0,3}" + _FECHA),
    re.compile(r"\bLIMA,\s*(\d{1,2}/\d{1,2}/\d{4})"),

    re.compile(r"\A\s*(\d{1,2}/\d{1,2}/\d{2}),\s*\d{1,2}:\d{2}"),
]
_EJERCICIO_RES = [re.compile(r"RENTA ANUAL\W{0,3}(20\d\d)\b"),
                  re.compile(r"EJERCICIO(?: GRAVABLE| FISCAL)?\W{0,3}(20\d\d)\b"),
                  re.compile(r"PERIODO(?: TRIBUTARIO)?\W{0,3}(20\d\d)\b"),

                  re.compile(r"PERIODO\W{0,3}(20\d\d)13\b")]
_CORTE_RE = re.compile(r"\bAL\s+(\d{1,2}\s+DE\s+[A-Z]+\s+(?:DE|DEL)\s+\d{4}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4})")
_RUC_RE = re.compile(r"(?<!\d)((?:10|15|17|20)\d{9})(?!\d)")
_DNI_RE = re.compile(r"\bDNI\b\W{0,6}(?:N\W{0,3})?(\d{8})(?!\d)")


def fecha_literal(literal: str) -> dt.date | None:
    literal = literal.strip()
    m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2})", literal)
    if m:
        literal = f"{m.group(1)}/{m.group(2)}/20{m.group(3)}"
    m = re.fullmatch(r"(\d{1,2})\s+DE\s+([A-Z]+)\s+(?:DE|DEL)\s+(\d{4})", literal)
    if m:
        mes = MESES_NUMERO.get(m.group(2).lower())
        try:
            return dt.date(int(m.group(3)), mes, int(m.group(1))) if mes else None
        except ValueError:
            return None
    return parse_fecha(literal.replace(".", "/").replace("-", "/"))


_CADUCIDAD_RE = re.compile(r"CADUCIDAD")
_CADUCIDAD_FECHA_RE = re.compile(r"(?<!\d)(\d{2})[ ./-]?(\d{2})[ ./-]?((?:19|20)\d{2})(?!\d)")
_CADUCIDAD_VENTANA = 160
_CADUCIDAD_ANIOS = (2005, 2060)


def caducidad_de(textos: list[str]) -> dict | None:
    from _parse_dni import parse_mrz
    mrz = parse_mrz("\n".join(textos)).get("fecha_caducidad")
    if mrz == "NO CADUCA":
        return {"tipo": "caducidad", "valor": "no_caduca", "linea": "MRZ"}
    if mrz:
        fecha = parse_fecha(mrz)
        if fecha:
            return {"tipo": "caducidad", "valor": fecha.isoformat(), "linea": "MRZ"}
    for norm in (normalizar(t) for t in textos):
        for m in _CADUCIDAD_RE.finditer(norm):
            ventana = norm[m.end():m.end() + _CADUCIDAD_VENTANA]
            if "NO CADUCA" in ventana[:60]:
                return {"tipo": "caducidad", "valor": "no_caduca", "linea": _linea_de(norm, m.start())}
            fechas = []
            for f in _CADUCIDAD_FECHA_RE.finditer(ventana):
                try:
                    fecha = dt.date(int(f.group(3)), int(f.group(2)), int(f.group(1)))
                except ValueError:
                    continue
                if _CADUCIDAD_ANIOS[0] <= fecha.year <= _CADUCIDAD_ANIOS[1]:
                    fechas.append(fecha)
            if fechas:
                return {"tipo": "caducidad", "valor": max(fechas).isoformat(),
                        "linea": _linea_de(norm, m.start())}
    return None


def fecha_de_tramo(clase: str | None, textos: list[str]) -> dict | None:
    if not clase:
        return None
    if clase == "caducidad":
        return caducidad_de(textos)
    normas = [normalizar(t) for t in textos]
    patrones = {"ejercicio": _EJERCICIO_RES, "emision": _EMISION_RES, "corte": [_CORTE_RE]}.get(clase, [])
    for patron in patrones:
        for norm in normas:
            for m in patron.finditer(norm):
                if clase == "ejercicio":
                    return {"tipo": clase, "valor": m.group(1), "linea": _linea_de(norm, m.start())}
                fecha = fecha_literal(m.group(1))
                if fecha:
                    return {"tipo": clase, "valor": fecha.isoformat(), "linea": _linea_de(norm, m.start())}
    return None


def _linea_de(texto: str, pos: int) -> str:
    inicio = texto.rfind("\n", 0, pos) + 1
    fin = texto.find("\n", pos)
    return texto[inicio:fin if fin >= 0 else None].strip()[:120]


def identificadores(textos: list[tuple[int, str]], *, titulares_dni: bool = False) -> tuple[list[dict], list[dict]]:
    rucs: dict[str, int] = {}
    dnis: dict[str, int] = {}
    titulares: dict[str, int] = {}
    for pagina, texto in textos:
        norm = normalizar(texto)
        for m in _RUC_RE.finditer(norm):
            if ruc_ok(m.group(1)):
                rucs.setdefault(m.group(1), pagina)
        if not titulares_dni:
            for m in _DNI_RE.finditer(norm):
                dnis.setdefault(m.group(1), pagina)

        if "<PER" in texto.upper().replace(" ", ""):
            from _parse_dni import parse_mrz, tarjetas_mrz
            numeros = [t["numero"] for t in tarjetas_mrz(texto)]
            if not numeros:
                numero = parse_mrz(texto).get("numero")
                numeros = [numero] if numero else []
            for numero in numeros:
                dnis.setdefault(numero, pagina)
                titulares.setdefault(numero, pagina)

            if titulares_dni and numeros:
                continue

        if titulares_dni:
            from _parse_dni import numeros_cui
            for numero in numeros_cui(texto):
                titulares.setdefault(numero, pagina)
        for m in _DNI_RE.finditer(norm):
            dnis.setdefault(m.group(1), pagina)
    return ([{"numero": n, "pagina": p} for n, p in rucs.items()],
            [{"numero": n, "pagina": p} for n, p in
             (titulares if titulares_dni and titulares else dnis).items()])


def _nuevo(tipo: str, desde: int, confianza: str | None, motivo: str | None) -> dict:
    return {"tipo": tipo, "desde": desde, "hasta": desde, "confianza": confianza, "motivo": motivo}


def _es_aparte(reglas: dict, abierto: str, incluido: str, completa: str) -> bool:
    patrones = reglas["_compilado"][abierto]["incluye_salvo"].get(incluido, [])
    if not patrones:
        return False
    cuerpo = normalizar(completa)
    return any(p.search(cuerpo) for p in patrones)


def _valor_separa(regla: dict, completa: str) -> dict | None:
    if regla.get("separa_por") == "fecha":
        return fecha_de_tramo(regla.get("fecha"), [completa])
    if regla.get("separa_por") == "ruc":
        ruc = next((m.group(1) for m in _RUC_RE.finditer(normalizar(completa)) if ruc_ok(m.group(1))), None)
        return {"valor": ruc} if ruc else None
    return None


def tramos(paginas: list[tuple[str, str]], reglas: dict, nombre: str = "") -> list[dict]:
    tipos = reglas["tipos"]
    out: list[dict] = []
    actual = None
    marca_previa = None
    fecha_actual = None
    for i, (principal, completa) in enumerate(paginas, start=1):
        det = tipo_de_pagina(principal, completa, reglas)
        marca = marca_de_pagina(principal)
        abre = None
        fecha = None
        regla_actual = tipos.get(actual["tipo"], {}) if actual else {}
        if det and det["tipo"] in regla_actual.get("incluye", ()) and not _es_aparte(
                reglas, actual["tipo"], det["tipo"], completa):
            det = None

        termino = actual is not None and actual["tipo"] != SIN_CLASIFICAR and (
            (marca_previa and marca_previa[0] == marca_previa[1] and (marca is None or marca[0] == 1))
            or (regla_actual.get("cada_pagina") and (det is None or det["tipo"] != actual["tipo"]))
            or i - actual["desde"] + 1 > regla_actual.get("max_paginas", len(paginas)))
        if regla_actual.get("absorbe"):
            pass
        elif det and (termino or actual is None or actual["tipo"] == SIN_CLASIFICAR
                      or det["posicion"] < reglas["lineas_cambio"] or (marca and marca[0] == 1)):
            regla = tipos[det["tipo"]]
            fecha = _valor_separa(regla, completa)

            if (termino or actual is None or det["tipo"] != actual["tipo"]
                    or (regla.get("repite_abre") and not (marca and marca[0] > 1))
                    or (marca and marca[0] == 1 and i > actual["desde"])
                    or (fecha and fecha_actual and fecha["valor"] != fecha_actual["valor"])):
                abre = det
        elif termino:
            abre = {"tipo": SIN_CLASIFICAR, "confianza": None, "motivo": None}
        if abre:
            if actual:
                out.append(actual)
            actual = _nuevo(abre["tipo"], i, abre["confianza"], abre["motivo"])
            fecha_actual = fecha
        elif actual is None:
            actual = _nuevo(SIN_CLASIFICAR, i, None, None)
        elif fecha and fecha_actual is None:
            fecha_actual = fecha
        actual["hasta"] = i
        marca_previa = marca
    if actual:
        out.append(actual)

    if out and all(t["tipo"] == SIN_CLASIFICAR for t in out):
        por_nombre = tipo_por_nombre(nombre, reglas)
        if por_nombre:
            out = [{"tipo": por_nombre, "desde": 1, "hasta": len(paginas), "confianza": BAJA,
                    "motivo": f"nombre del archivo: {Path(nombre).name}"[:120]}]
    _comprobar_cobertura(out, len(paginas))
    for t in out:
        _completar(t, paginas, reglas)
    return [_ordenado(t) for t in out]


def _completar(t: dict, paginas: list[tuple[str, str]], reglas: dict) -> None:
    regla = reglas["tipos"].get(t["tipo"], {})
    t["etiqueta"] = regla.get("etiqueta", ETIQUETA_SIN_CLASIFICAR)
    t["categoria"] = regla.get("categoria")
    t["generico"] = bool(regla.get("generico"))
    textos = [paginas[p - 1][1] for p in range(t["desde"], t["hasta"] + 1)]
    t["fecha"] = fecha_de_tramo(regla.get("fecha"), textos)
    t["rucs"], t["dnis"] = identificadores(
        list(zip(range(t["desde"], t["hasta"] + 1), textos)), titulares_dni=t["tipo"] == "dni")


def _comprobar_cobertura(out: list[dict], total: int) -> None:
    esperado = 1
    for t in out:
        if t["desde"] != esperado or t["hasta"] < t["desde"]:
            raise ValueError("Los tramos no cubren el documento exactamente una vez")
        esperado = t["hasta"] + 1
    if total and esperado != total + 1:
        raise ValueError("Los tramos no cubren el documento exactamente una vez")


def _ordenado(t: dict) -> dict:
    claves = ("tipo", "etiqueta", "categoria", "generico", "desde", "hasta", "confianza", "motivo",
              "fecha", "rucs", "dnis")
    return {k: t.get(k) for k in claves}


def unidad_de(doc: dict) -> str:
    if doc.get("unidad"):
        return doc["unidad"]
    return "pagina" if str(doc.get("file", "")).lower().endswith(".pdf") else "bloque_logico"


def documento(doc: dict, texto: str, reglas: dict) -> dict:
    paginas = paginas_de_volcado(texto)
    unidad = unidad_de(doc)
    avisos = []
    total = doc.get("pages_total")
    if isinstance(total, int) and total != len(paginas):
        avisos.append(f"el índice dice {total} página(s) y el texto trae {len(paginas)}")
    if not paginas:
        lista = []
    elif unidad == "pagina":
        lista = tramos(paginas, reglas, doc["file"])
    else:

        det = next((d for d in (tipo_de_pagina(p, c, reglas) for p, c in paginas) if d), None)
        if det:
            t = _nuevo(det["tipo"], 1, det["confianza"], det["motivo"])
        else:
            por_nombre = tipo_por_nombre(doc["file"], reglas)
            t = (_nuevo(por_nombre, 1, BAJA, f"nombre del archivo: {Path(doc['file']).name}"[:120])
                 if por_nombre else _nuevo(SIN_CLASIFICAR, 1, None, None))
        t["hasta"] = len(paginas)
        _completar(t, paginas, reglas)
        lista = [_ordenado(t)]
    out = {"file": doc["file"], "txt": doc.get("txt"), "unidad": unidad, "pages_total": len(paginas),
           "tramos": lista}
    if avisos:
        out["avisos"] = avisos
    return out


def huella_reglas(reglas: dict) -> str:
    plano = {k: v for k, v in reglas.items() if k != "_compilado"}
    return hashlib.sha256(json.dumps(plano, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def inventario(texto_dir: str | Path, reglas: dict) -> dict:
    texto_dir = Path(texto_dir)
    indice_path = texto_dir / "index.json"
    if not indice_path.is_file():
        raise FileNotFoundError(f"{texto_dir} no es un volcado de texto: no tiene index.json")
    indice = json.loads(indice_path.read_text(encoding="utf-8"))
    sin_leer = {d["file"]: d for d in indice.get("sin_leer", []) if d.get("file")}
    documentos = []
    for doc in indice.get("documentos", []):
        txt = texto_dir / (doc.get("txt") or "")
        if not doc.get("txt") or not txt.is_file():
            raise FileNotFoundError(f"Falta el texto de «{doc.get('file')}» en el volcado ({doc.get('txt')})")
        item = documento(doc, txt.read_text(encoding="utf-8", errors="replace"), reglas)
        if doc["file"] in sin_leer:
            item["paginas_sin_leer"] = sin_leer[doc["file"]].get("paginas")
        documentos.append(item)
    return {
        "formato": FORMATO,
        "reglas": reglas["version"],
        "reglas_huella": huella_reglas(reglas),
        "documentos": documentos,
        "duplicados": indice.get("duplicados", []),
        "resumen": resumen(documentos, reglas),
    }


def resumen(documentos: list[dict], reglas: dict) -> dict:
    por_tipo: Counter = Counter()
    varios = 0
    for d in documentos:
        tipos_doc = set()
        for t in d["tramos"]:
            por_tipo[t["tipo"]] += t["hasta"] - t["desde"] + 1
            if t["tipo"] != SIN_CLASIFICAR and not reglas["tipos"].get(t["tipo"], {}).get("generico"):
                tipos_doc.add(t["tipo"])
        varios += len(tipos_doc) > 1
    return {
        "documentos": len(documentos),
        "paginas": sum(d["pages_total"] for d in documentos),
        "paginas_sin_clasificar": por_tipo.get(SIN_CLASIFICAR, 0),
        "archivos_con_varios_tipos": varios,
        "paginas_por_tipo": dict(sorted(por_tipo.items())),
    }
