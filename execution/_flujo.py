"""Procesamiento de un expediente con un perfil de extracción local."""
import hashlib
import json
import re
import shutil
from argparse import Namespace
from zipfile import ZIP_DEFLATED, ZipFile

from pypdf import PdfReader

import _case
import _document_text
from _expediente_zip import ruta_segura
from _pdf_text import find_tool, ocr_page, pdftotext_pages, resolve_tessdata


def guardar(ruta, datos):
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def leer_perfil(perfil):
    datos = json.loads(perfil.read_text(encoding="utf-8-sig"))
    if not isinstance(datos, dict) or not datos:
        raise ValueError("El perfil debe contener al menos un campo.")
    reglas = {}
    for campo, regla in datos.items():
        if not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", campo):
            raise ValueError(f"Se esperaba grupo.campo en {campo}")
        if not isinstance(regla, dict) or set(regla) - {"patron", "min_fuentes"}:
            raise ValueError(f"Opciones de perfil incorrectas para {campo}")
        minimo = regla.get("min_fuentes", 1)
        if type(minimo) is not int or minimo < 1:
            raise ValueError(f"{campo} requiere un mínimo entero positivo")
        patron = re.compile(regla["patron"], re.I | re.M)
        if patron.groups != 1:
            raise ValueError(f"{campo} necesita un solo grupo de captura")
        reglas[campo] = (patron, minimo)
    return reglas


def leer_unidades(ruta, idioma, trabajo):
    """Cada unidad es una página, un bloque de Office o una imagen."""
    ext = ruta.suffix.lower()
    if ext == ".txt":
        yield 1, ruta.read_text(encoding="utf-8-sig"), "texto"
        return
    if ext == ".pdf":
        poppler = shutil.which("pdftotext")
        if poppler:
            textos = pdftotext_pages(ruta, poppler)
        else:
            textos = [p.extract_text() or "" for p in PdfReader(ruta).pages]
        bloques = [(texto, not texto.strip()) for texto in textos]
    else:
        bloques = [(texto, imagen is not None)
                   for texto, imagen in _document_text.unidades(ruta)]
    for numero, (texto, requiere_ocr) in enumerate(bloques, 1):
        if requiere_ocr:
            motor = find_tool(None, "tesseract", [r"C:\Program Files\Tesseract-OCR\tesseract.exe"])
            if not motor or not idioma:
                raise ValueError(f"{ruta.name}, unidad {numero} requiere Tesseract y --ocr IDIOMA")
            if ext == ".pdf":
                texto = ocr_page(ruta, numero, motor, None, idioma, resolve_tessdata(None))
            else:
                texto = _document_text.ocr_unidad(
                    ruta, numero, motor, None, idioma, resolve_tessdata(None), {}, 0, trabajo)
        if not texto.strip():
            raise ValueError(f"Sin texto legible en {ruta.name}, unidad {numero}")
        yield numero, texto, "ocr" if requiere_ocr else "texto"


def examinar(entrada, reglas, idioma, trabajo):
    extensiones = _document_text.EXTENSIONES | {".txt"}
    for ruta in entrada.rglob("*"):
        if ruta.name.startswith((".", "~$")) and ruta.suffix.lower() in extensiones:
            raise ValueError("Retira los archivos ocultos o temporales de la entrada")
        if ruta.is_symlink() or not ruta.resolve().is_relative_to(entrada):
            raise ValueError("La entrada debe contener archivos locales sin enlaces")
    originales, duplicados = _document_text.documentos(entrada, extensiones)
    if not originales:
        raise ValueError("No hay documentos compatibles en la entrada")
    inventario, variantes = [], {}
    for archivo in originales:
        nombre = archivo.relative_to(entrada).as_posix()
        unidades = []
        for numero, texto, metodo in leer_unidades(archivo, idioma, trabajo):
            unidades.append({"numero": numero, "metodo": metodo})
            for campo, (patron, _) in reglas.items():
                for hallazgo in patron.finditer(texto):
                    valor = (hallazgo[1] or "").strip()
                    if valor:
                        variantes.setdefault(campo, []).append({
                            "value": valor, "method": metodo, "source": nombre,
                            "page": numero, "evidence": hallazgo[0].strip(),
                        })
        if not unidades:
            raise ValueError(f"Documento sin páginas en {nombre}")
        inventario.append({"archivo": nombre, "unidades": unidades})
    caso = _case.build([("perfil", {"_field_candidates": variantes})])
    return caso, originales, {
        "documentos": inventario,
        "duplicados": [{"archivo": str(copia.relative_to(entrada)),
                        "original": str(original.relative_to(entrada))}
                       for copia, original in duplicados],
    }


def revisar(caso, reglas, decisiones):
    campos = caso["fields"]
    seleccion, pendientes = {}, {}
    if not isinstance(decisiones, dict) or set(decisiones) - set(reglas):
        raise ValueError("Las decisiones deben corresponder a los campos del perfil")
    for campo, (_, minimo) in reglas.items():
        opciones = campos.get(campo, {}).get("candidates", [])
        if campo in decisiones:
            opciones = [c for c in opciones if c["id"] == decisiones[campo]]
            if not opciones:
                raise ValueError(f"Decisión inválida o desactualizada para {campo}")
        if not opciones:
            pendientes[campo] = "sin coincidencias"
        elif len(opciones) > 1:
            pendientes[campo] = "valores en conflicto"
        elif opciones[0].get("normalization_error"):
            pendientes[campo] = "formato inválido"
        elif len({e["source"] for e in opciones[0]["evidences"]}) < minimo:
            pendientes[campo] = "fuentes insuficientes"
        else:
            seleccion[campo] = opciones[0]["id"]
    return seleccion, pendientes


def completar(formatos, trabajo, datos):
    import fill_docx_template
    import fill_xlsx_template

    motores = {".docx": fill_docx_template, ".xlsx": fill_xlsx_template}
    generados = []
    destino = trabajo / "formatos"
    destino.mkdir()
    for formato in sorted(formatos.iterdir()):
        motor = motores.get(formato.suffix.lower())
        if not motor or formato.name.startswith(("~$", ".")):
            continue
        if formato.is_symlink() or not formato.is_file():
            raise ValueError("Los formatos deben ser archivos locales")
        ruta = destino / formato.name
        informe = motor.run(Namespace(template=formato, data=datos, mapping=None, out=ruta))
        if informe["missing"] or not informe["filled"]:
            raise ValueError(f"Comprueba los marcadores de {formato.name}")
        generados.append(ruta)
    if not generados:
        raise ValueError("Se esperaba al menos un formato DOCX o XLSX con marcadores")
    return generados


def empaquetar(trabajo, generados, entrada, originales):
    miembros = [(ruta, ruta_segura("formatos", ruta.name)) for ruta in generados]
    miembros.extend((ruta, ruta_segura("originales", ruta.relative_to(entrada).as_posix()))
                     for ruta in originales)
    nombres = [nombre for _, nombre in miembros]
    if len(set(n.casefold() for n in nombres)) != len(nombres):
        raise ValueError("Dos archivos tendrían el mismo nombre en el expediente")
    with ZipFile(trabajo / "expediente.zip", "x", compression=ZIP_DEFLATED) as z:
        z.writestr("indice.txt", "\n".join(nombres) + "\n")
        for ruta, nombre in miembros:
            z.write(ruta, nombre)


def ejecutar(args, trabajo):
    reglas = leer_perfil(args.perfil)
    caso, originales, inventario = examinar(args.entrada, reglas, args.ocr, trabajo)
    guardar(trabajo / "inventario.json", inventario)
    guardar(trabajo / "candidatos.json", caso)
    contenido = json.dumps([caso, inventario], ensure_ascii=False, sort_keys=True)
    huella = hashlib.sha256(contenido.encode("utf-8")).hexdigest()
    decisiones = {}
    if args.decisiones:
        documento = json.loads(args.decisiones.read_text(encoding="utf-8-sig"))
        if documento["revision"] != huella:
            raise ValueError("La revisión no corresponde a las evidencias actuales")
        decisiones = documento["seleccion"]
    seleccion, pendientes = revisar(caso, reglas, decisiones)
    guardar(trabajo / "revision.json", {
        "revision": huella, "seleccion": seleccion, "pendientes": pendientes,
    })
    if pendientes:
        return {"estado": "revisar", "pendientes": pendientes}
    datos = trabajo / "datos.json"
    guardar(datos, _case.project(caso, seleccion))
    generados = completar(args.formatos, trabajo, datos)
    empaquetar(trabajo, generados, args.entrada, originales if args.incluir_originales else [])
    return {"estado": "completo", "documentos": len(originales), "formatos": len(generados)}
