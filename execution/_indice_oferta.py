import re

from _secciones import clave, num_anexo, parecido

INICIO_ENTRADA = re.compile(
    r"^(ANEXO\s*N?\s*[\dOS]|DECLARACI|DOCUMENTO|CAPACIDAD|REQUISITOS|ESPECIFICACI|CATALOGO|PACTO|"
    r"PROMESA|CONSTANCIA|CERTIFICA|CARTA|COPIA|VIGENCIA|FICHA|CURRICULUM|EXPERIENCIA|CONTRATO|OFERTA)")
GENERICAS = {"DECLARACION", "JURADA", "POSTOR", "ANEXO", "ANEXOS", "DEL", "LAS", "LOS", "PARA"}


def es_indice(texto: str) -> bool:
    return any(clave(l) in ("INDICE", "INDICE GENERAL") for l in texto.split("\n"))


def entradas(texto: str) -> list[str]:
    lineas = texto.split("\n")
    desde = next((i for i, l in enumerate(lineas) if clave(l).startswith("INDICE")), 0)
    return [l.strip() for l in lineas[desde + 1:] if INICIO_ENTRADA.match(clave(l)) and clave(l) != "ANEXOS"]


def _palabras(t: str) -> set[str]:
    return {w for w in clave(t).split() if len(w) >= 4 and w not in GENERICAS}


def cobertura(entrada: str, titulo: str) -> float:
    pe, pt = _palabras(entrada), _palabras(titulo)
    if not pe or not pt:
        return 0.0
    return sum(any(parecido(w, x) >= 0.8 for x in pt) for w in pe) / len(pe)


def cruzar(lista: list[str], secciones: list[dict]) -> list[dict]:
    resultado = []
    for e in lista:
        n = num_anexo(e)
        if n is not None:
            hit = next((s for s in secciones if num_anexo(s["titulo"]) == n), None)
            como = "número de anexo"
        else:
            hit = max(secciones, key=lambda s: cobertura(e, s["titulo"]), default=None)
            como = "palabras"
            if hit is not None and cobertura(e, hit["titulo"]) < 0.6:
                hit = None
        resultado.append({"entrada": e, "pagina": hit["desde"] if hit else None,
                          "como": como if hit else "no localizado"})
    return resultado
