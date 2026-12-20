import collections
import re
import unicodedata
from difflib import SequenceMatcher


MIN_COLOR = 0.5
TOLERANCIA_TONO = 15
MIN_CARATULAS_COLOR = 3
MAX_FILAS_BLANCA = 0.2
MAX_PALABRAS_BLANCA = 20


MAX_PALABRAS_CARATULA = 60


MIN_ALTO_BLANCA = 0.035


ALTO_TITULO = 0.025
MIN_LINEAS_TITULO_LARGO, MAX_LINEAS_TITULO_LARGO = 3, 10
MAX_PALABRAS_TITULO_LARGO = 60
MAX_FILAS_TITULO_LARGO = 0.3
ALTO_GIRADA = 0.06
MEMBRETE = 0.3
FORMULARIO = re.compile(r"^(SE\w{0,3}ORES|SEOES|SEES|SEFORES|PRESENTE|EVALUADORES)")
ANEXO = re.compile(r"^ANEXO\s*N")


def clave(texto: str) -> str:
    texto = "".join(c for c in unicodedata.normalize("NFKD", texto.upper()) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^A-Z0-9 ]", " ", texto).split())


def parecido(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def caratulas_por_color(medidas: list[dict]) -> tuple[list[int], list[int], int | None]:
    coloreadas = [m for m in medidas if m["color"] >= MIN_COLOR]
    if not coloreadas:
        return [], [], None
    tono = collections.Counter(m["tono"] // 10 for m in coloreadas).most_common(1)[0][0] * 10
    caratulas = [m["pagina"] for m in coloreadas if abs(m["tono"] - tono) <= TOLERANCIA_TONO]
    descartadas = [m["pagina"] for m in coloreadas if m["pagina"] not in caratulas]

    grupos = sum(1 for i, n in enumerate(caratulas) if i == 0 or n != caratulas[i - 1] + 1)
    if grupos < MIN_CARATULAS_COLOR:
        return [], [m["pagina"] for m in coloreadas], tono
    return caratulas, descartadas, tono


def lineas_repetidas(lecturas: dict[int, list[str]], umbral: float = 0.25) -> set[str]:
    lineas = [(n, clave(t)) for n, textos in lecturas.items() for t in textos]
    minimo = max(2, umbral * len(lecturas))
    rep = set()
    for n, k in lineas:
        paginas = {m for m, otra in lineas if m != n and SequenceMatcher(None, k, otra).quick_ratio() >= 0.7
                   and SequenceMatcher(None, k, otra).ratio() >= 0.7}
        if len(paginas) + 1 >= minimo:
            rep.add(k)
    return rep


def _candidatas(cajas: list, alto: int, ancho: int) -> list[tuple]:
    candidatas = []
    for caja, texto in cajas:
        ys, xs = [p[1] for p in caja], [p[0] for p in caja]
        centro = sum(ys) / len(ys)
        sello_derecha = min(xs) > 0.5 * ancho and centro > 0.45 * alto
        if (min(ys) < 0.08 * alto or centro > 0.62 * alto or sello_derecha
                or len(texto.strip()) < 3 or re.fullmatch(r"(P[aá]gina\s*)?\d{1,4}", texto.strip(), re.I)):
            continue
        candidatas.append((max(ys) - min(ys), caja, texto))
    return candidatas


def titulo_caratula(cajas: list[tuple[list, str]], alto: int, ancho: int, repetidas: set[str],
                    ordenar) -> str:

    candidatas = _candidatas(cajas, alto, ancho)
    if not candidatas:
        return ""
    principal = max(candidatas, key=lambda c: c[0])
    base = max(p[1] for p in principal[1])
    grandes = [(c, t) for a, c, t in candidatas if a >= 0.6 * principal[0]
               and (c is principal[1] or min(p[1] for p in c) < base or clave(t) not in repetidas)]
    return " ".join(ordenar(grandes))


def titulos_caratulas(lecturas: dict[int, dict], ordenar) -> dict[int, str]:
    rep = lineas_repetidas({n: [t for _, t in l["cajas"]] for n, l in lecturas.items()})
    return {n: titulo_caratula(l["cajas"], l["alto"], l["ancho"], rep, ordenar) for n, l in lecturas.items()}


def palabras_caratulas(lecturas: dict[int, dict]) -> dict[int, int]:
    rep = lineas_repetidas({n: [t for _, t in l["cajas"]] for n, l in lecturas.items()})
    return {n: sum(len(clave(t).split()) for _, t in l["cajas"] if clave(t) not in rep)
            for n, l in lecturas.items()}


def membrete(tercios: dict[int, list[dict]]) -> set[str]:
    cuenta = collections.Counter(k for ls in tercios.values() for k in {clave(l["t"]) for l in ls})
    return {k for k, c in cuenta.items() if c >= MEMBRETE * len(tercios) and not FORMULARIO.match(k)}


def mayusculas(texto: str) -> float:
    letras = [c for c in texto if c.isalpha()]
    return sum(c.isupper() for c in letras) / len(letras) if letras else 0.0


def es_titulo_largo(lineas: list[dict]) -> bool:
    return (MIN_LINEAS_TITULO_LARGO <= len(lineas) <= MAX_LINEAS_TITULO_LARGO
            and all(l["alto"] >= ALTO_TITULO and mayusculas(l["t"]) >= 0.9 for l in lineas)
            and sum(len(l["t"].split()) for l in lineas) <= MAX_PALABRAS_TITULO_LARGO)


def es_candidata_blanca(filas: float) -> bool:
    return filas <= MAX_FILAS_BLANCA


def lineas_titulo_blanca(lineas: list[dict], quitar: set[str]) -> list[dict]:
    candidatas = []
    for linea in lineas:
        t = linea["t"].strip()
        if len(clave(t)) < 3 or re.fullmatch(r"(P[aá]gina\s*)?\d{1,4}", t, re.I):
            continue
        if all(k in linea for k in ("x0", "x1", "y0", "y1")):
            centro = (linea["y0"] + linea["y1"]) / 2

            vertical = linea["x1"] - linea["x0"] < linea["y1"] - linea["y0"]

            if (vertical or linea["y0"] < 0.08 or linea["y0"] > 0.62
                    or (linea["x0"] > 0.5 and centro > 0.45)):
                continue
        candidatas.append(linea)
    tope = max((l["alto"] for l in candidatas), default=0)

    return [l for l in candidatas if clave(l["t"]) not in quitar or l["alto"] >= tope and tope >= MIN_ALTO_BLANCA]


def es_caratula_blanca(lineas: list[dict], quitar: set[str]) -> bool:
    utiles = lineas_titulo_blanca(lineas, quitar)
    palabras = sum(len(l["t"].split()) for l in utiles)
    alto = max((l["alto"] for l in utiles), default=0)
    return (0 < palabras <= MAX_PALABRAS_BLANCA and alto >= MIN_ALTO_BLANCA) or es_titulo_largo(utiles)


def titulo_blanca(lineas: list[dict], quitar: set[str]) -> str:
    utiles = lineas_titulo_blanca(lineas, quitar)
    tope = max((l["alto"] for l in utiles), default=0)
    return " ".join(l["t"] for l in utiles if l["alto"] >= 0.6 * tope)


def caratulas_blancas(tercios: dict[int, list[dict]], completas: dict[int, list[dict]]) -> dict[int, str]:
    quitar = membrete(tercios) | lineas_repetidas({n: [x["t"] for x in v] for n, v in completas.items()})
    return {n: titulo_blanca(v, quitar) for n, v in completas.items() if es_caratula_blanca(v, quitar)}


def num_anexo(texto: str) -> int | None:
    k = clave(texto)
    m = re.match(r"ANEXO\s*N?\s*(\d[0-9OS]{0,2}|[OS]\d\d?)\b|ANEXO\s*N\s*(OS)\b", k)
    if not m:
        return None
    s = (m.group(1) or m.group(2)).replace("O", "0").replace("S", "5")
    return int(s[1:] if len(s) == 3 and s[0] == "2" else s)


GIROS = (0, 90, 270)


def elegir_rotacion(textos_por_grados: dict[int, str], legibilidad) -> int:
    return max(sorted(textos_por_grados), key=lambda g: (legibilidad(textos_por_grados[g]), g == 0))


def segmentar(tercios: dict[int, list[dict]], filas: dict[int, float],
              blancas: dict[int, str] | None = None) -> list[dict]:

    blancas = blancas or {}
    quitar = membrete(tercios)
    lineas = {n: [l for l in ls if clave(l["t"]) not in quitar and len(clave(l["t"])) > 3
                  and not re.fullmatch(r"[\d ]+", clave(l["t"]))] for n, ls in tercios.items()}
    firma = {n: clave(ls[0]["t"]) if ls else "" for n, ls in lineas.items()}
    secciones = []
    for n in sorted(tercios):
        ls = lineas[n]
        claves = [clave(l["t"]) for l in ls]
        i_anexo = next((i for i, k in enumerate(claves[:3]) if ANEXO.match(k)), None)
        i_sen = next((i for i, k in enumerate(claves[:6]) if FORMULARIO.match(k) and k.startswith("SE")), None)
        motivo, titulo = None, ""
        if n in blancas:
            motivo, titulo = "caratula", blancas[n]
        elif i_anexo is not None:
            fin = i_sen if i_sen is not None and i_sen > i_anexo else i_anexo + 2
            motivo, titulo = "anexo", " ".join(l["t"] for l in ls[i_anexo:fin])
        elif i_sen:
            motivo, titulo = "declaracion", " ".join(l["t"] for l in ls[:i_sen])
        elif ls and not ls[0].get("girada") and 0.028 <= ls[0]["alto"] <= 0.08 and (
                (len(ls) <= 6 and filas.get(n, 1) <= MAX_FILAS_BLANCA)

                or (n != min(tercios) and es_titulo_largo(ls) and filas.get(n, 1) <= MAX_FILAS_TITULO_LARGO)):
            motivo = "caratula"
            titulo = " ".join(l["t"] for l in ls if l["alto"] >= 0.6 * ls[0]["alto"])
        elif (len(firma[n]) >= 5 and parecido(firma[n], firma.get(n + 1, "")) >= 0.6
              and parecido(firma[n], firma.get(n - 1, "")) < 0.6):
            motivo, titulo = "encabezado", " / ".join(l["t"] for l in ls[:2])
        if motivo or not secciones:
            secciones.append({"desde": n, "motivo": motivo or "inicio", "titulo": titulo or "Inicio"})
    return unir_caratulas(secciones)


def unir_caratulas(secciones: list[dict]) -> list[dict]:
    unidas = []
    for s in secciones:
        previa = unidas[-1] if unidas else None
        if (previa and previa["motivo"] == "caratula" and s["motivo"] != "caratula"
                and s["desde"] == previa["desde"] + 1 and not previa.get("unida")):
            previa["unida"] = True
            continue
        unidas.append(s)
    for s in unidas:
        s.pop("unida", None)
    return unidas


def cerrar(secciones: list[dict], total: int) -> list[dict]:
    if not secciones or secciones[0]["desde"] != 1:
        secciones = [{"desde": 1, "motivo": "inicio", "titulo": "Inicio (antes del primer corte)"}] + secciones
    for i, s in enumerate(secciones):
        s["hasta"] = secciones[i + 1]["desde"] - 1 if i + 1 < len(secciones) else total
    if sum(s["hasta"] - s["desde"] + 1 for s in secciones) != total or any(s["hasta"] < s["desde"] for s in secciones):
        raise ValueError("Las secciones no cubren el documento exactamente una vez")
    return secciones


CARATULAS = ("caratula", "caratula_color")


def unir_capitulos(secciones: list[dict], palabras: dict[int, int]) -> list[dict]:
    def pura(s):
        return s["motivo"] == "caratula" or palabras.get(s["desde"], 0) <= MAX_PALABRAS_CARATULA

    unidas = [dict(s) for s in secciones]
    for i in range(len(unidas) - 2, -1, -1):
        s, sig = unidas[i], unidas[i + 1]
        if s["hasta"] != s["desde"] or s["motivo"] not in CARATULAS or sig["motivo"] not in CARATULAS:
            continue
        if pura(s):
            sig["capitulo"] = " / ".join(t for t in (s["titulo"], sig.get("capitulo")) if t)
            sig["desde"] = s["desde"]
            del unidas[i]
        elif s["motivo"] == sig["motivo"] == "caratula_color" and not pura(sig):
            s["hasta"] = sig["hasta"]
            del unidas[i + 1]
    return unidas


def titulo_archivo(titulo: str, largo: int = 70) -> str:
    t = "".join(c for c in unicodedata.normalize("NFKD", titulo) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s.-]", "", t)).strip()[:largo].strip() or "Sin titulo"


def nombre_archivo(i: int, s: dict, largo: int = 70) -> str:
    return f"{i:02d}_p{s['desde']:04d}-{s['hasta']:04d}_{titulo_archivo(s['titulo'], largo)}.pdf"


def nombres_con_postor(nombre: str, secciones: list[dict], largo_titulo: int = 70) -> list[str]:
    cifras = cifras_orden(len(secciones))
    return [f"{nombre} - {i:0{cifras}d} - {titulo_archivo(s['titulo'], largo_titulo)}.pdf"
            for i, s in enumerate(secciones, 1)]


def cifras_orden(n_secciones: int) -> int:
    return max(2, len(str(n_secciones)))
