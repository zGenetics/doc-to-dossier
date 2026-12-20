import math

from _anexo1 import ruc_ok
from _promesa import mismo_proceso


def texto(valor):
    return " ".join(str(valor or "").split())


def construir(anexo, promesa=None):
    if not isinstance(anexo, dict) or anexo.get("ok") is not True:
        raise ValueError("Se necesita un Anexo 1 leído correctamente.")
    entradas = anexo.get("empresas")
    if not isinstance(entradas, list) or not entradas:
        raise ValueError("El Anexo 1 no tiene empresas para el filtro.")
    consorcio = texto(anexo.get("tipo")).upper() == "CONSORCIO"
    proceso = texto(anexo.get("proceso"))
    avisos = [texto(av) for av in anexo.get("avisos", []) if isinstance(av, str)]
    extra_integrantes = False
    empresas, vistos = [], {}
    for entrada in entradas:
        if not isinstance(entrada, dict):
            raise ValueError("Empresa del Anexo 1 con estructura inválida.")
        nombre, ruc = texto(entrada.get("razon_social")), texto(entrada.get("ruc"))
        avisos.extend(f"{nombre or 'Empresa'}: {texto(av)}" for av in entrada.get("avisos", []) if isinstance(av, str))
        if ruc and ruc in vistos:
            anterior = vistos[ruc]
            if anterior["razon_social"].casefold() != nombre.casefold():
                anterior["razon_social"] = " / ".join(filter(None, [anterior["razon_social"], nombre]))
                avisos.append(f"Nombres distintos para el RUC {ruc}: confirmar la razón social.")
            else:
                avisos.append(f"RUC {ruc} repetido en el Anexo 1: se muestra una vez.")
            continue
        empresa = {"razon_social": nombre, "ruc": ruc, "ruc_valido": ruc_ok(ruc),
                   "pct": None, "ejecuta": None, "roles": []}
        empresas.append(empresa)
        if ruc:
            vistos[ruc] = empresa
        if not nombre:
            avisos.append("Una empresa no tiene razón social legible.")
        if not empresa["ruc_valido"]:
            avisos.append(f"RUC de {nombre or 'empresa sin nombre'} por confirmar.")
    postor = texto(anexo.get("consorcio")) if consorcio else empresas[0]["razon_social"]
    if not postor:
        avisos.append("Nombre del postor por confirmar.")
    if not consorcio and len(empresas) > 1:
        avisos.append("El Anexo 1 trae varias empresas sin declararse consorcio: confirmar el postor.")
        postor = ""

    if consorcio:
        utilizable = (isinstance(promesa, dict) and promesa.get("ok") is True
                      and promesa.get("encontrada") is True)
        if utilizable:
            coincidencia = mismo_proceso(texto(promesa.get("proceso")), proceso)

            if coincidencia is not True:
                utilizable = False
                avisos.append("No se pudo confirmar que la promesa corresponda a esta oferta.")
        if not utilizable:
            avisos.append("Falta una promesa comprobada de este proceso: participación y ejecutora por confirmar.")
        else:
            integrantes = promesa.get("integrantes")
            if not isinstance(integrantes, list) or any(not isinstance(it, dict) for it in integrantes):
                raise ValueError("Integrantes de la promesa con estructura inválida.")
            for empresa in empresas:
                matches = [it for it in integrantes if empresa["ruc_valido"]
                           and texto(it.get("ruc")) == empresa["ruc"]]
                if len(matches) != 1:
                    avisos.append(f"{empresa['razon_social']}: no hay una coincidencia única por RUC en la promesa.")
                    continue
                it = matches[0]
                pct = it.get("pct")
                if (isinstance(pct, (int, float)) and not isinstance(pct, bool)
                        and math.isfinite(pct) and 0 <= pct <= 100):
                    empresa["pct"] = pct
                else:
                    avisos.append(f"{empresa['razon_social']}: participación por confirmar.")
                empresa["ejecuta"] = it.get("ejecuta") if type(it.get("ejecuta")) is bool else None
                empresa["roles"] = [texto(r) for r in it.get("roles", []) if isinstance(r, str)]
            extra_integrantes = any(texto(it.get("ruc")) not in vistos for it in integrantes)
            if extra_integrantes:
                avisos.append("Hay integrantes en la promesa sin correspondencia en el Anexo 1.")
            if promesa.get("legalizada") is not True:
                avisos.append("Legalización notarial de la promesa por confirmar.")
            avisos.extend(texto(av) for av in promesa.get("avisos", []) if isinstance(av, str))
        pcts = [e["pct"] for e in empresas]
        if all(p is not None for p in pcts) and not math.isclose(sum(pcts), 100, abs_tol=0.001):
            avisos.append("La participación no suma 100 %: confirmar los porcentajes.")
        ejecutoras = [e for e in empresas if e["ejecuta"] is True]

        if len(ejecutoras) != 1 or extra_integrantes or any(e["ejecuta"] is None for e in empresas):
            for e in empresas:
                e["ejecuta"] = None
            avisos.append("Ejecutora por confirmar: los documentos no identifican una única empresa.")
    ejecutora = next((e["razon_social"] for e in empresas if e["ejecuta"] is True), None)
    avisos = list(dict.fromkeys(filter(None, avisos)))
    lineas = ["Solicitud: Captación inicial",
              f"Postor: {postor or '[POR CONFIRMAR]'}", f"Tipo: {texto(anexo.get('tipo')) or '[POR CONFIRMAR]'}", "", "Empresas:"]
    for e in empresas:
        ruc = e["ruc"] if e["ruc_valido"] else "[RUC POR CONFIRMAR]"
        linea = f"- {e['razon_social'] or '[RAZÓN SOCIAL POR CONFIRMAR]'} | RUC: {ruc}"
        if consorcio:
            pct = f"{e['pct']:g} %" if e["pct"] is not None else "por confirmar"
            ejec = "sí" if e["ejecuta"] is True else "no" if e["ejecuta"] is False else "por confirmar"
            linea += f" | Participación: {pct} | Ejecuta la obra: {ejec}"
            if e["roles"]:
                linea += " | Roles: " + "; ".join(e["roles"])
        lineas.append(linea)
    if consorcio:
        lineas += ["", f"Ejecutora: {ejecutora or 'por confirmar'}"]
    if avisos:
        lineas += ["", "Pendientes de confirmación:"] + [f"- {av}" for av in avisos]
    return {"ok": True, "version": 1, "solicitud": "Captación inicial", "postor": postor,
            "tipo": texto(anexo.get("tipo")), "empresas": empresas, "ejecutora": ejecutora,
            "avisos": avisos, "texto": "\n".join(lineas) + "\n"}
