import re
from pathlib import PurePosixPath

import _expediente_zip as ez
from _nombres_cortos import titulo_visible
from _entregables import carpeta
from _sustento import valor

PROYECTO = "Proyecto"
EXPERIENCIA = "EXPERIENCIA"
CORREDOR = "CORREDOR"
CATEGORIAS = (ez.FINANZAS, ez.FORMATOS, ez.LEGAL, ez.EXPERIENCIA_DIR)


def estructura(cliente: str, approved: dict | None, empresas: dict | None,
               originales: list[dict]) -> dict:

    approved = approved or {}
    tomador = valor(approved.get("tomador") or {}, "razon_social") or cliente
    consorcio = approved.get("consorcio") or {}
    nombre_consorcio = (valor(consorcio.get("tomador") or {}, "razon_social")
                       or valor(consorcio, "nombre") or cliente)
    comunes = {carpeta(str(n)).casefold() for n in
               (tomador, cliente, nombre_consorcio, "tomador", "consorcio", "comun")}
    miembros = dict(empresas or {})
    for pid, grupo in (approved.get("participants") or {}).items():
        miembros.setdefault(pid, valor(grupo.get("tomador") or {}, "razon_social") or pid)

    nombres = {carpeta(str(n)).casefold() for n in miembros.values()}
    for original in originales:
        de = original.get("de")
        if (de and carpeta(str(de)).casefold() not in comunes
                and carpeta(str(de)).casefold() not in nombres and de not in miembros):
            miembros[str(de)] = str(de)
            nombres.add(carpeta(str(de)).casefold())
    es_consorcio = bool(miembros or consorcio)
    nombre = nombre_consorcio if es_consorcio else tomador
    principal = carpeta(str(nombre))
    if principal.casefold() in (PROYECTO.casefold(), EXPERIENCIA.casefold()):
        principal += " (consorcio)" if es_consorcio else " (empresa)"
    actores = [{"id": "consorcio" if es_consorcio else "tomador",
                "carpeta": principal, "tipo": "consorcio" if es_consorcio else "empresa"}]
    alias = {str(nombre).casefold(): principal, principal.casefold(): principal,
             str(cliente).casefold(): principal, carpeta(str(cliente)).casefold(): principal,
             "consorcio" if es_consorcio else "tomador": principal, "comun": principal}
    usados = {PROYECTO.casefold(), EXPERIENCIA.casefold(), principal.casefold()}
    for pid, nombre in miembros.items():
        directorio = carpeta(str(nombre))
        if directorio.casefold() in usados:
            raise ValueError(f"Dos actores tendrían la misma carpeta: {directorio}")
        usados.add(directorio.casefold())
        actores.append({"id": str(pid), "carpeta": directorio, "tipo": "empresa"})
        for clave in (str(pid), str(nombre), directorio, carpeta(str(pid))):
            previa = alias.setdefault(clave.casefold(), directorio)
            if previa != directorio:
                raise ValueError(f"Identificador de participante ambiguo: {clave}")
    directorios = []
    for actor in actores:
        directorios.append(actor["carpeta"])
        if actor["tipo"] == "empresa":
            directorios.extend(ez.ruta_segura(actor["carpeta"], c) for c in CATEGORIAS)
        else:
            directorios.append(ez.ruta_segura(actor["carpeta"], ez.FORMATOS))
    directorios.append(PROYECTO)
    return {"actores": actores, "principal": principal, "alias": alias,
            "consorcio": es_consorcio, "directorios": directorios,
            "personas": personas_por_dni(approved)}


def personas_por_dni(approved: dict | None) -> dict[str, str]:
    encontrados: dict[str, set[str]] = {}

    def visitar(nodo):
        if isinstance(nodo, list):
            for x in nodo:
                visitar(x)
            return
        if not isinstance(nodo, dict):
            return
        if set(nodo) <= {"value", "source", "page", "confidence", "literal", "id"} and "value" in nodo:
            visitar(nodo["value"])
            return
        numero = re.sub(r"\D", "", str(valor(nodo, "dni") or valor(nodo, "documento") or ""))
        nombre = valor(nodo, "nombre") or valor(nodo, "nombre_natural")
        if len(numero) == 8 and isinstance(nombre, str) and nombre.strip():
            encontrados.setdefault(numero, set()).add(re.sub(r"\s+", " ", nombre).strip())
        for v in nodo.values():
            if isinstance(v, (dict, list)):
                visitar(v)

    visitar(approved or {})
    return {n: next(iter(v)) for n, v in encontrados.items() if len(v) == 1}


def _fecha_nombre(iso: str) -> str:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(iso or ""))
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else ""


def nombre_documento(tramo: dict | None, personas: dict[str, str] | None = None) -> str | None:
    if not tramo:
        return None
    tipo, etiqueta = tramo.get("tipo"), tramo.get("etiqueta") or ""
    fecha = tramo.get("fecha") or {}
    clase, dato = fecha.get("tipo"), str(fecha.get("valor") or "")
    if tipo == "dni":
        nombres = {(personas or {}).get(n) for n in tramo.get("dnis") or []} - {None}
        return f"DNI - {next(iter(nombres))}" if len(nombres) == 1 else None
    if clase == "ejercicio" and re.fullmatch(r"\d{4}", dato):
        base = {"renta_anual": "Renta", "constancia_sunat": "Constancia renta"}.get(tipo, etiqueta)
        return f"{base} {dato}"
    if clase == "corte" and _fecha_nombre(dato):
        base = "Balance" if tipo == "eeff" else etiqueta
        return f"{base} al {_fecha_nombre(dato)}"
    if clase == "emision" and _fecha_nombre(dato):
        return f"{etiqueta} - {_fecha_nombre(dato)}"
    return None


def organizar(entradas: list[dict], obras: list[dict], layout: dict, nombres_cortos: bool = True) -> list[dict]:
    alias, principal = layout["alias"], layout["principal"]
    usados, cambios = set(), {}

    aseguradoras = {e["aseguradora"].casefold() for e in entradas
                    if e.get("aseguradora") and e["aseguradora"].casefold() != CORREDOR.casefold()}
    por_aseguradora = len(aseguradoras) > 1

    def participante(pid):
        actor = alias.get(str(pid).casefold()) or alias.get(carpeta(str(pid)).casefold())
        if not actor:
            raise ValueError(f"No se puede atribuir el documento al participante: {pid}")
        return actor

    def propietario(e):
        if e.get("obra"):
            pid = e["obra"].split("/", 1)[0]
            if pid:
                return participante(pid)
        scope = e.get("scope")
        if scope:
            if scope.startswith("participant:"):
                return participante(scope.split(":", 1)[1])
            if scope.startswith("persona:"):
                pid = scope.split(":", 1)[1].split("/", 1)[0]
                return principal if pid == "tomador" and not layout["consorcio"] else participante(pid)
            if scope not in ("tomador", "consorcio"):
                raise ValueError(f"Ámbito de formato desconocido: {scope}")
            return principal
        if e.get("de"):
            return participante(e["de"])
        partes = PurePosixPath(e["destino"]).parts
        inicio = 2 if e.get("aseguradora") else 1
        if len(partes) > inicio + 1 and partes[inicio].casefold() in alias:
            return alias[partes[inicio].casefold()]
        if e.get("aseguradora") and layout["consorcio"] and len(partes) > inicio + 1:
            raise ValueError(f"El formato tiene una subcarpeta sin participante conocido: {e['destino']}")
        return principal

    for obra in obras:
        pid = obra["clave"].split("/", 1)[0]
        actor = participante(pid) if pid else principal
        obra["actor"] = actor
        obra["carpeta"] = ez.ruta_segura(actor, ez.EXPERIENCIA_DIR, PurePosixPath(obra["carpeta"]).name)
    carpeta_obra = {o["clave"]: o["carpeta"] for o in obras}

    salida = []
    for entrada in entradas:
        e = dict(entrada)
        anterior = ez.ruta_segura(e["destino"])
        categoria = e["carpeta"]
        actor = PROYECTO if categoria == ez.PROYECTO else propietario(e)
        partes = list(PurePosixPath(anterior).parts)
        if categoria:
            if partes[0] != categoria:
                raise ValueError(f"El destino no corresponde a su categoría: {anterior}")
            partes.pop(0)
        aseguradora = e.get("aseguradora")
        if aseguradora:
            partes.pop(0)
        if len(partes) > 1 and partes[0].casefold() in alias:
            dueno_ruta = alias[partes.pop(0).casefold()]
            if dueno_ruta != actor and actor != PROYECTO:
                raise ValueError(f"La carpeta y el ámbito discrepan sobre el dueño: {anterior}")
        plano = actor == PROYECTO or (layout["consorcio"] and actor == principal)
        if categoria == ez.EXPERIENCIA_DIR:

            base = carpeta_obra.get(e.get("obra")) or ez.ruta_segura(actor, ez.EXPERIENCIA_DIR)
            destino = ez.ruta_segura(base, PurePosixPath(anterior).name)
        elif (plano and categoria != ez.FORMATOS) or categoria is None:
            destino = ez.ruta_segura(actor, PurePosixPath(anterior).name)
        elif categoria == ez.FORMATOS:

            destino = ez.ruta_segura(actor, categoria,
                                     *([carpeta(aseguradora)] if aseguradora and por_aseguradora else []),
                                     PurePosixPath(anterior).name)
        else:
            destino = ez.ruta_segura(actor, categoria, *partes)
        e["destino"] = ez._unico(destino, usados)
        if nombres_cortos:
            path = PurePosixPath(destino)
            corto = (nombre_documento(e.get("tramo"), layout.get("personas"))
                     or e.get("titulo_documento") or path.stem)
            if aseguradora:
                campos = path.stem.split("__")
                if len(campos) >= 3:
                    tipo, _, persona = campos[2].partition("-")
                    corto = titulo_visible(tipo)
                    if str(e.get("scope") or "").startswith("persona:") and persona:
                        corto += f" - {persona}"
                corto = re.sub(r"\s*-\s*BORRADOR$", "", corto, flags=re.IGNORECASE)
            nombre_corto = ez._nombre_seguro(corto, 65) + path.suffix
            usados.discard(e["destino"].casefold())
            e["destino"] = ez._unico(str(path.with_name(nombre_corto)), usados)
            if e.get("archivo"):
                original = PurePosixPath(e["archivo"])
                e["nombre_corto_original"] = (nombre_corto if e.get("origen") else
                    ez._nombre_seguro(original.stem, 65) + original.suffix)
        e["actor"] = actor
        cambios[anterior] = e["destino"]
        salida.append(e)

    patron = (re.compile("|".join(re.escape(n) for n in sorted(cambios, key=len, reverse=True)))
              if cambios else None)

    def actualizar(texto):
        return patron.sub(lambda m: cambios[m.group()], texto) if patron else texto

    for e in salida:
        e["motivo"] = actualizar(e.get("motivo") or "")
    for obra in obras:
        obra["notas"] = [actualizar(n) for n in obra["notas"]]
    return salida
