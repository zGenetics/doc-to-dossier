import hashlib
import json
import tempfile
from pathlib import Path

import _expediente_zip as ez


def leer(path, originales):
    if not path:
        return None
    seleccion = json.loads(Path(path).read_text(encoding="utf-8"))
    if seleccion.get("formato") != "dossier-proyecto-1" or not isinstance(seleccion.get("oferta_completa"), bool):
        raise ValueError("La selección de Proyecto debe indicar su formato y si la oferta está completa")
    por_archivo = {o["archivo"]: o for o in originales}
    grupos = {k: [] for k in ("buena_pro", "bases", "oferta")}
    vistos, ordenes = set(), set()
    for d in seleccion.get("documentos") or []:
        archivo, rol, orden = d.get("archivo"), d.get("tipo"), d.get("orden")
        if archivo not in por_archivo or rol not in grupos:
            raise ValueError("Proyecto contiene un documento ausente o un tipo desconocido")
        if archivo in vistos or type(orden) is not int or orden < 1 or (rol, orden) in ordenes:
            raise ValueError("Proyecto contiene archivos repetidos u órdenes inválidos/repetidos en un grupo")
        origen = por_archivo[archivo]["origen"]
        if origen.suffix.lower() != ".pdf" or not d.get("sha256") or hashlib.sha256(origen.read_bytes()).hexdigest() != d["sha256"]:
            raise ValueError(f"El PDF {archivo} cambió desde la selección: vuelve a revisarlo")
        grupos[rol].append((orden, origen))
        vistos.add(archivo); ordenes.add((rol, orden))
    if any(not v for v in grupos.values()):
        raise ValueError("Selecciona documentos para Buena pro, Bases y Oferta antes de preparar Proyecto")
    return seleccion, {k: [p for _, p in sorted(v)] for k, v in grupos.items()}


def aplicar(entradas, originales, configuracion, scratch, lista_obras=None):
    from preparar_proyecto import preparar
    seleccion, grupos = configuracion
    fuentes = {str(p) for partes in grupos.values() for p in partes}
    fuentes_proyecto = fuentes | {str(e.get("origen") or e.get("fuente")) for e in entradas
                                  if e["destino"].startswith("Proyecto/")}
    elegidas = {o.get("clave") for o in (lista_obras or []) if o.get("seleccionada")}
    salida = []
    for e in entradas:
        if e.get("destino", "").startswith("Proyecto/"):
            continue
        origen = str(e.get("origen") or e.get("fuente"))
        if origen not in fuentes:
            salida.append(e)
            continue
        revisada = e.get("motivo") == "Separación revisada contra el original"
        if revisada and e.get("carpeta") == ez.LEGAL:
            salida.append(e)
        elif revisada and e.get("carpeta") == ez.EXPERIENCIA_DIR and e.get("obra") in elegidas:
            salida.append(e)
    scratch = Path(scratch).resolve(); scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch, prefix="proyecto-") as temp:
        result = preparar(grupos, Path(temp) / "Proyecto", not seleccion["oferta_completa"])
        for archivo in result["archivos"]:
            datos = Path(archivo["archivo"]).read_bytes()
            paginas = [(Path(f["archivo"]), n) for f in archivo["fuentes"] for n in range(1, f["paginas"] + 1)]
            salida.append({"destino": "Proyecto/" + Path(archivo["archivo"]).name,
                "actor": "Proyecto", "carpeta": ez.PROYECTO, "obra": None,
                "contiene": archivo["tipo"], "datos": datos, "fuente": paginas[0][0],
                "desde": 1, "hasta": len(paginas), "paginas_fuente": paginas,
                "sha256": archivo["sha256"], "motivo": "Selección revisada del especialista"})
    enteros = {str(e.get("origen")) for e in salida}
    retirados = [o["archivo"] for o in originales if str(o["origen"]) in fuentes_proyecto
                 and str(o["origen"]) not in enteros]
    registro = {"oferta_completa": seleccion["oferta_completa"], "documentos": [],
                "originales_fuera_del_zip": retirados, "avisos": result["avisos"]}
    for archivo in result["archivos"]:
        registro["documentos"].append({**archivo, "archivo": "Proyecto/" + Path(archivo["archivo"]).name})
    return salida, registro
