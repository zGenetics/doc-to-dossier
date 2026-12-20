import hashlib
import io
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path, PurePosixPath

from pypdf import PdfReader, PdfWriter

import _expediente_zip as ez
from _derivados import FormatoTipadoError, normalizar_monto

def importe_propio(monto, porcentaje=None, en_consorcio=False) -> str | None:
    if monto in (None, ""):
        return None
    try:
        normal = normalizar_monto(str(monto))
        cantidad = Decimal(normal["amount"])
        if en_consorcio or porcentaje not in (None, ""):
            texto = str(porcentaje or "").strip().removesuffix("%").strip()
            if not re.fullmatch(r"\d+(?:[.,]\d+)?", texto):
                return None
            pct = Decimal(texto.replace(",", "."))
            if not Decimal("0") < pct <= Decimal("100"):
                return None
            cantidad = cantidad * pct / Decimal("100")
        cantidad = cantidad.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if cantidad <= 0:
            return None
        moneda = {"PEN": "S.", "USD": "US$"}.get(normal.get("currency"))

        return f"{moneda + ' ' if moneda else ''}{cantidad:,.2f}"
    except (FormatoTipadoError, InvalidOperation, KeyError):
        return None


def verificar_paginas(datos: bytes, paginas_fuente: list[tuple], huella) -> None:
    resultado = PdfReader(io.BytesIO(datos))
    if len(resultado.pages) != len(paginas_fuente):
        raise ValueError("El consolidado de experiencia perdió o agregó páginas")
    lectores = {}
    for index, (path, pagina) in enumerate(paginas_fuente):
        if str(path) not in lectores:
            lectores[str(path)] = PdfReader(str(path))
        if huella(resultado.pages[index]) != huella(lectores[str(path)].pages[pagina - 1]):
            raise ValueError(f"La página {index + 1} del consolidado no coincide con {Path(path).name}, pág. {pagina}")


def consolidar(entradas: list[dict], obras: list[dict], huella) -> list[dict]:
    por_obra = {obra["clave"]: obra for obra in obras}
    grupos = {}
    for e in entradas:
        if e.get("obra") and e["carpeta"] == ez.EXPERIENCIA_DIR:
            grupos.setdefault(e["obra"], []).append(e)
    usados = {e["destino"].casefold() for e in entradas}
    eliminadas, agregadas = set(), []
    enteros = {str(e["origen"]): e["destino"] for e in entradas if e.get("origen") and not e.get("obra")}
    cambios = {}

    def conservar_original(e, motivo):
        fuente = e.get("fuente") or e["origen"]
        if str(fuente) not in enteros:
            nombre = PurePosixPath(str(e.get("archivo") or Path(fuente).name).replace('\\', '/')).name
            nombre = e.get("nombre_corto_original") or nombre
            original = ez._unico(ez.ruta_segura(e["actor"], nombre), usados)
            enteros[str(fuente)] = original
            agregadas.append({"origen": fuente, "destino": original, "carpeta": None,
                "actor": e["actor"], "obra": None, "archivo": e.get("archivo"),
                "ruta_origen": e.get("ruta_origen"),
                "motivo": motivo, "contiene": "original completo",
                "sha256": hashlib.sha256(Path(fuente).read_bytes()).hexdigest()})
        return enteros[str(fuente)]

    for clave, documentos in grupos.items():
        obra = por_obra[clave]
        if obra.get("seleccionada") is False:
            obra["notas"].append(obra.get("estado") or "fuera de las tres mejores experiencias aplicables")
            for e in documentos:
                original = conservar_original(e, "Original completo de experiencia no seleccionada; no se acredita como experiencia elegida")
                eliminadas.add(id(e))
                cambios[e["destino"]] = original
            continue
        pdfs = [e for e in documentos if PurePosixPath(e["destino"]).suffix.lower() == ".pdf"]
        if not pdfs:
            obra["notas"].append("sus documentos no son PDF: se conservan sin consolidar")
            continue
        writer, paginas_fuente, vistas = PdfWriter(), [], set()
        try:
            for e in pdfs:
                fuente = e.get("fuente") or e["origen"]
                lector = PdfReader(io.BytesIO(e["datos"])) if "datos" in e else PdfReader(str(fuente))
                if lector.is_encrypted:
                    raise ValueError("PDF cifrado")
                inicio = e["desde"] if e.get("fuente") else 1
                for offset, pagina in enumerate(lector.pages):
                    identidad = (str(Path(fuente).resolve()), inicio + offset)
                    if identidad not in vistas:
                        writer.add_page(pagina)
                        paginas_fuente.append((fuente, inicio + offset))
                        vistas.add(identidad)
            if not paginas_fuente:
                raise ValueError("PDF sin páginas")
            out = io.BytesIO()
            writer.write(out)
            datos = out.getvalue()
            verificar_paginas(datos, paginas_fuente, huella)
        except Exception as exc:

            obra["notas"].append(f"no se pudo consolidar su PDF: {exc}; revisar los documentos originales")
            continue
        monto = importe_propio(obra.get("monto"), obra.get("pct_participacion"), obra.get("en_consorcio"))

        carpeta_obra = PurePosixPath(obra["carpeta"])
        titulo = re.sub(r"^\d{2,}\s+", "", carpeta_obra.name) or "Experiencia"
        nombre = " - ".join(filter(None, (titulo, monto)))
        destino = ez._unico(ez.ruta_segura(str(carpeta_obra.parent), nombre + ".pdf"), usados)
        obra["documento"] = destino
        if not monto:
            obra["notas"].append("el nombre no incluye importe: falta un monto o porcentaje atribuible respaldado")
        detalles = []
        for e in pdfs:
            eliminadas.add(id(e))
            cambios[e["destino"]] = destino
            fuente = e.get("fuente") or e["origen"]
            detalles.append(e["contiene"])

            conservar_original(e, f"Original completo; sustentos consolidados en {destino}")
        agregadas.append({"destino": destino, "carpeta": ez.EXPERIENCIA_DIR, "actor": obra["actor"],
            "obra": clave, "datos": datos, "fuente": paginas_fuente[0][0], "desde": 1,
            "hasta": len(paginas_fuente), "paginas_fuente": paginas_fuente,
            "sha256": hashlib.sha256(datos).hexdigest(), "motivo": "",
            "contiene": f"{len(paginas_fuente)} páginas; " + "; ".join(dict.fromkeys(detalles))})
    salida = [e for e in entradas if id(e) not in eliminadas] + agregadas
    if cambios:
        patron = re.compile("|".join(re.escape(n) for n in sorted(cambios, key=len, reverse=True)))
        for e in salida:
            e["motivo"] = patron.sub(lambda m: cambios[m.group()], e.get("motivo") or "")
        for obra in obras:
            obra["notas"] = [patron.sub(lambda m: cambios[m.group()], nota) for nota in obra["notas"]]
    return salida
