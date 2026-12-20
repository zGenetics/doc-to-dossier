import re

from _extract_common import V, normalize, set_if_present

def parse_pdt_621(pages: list[str], source: str) -> dict | None:
    text = normalize(" ".join(pages))
    periodo_m = re.search(r"Per[ií]odo\s*:?\s*(\d{6})\b", text)
    ingresos_m = re.search(r"Ingresos Netos\s+301\s+([\d,]+\.\d{2})", text)
    if not periodo_m or not ingresos_m:
        return None
    return {
        "periodo": periodo_m.group(1),
        "ingresos_netos": float(ingresos_m.group(1).replace(",", "")),
        "source": source,
    }


def promediar_pdt_621(registros: list[dict]) -> tuple[dict | None, list[str]]:
    por_periodo: dict[str, set[float]] = {}
    for r in registros:
        por_periodo.setdefault(r["periodo"], set()).add(r["ingresos_netos"])
    choques = sorted(p for p, importes in por_periodo.items() if len(importes) > 1)
    if choques:
        return None, [f"PDT 621: el periodo {', '.join(choques)} aparece con importes distintos"
                      " (¿original y rectificatoria?); tomador.ingresos_mensuales no se promedia:"
                      " decidelo con el especialista"]
    if not por_periodo:
        return None, []
    periodos = sorted(por_periodo)
    promedio = sum(next(iter(por_periodo[p])) for p in periodos) / len(periodos)
    fuente = f"promedio de {len(periodos)} PDT 621 (periodos {', '.join(periodos)})"
    return V(f"S/ {promedio:,.2f}", fuente, "inferido"), []


def parse_estado_situacion_financiera(pages: list[str], source: str) -> dict:
    out: dict = {}
    norm = normalize(" ".join(pages))

    fecha_m = re.search(r"Al\s+(\d{1,2}\s+de\s+\w+\s+de\s+\d{4})", norm, re.IGNORECASE)
    set_if_present(out, "fecha_corte", fecha_m.group(1) if fecha_m else None, source, "text")

    activo_m = re.search(r"TOTAL ACTIVO\s+([\d,]+\.\d{2})(?!\s*\+)", norm, re.IGNORECASE)
    set_if_present(out, "total_activo", f"S/ {activo_m.group(1)}" if activo_m else None, source, "text")

    pasivo_m = re.search(r"TOTAL PASIVO\s+([\d,]+\.\d{2})(?!\s*\+)", norm, re.IGNORECASE)
    set_if_present(out, "total_pasivo", f"S/ {pasivo_m.group(1)}" if pasivo_m else None, source, "text")

    patrimonio_m = re.search(r"TOTAL PATRIMONIO\s+([\d,]+\.\d{2})", norm, re.IGNORECASE)
    set_if_present(out, "total_patrimonio", f"S/ {patrimonio_m.group(1)}" if patrimonio_m else None, source, "text")

    return out
