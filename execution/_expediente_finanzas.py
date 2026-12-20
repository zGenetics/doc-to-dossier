import hashlib
import io
import re
from pathlib import Path, PurePosixPath

from pypdf import PdfReader, PdfWriter

import _expediente_zip as ez
from _expediente_experiencias import verificar_paginas

DJ, CONSTANCIA = "renta_anual", "constancia_sunat"


def declarante(e: dict) -> str | None:
    rucs = (e.get("tramo") or {}).get("rucs") or []
    return rucs[0] if rucs else None


def _ejercicio(e: dict) -> str | None:
    fecha = (e.get("tramo") or {}).get("fecha") or {}
    return str(fecha["valor"]) if fecha.get("tipo") == "ejercicio" and fecha.get("valor") else None


def _paginas(e: dict) -> tuple[PdfReader, Path, int]:
    if e.get("fuente"):
        return PdfReader(io.BytesIO(e["datos"])), Path(e["fuente"]), e["desde"]
    return PdfReader(str(e["origen"])), Path(e["origen"]), 1


def unir(entradas: list[dict], huella) -> tuple[list[dict], set[str], list[str]]:
    grupos: dict[tuple, dict[str, list[dict]]] = {}
    sin_ejercicio: list[dict] = []
    for e in entradas:
        tipo = (e.get("tramo") or {}).get("tipo")
        if e.get("carpeta") != ez.FINANZAS or tipo not in (DJ, CONSTANCIA):
            continue
        anio = _ejercicio(e)
        if PurePosixPath(e["destino"]).suffix.lower() != ".pdf":
            continue
        if not anio:
            sin_ejercicio.append(e)
            continue
        grupo = grupos.setdefault((e.get("actor"), anio), {DJ: [], CONSTANCIA: [], "juntas": []})
        grupo["juntas" if (e.get("tramo") or {}).get("con_constancia") else tipo].append(e)

    eliminadas, agregadas, fuera, avisos = set(), [], set(), []
    sin_anio = {(e.get("actor"), (e.get("tramo") or {}).get("tipo")) for e in sin_ejercicio}
    for e in sin_ejercicio:

        avisos.append(f"{e.get('actor') + ': ' if e.get('actor') else ''}no se reconoció el ejercicio de"
                      f" «{e.get('archivo') or PurePosixPath(e['destino']).name}»: no se unió con su pareja")
    usados = {e["destino"].casefold() for e in entradas}
    cambios: dict[str, str] = {}
    for (actor, anio), piezas in sorted(grupos.items(), key=lambda x: (str(x[0][0]), x[0][1])):
        djs, constancias = piezas[DJ], piezas[CONSTANCIA]
        quien = f"{actor}: " if actor else ""
        if piezas["juntas"]:

            if djs or constancias:
                avisos.append(f"{quien}la renta {anio} ya trae su constancia; hay además otra pieza"
                              " suelta del mismo ejercicio: revisar si sobra")
            continue
        if len(djs) != 1 or len(constancias) != 1:
            if not djs and (actor, DJ) in sin_anio:
                avisos.append(f"{quien}la constancia de la renta {anio} no se unió: hay una declaración"
                              " sin ejercicio reconocido (ver aviso anterior)")
            elif not djs:
                avisos.append(f"{quien}falta la declaración jurada de renta {anio} (solo está la constancia)")
            elif not constancias and (actor, CONSTANCIA) in sin_anio:
                avisos.append(f"{quien}la renta {anio} no se unió: hay una constancia sin ejercicio"
                              " reconocido (ver aviso anterior)")
            elif not constancias:
                avisos.append(f"{quien}falta la constancia de presentación de la renta {anio}")
            else:
                avisos.append(f"{quien}hay {len(djs)} declaraciones y {len(constancias)} constancias de la"
                              f" renta {anio}: no se unieron, revisar cuál corresponde")
            continue
        dj, constancia = djs[0], constancias[0]
        ruc_dj, ruc_c = declarante(dj), declarante(constancia)
        if ruc_dj and ruc_c and ruc_dj != ruc_c:
            avisos.append(f"{quien}la declaración y la constancia de la renta {anio} son de RUC distintos:"
                          " no se unieron")
            continue
        writer, paginas_fuente, vistas = PdfWriter(), [], set()
        try:
            for e in (dj, constancia):
                lector, original, inicio = _paginas(e)
                if lector.is_encrypted:
                    raise ValueError("PDF cifrado")
                for offset, pagina in enumerate(lector.pages):
                    identidad = (str(original.resolve()), inicio + offset)
                    if identidad not in vistas:
                        writer.add_page(pagina)
                        paginas_fuente.append((original, inicio + offset))
                        vistas.add(identidad)
            out = io.BytesIO()
            writer.write(out)
            datos = out.getvalue()
            verificar_paginas(datos, paginas_fuente, huella)
        except Exception as exc:
            avisos.append(f"{quien}no se pudo unir la renta {anio} con su constancia ({exc}): van por separado")
            continue
        carpeta = PurePosixPath(dj["destino"]).parent
        for e in (dj, constancia):
            usados.discard(e["destino"].casefold())
        destino = ez._unico(str(carpeta / f"Renta {anio}.pdf"), usados)
        for e in (dj, constancia):
            eliminadas.add(id(e))
            cambios[e["destino"]] = destino
            if e.get("origen") and not e.get("fuente"):
                fuera.add(str(e["origen"]))
        agregadas.append({
            "destino": destino, "carpeta": ez.FINANZAS, "actor": actor, "obra": None,
            "datos": datos, "fuente": paginas_fuente[0][0], "desde": 1, "hasta": len(paginas_fuente),
            "paginas_fuente": paginas_fuente, "sha256": hashlib.sha256(datos).hexdigest(), "motivo": "",
            "tramo": dj.get("tramo"),
            "contiene": (f"Declaración jurada de renta {anio} y su constancia de presentación"
                         f" ({len(paginas_fuente)} páginas; de «{dj.get('archivo')}» y «{constancia.get('archivo')}»)")})
    salida = [e for e in entradas if id(e) not in eliminadas] + agregadas
    if cambios:

        patron = re.compile("|".join(re.escape(n) for n in sorted(cambios, key=len, reverse=True)))
        for e in salida:
            e["motivo"] = patron.sub(lambda m: cambios[m.group()], e.get("motivo") or "")
    return salida, fuera, avisos
