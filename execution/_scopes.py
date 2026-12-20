import re


NS_PERSONA = ("representante", "conyuge")


NS_COMPARTIDO = ("obra", "beneficiario", "cobertura")


TOMADOR_VISIBLE_PARA_PERSONA = (
    "tomador.ruc",
    "tomador.razon_social",
    "tomador.nombre_comercial",
    "tomador.tipo_contribuyente",
    "tomador.actividad_economica",
    "tomador.fecha_constitucion",
)

HERENCIA_CONSORCIO = (
    "tomador.ruc",
    "tomador.domicilio_legal",
    "tomador.telefono",
    "tomador.correo",
)

PREFIJO_PARTICIPANTE = "participants"
PREFIJO_PERSONA = "personas"
NS_CONSORCIO = "consorcio"


TOMADOR = "tomador"

RE_ID = r"[\w .-]+"
RE_SCOPE = re.compile(
    rf"^(tomador|{NS_CONSORCIO}|participant:{RE_ID}|persona:{RE_ID}/{RE_ID})$")

AMBITOS_DOC = "tomador, consorcio, participant:<id> o persona:<participante>/<persona>"


def valido(scope: str) -> bool:
    return bool(RE_SCOPE.match(scope or ""))


def partes(scope: str) -> dict:
    if not valido(scope):
        raise ValueError(f"Ambito invalido: {scope!r}. Usa {AMBITOS_DOC}")
    if scope in ("tomador", NS_CONSORCIO):
        return {"tipo": scope, "participante": None, "persona": None}
    tipo, resto = scope.split(":", 1)
    if tipo == "participant":
        return {"tipo": tipo, "participante": resto, "persona": None}
    participante, persona = resto.split("/", 1)
    return {"tipo": "persona", "participante": participante, "persona": persona}


def ident(scope: str, insurer: str, template: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_",
                  f"{scope}_{insurer}_{template}".lower()).strip("_")


def raiz_de(ruta: str) -> str:
    return ruta.split(".")[0]


def _sin_prefijos(ruta: str) -> list[str]:
    trozos = ruta.split(".")
    if len(trozos) > 2 and trozos[0] == PREFIJO_PARTICIPANTE:
        trozos = trozos[2:]
    if len(trozos) > 2 and trozos[0] == PREFIJO_PERSONA:
        trozos = trozos[2:]

    if len(trozos) > 2 and trozos[0] == NS_CONSORCIO:
        trozos = trozos[1:]
    return trozos


def ruta_canonica(ruta: str) -> str:
    return ".".join(_sin_prefijos(ruta))


def participante_de(ruta: str) -> str | None:
    trozos = ruta.split(".")
    if len(trozos) > 2 and trozos[0] == PREFIJO_PARTICIPANTE:
        return trozos[1]
    return None


def raiz_canonica(ruta: str) -> str:
    return _sin_prefijos(ruta)[0]


def _prefijo_participante(pid: str) -> str:
    return f"{PREFIJO_PARTICIPANTE}.{pid}."


def _prefijo_persona(pid: str, per: str) -> str:
    if pid == TOMADOR:
        return f"{PREFIJO_PERSONA}.{per}."
    return f"{PREFIJO_PARTICIPANTE}.{pid}.{PREFIJO_PERSONA}.{per}."


def visible(ruta: str, scope: str) -> str | None:
    p = partes(scope)
    raiz = raiz_de(ruta)

    if p["tipo"] == "tomador":

        return None if raiz in (PREFIJO_PARTICIPANTE, PREFIJO_PERSONA) else ruta

    if raiz in NS_COMPARTIDO:
        return ruta

    if p["tipo"] == NS_CONSORCIO:

        return ruta[len(NS_CONSORCIO) + 1:] if raiz == NS_CONSORCIO else None

    if p["tipo"] == "persona" and p["participante"] == TOMADOR:

        if raiz == PREFIJO_PARTICIPANTE:
            return None
        propio = ""
    else:
        propio = _prefijo_participante(p["participante"])
    if not ruta.startswith(propio):
        return None
    resto = ruta[len(propio):]

    if p["tipo"] == "participant":

        return None if raiz_de(resto) == PREFIJO_PERSONA else resto

    persona = _prefijo_persona(p["participante"], p["persona"])
    if ruta.startswith(persona):

        cola = ruta[len(persona):]
        return cola if raiz_de(cola) in NS_PERSONA else None
    if raiz_de(resto) == PREFIJO_PERSONA:
        return None

    if raiz_de(resto) in NS_PERSONA:
        return None
    if raiz_de(resto) == "tomador" and resto not in TOMADOR_VISIBLE_PARA_PERSONA:
        return None
    return resto


def heredable(ruta: str, representante_comun: str) -> str | None:
    prefijo = _prefijo_participante(representante_comun)
    if not ruta.startswith(prefijo):
        return None
    resto = ruta[len(prefijo):]
    return resto if resto in HERENCIA_CONSORCIO else None


def proyectar(rutas, scope: str, representante_comun: str | None = None) -> dict[str, str]:
    salida: dict[str, str] = {}
    for ruta in rutas:
        canonica = visible(ruta, scope)
        if canonica is None:
            continue
        if canonica in salida:
            raise ValueError(
                f"El ambito {scope!r} proyecta dos rutas distintas sobre {canonica!r}:"
                f" {salida[canonica]!r} y {ruta!r}")
        salida[canonica] = ruta

    if representante_comun and partes(scope)["tipo"] == NS_CONSORCIO:
        for ruta in rutas:
            canonica = heredable(ruta, representante_comun)
            if canonica and canonica not in salida:
                salida[canonica] = ruta
    return salida


def participantes_de(rutas) -> list[str]:
    encontrados = set()
    for ruta in rutas:
        trozos = ruta.split(".")
        if len(trozos) > 2 and trozos[0] == PREFIJO_PARTICIPANTE:
            encontrados.add(trozos[1])
    return sorted(encontrados)


def personas_de(rutas, pid: str) -> list[str]:
    encontrados = set()
    prefijo = ("" if pid == TOMADOR else _prefijo_participante(pid)) + PREFIJO_PERSONA + "."
    for ruta in rutas:
        if ruta.startswith(prefijo):
            encontrados.add(ruta[len(prefijo):].split(".")[0])
    return sorted(encontrados)


def comprobar_existe(scope: str, rutas) -> None:
    p = partes(scope)
    if p["participante"] is None:
        return
    if p["participante"] == TOMADOR and p["persona"] is not None:
        personas = personas_de(rutas, TOMADOR)
        if p["persona"] not in personas:
            raise ValueError(
                f"El ambito {scope!r} nombra a la persona {p['persona']!r}, que no esta en el"
                f" expediente. Hay: {', '.join(personas) or 'ninguna'}")
        return
    disponibles = participantes_de(rutas)
    if p["participante"] not in disponibles:
        raise ValueError(
            f"El ambito {scope!r} nombra al participante {p['participante']!r}, que no"
            f" esta en el expediente. Hay: {', '.join(disponibles) or 'ninguno'}")
    if p["persona"] is None:
        return
    personas = personas_de(rutas, p["participante"])
    if p["persona"] not in personas:
        raise ValueError(
            f"El ambito {scope!r} nombra a la persona {p['persona']!r}, que no esta bajo"
            f" {p['participante']!r}. Hay: {', '.join(personas) or 'ninguna'}")
