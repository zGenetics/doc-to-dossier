import re
from pathlib import Path
import _scopes
from _entregables import RAIZ, carpeta, identidad_visible, nombre_corto, subcarpetas

TITULOS = {'Solicitud': 'Solicitud',
 'SolicitudConsorcio': 'Solicitud consorcio',
 'CartaNombramiento': 'Carta de nombramiento',
 'DebidaDiligenciaPJ': 'Debida diligencia',
 'DebidaDiligenciaPN': 'Debida diligencia',
 'Experiencia': 'Experiencia',
 'ExperienciaObras': 'Experiencia de obras',
 'FianzasVigentes': 'Fianzas vigentes',
 'OrigenFondos': 'Origen de fondos',
 'Patrimonial': 'Declaracion patrimonial',
 'PatrimonialPN': 'Declaracion patrimonial PN',
 'PatrimonialPJ': 'Declaracion patrimonial PJ',
 'PatrimonialCorporativa': 'Declaracion patrimonial corporativa',
 'RelacionPatrimonial': 'Relacion patrimonial',
 'ConocimientoCliente': 'Conocimiento del cliente',
 'BackLog': 'Backlog',
 'InfConsolidada': 'Informacion consolidada',
 'DeclaracionBienes': 'Declaracion de bienes',
 'ObrasEnEjecucion': 'Obras en ejecucion',
 'NoCumplimiento': 'No cumplimiento',
 'CondicionesGenerales': 'Condiciones generales',
 'BeneficiariosFinales': 'Beneficiarios finales',
 'Resumen1': 'Resumen 1',
 'Resumen2': 'Resumen 2'}
PAREJAS_PJ_PN = {'DebidaDiligenciaPJ': 'PJ', 'DebidaDiligenciaPN': 'PN'}

def _visible(id_: str, nombres: dict | None) -> str:
    nombre = (nombres or {}).get(id_)
    return nombre_corto(nombre) if nombre else identidad_visible(id_)

def cliente_visible(cliente: str) -> str:
    visible = identidad_visible(cliente)
    sin_prefijo = re.sub('^CONSORCIO\\s+', '', visible)
    return sin_prefijo or visible

def titulo_visible(plantilla: str) -> str:
    if plantilla in TITULOS:
        return TITULOS[plantilla]
    palabras = re.sub('(?<=[a-z0-9])(?=[A-Z])', ' ', plantilla)
    palabras = re.sub('[^A-Za-z0-9]+', ' ', palabras).strip()
    if not palabras:
        raise ValueError(f'La plantilla no deja ningun titulo usable: {plantilla!r}')
    return palabras[0].upper() + palabras[1:].lower()

def identidad_de(scope: str, cliente: str, nombres: dict | None=None) -> str:
    p = _scopes.partes(scope)
    if p['persona']:
        return _visible(p['persona'], nombres)
    if p['participante']:
        return _visible(p['participante'], nombres)
    return cliente_visible(cliente)

def parejas_pj_pn(asignaciones: list[dict], cliente: str, nombres: dict | None=None) -> frozenset:
    vistos: dict[tuple, set] = {}
    for a in asignaciones:
        plantilla = a.get('nombre_corto') or a['template']
        if plantilla in PAREJAS_PJ_PN:
            clave = (a['insurer'], subcarpetas(a['scope'], nombres), identidad_de(a['scope'], cliente, nombres))
            vistos.setdefault(clave, set()).add(plantilla)
    return frozenset((c for c, ps in vistos.items() if len(ps) == len(PAREJAS_PJ_PN)))

def nombre_de_entrega(cliente: str, plantilla: str, scope: str, extension: str, con_pareja: bool=False, nombres: dict | None=None) -> str:
    titulo = titulo_visible(plantilla)
    if con_pareja and plantilla in PAREJAS_PJ_PN:
        titulo = f'{titulo} {PAREJAS_PJ_PN[plantilla]}'
    ext = extension if extension.startswith('.') else f'.{extension}'
    return f'{titulo} - {identidad_de(scope, cliente, nombres)}{ext}'

def ruta_de_entrega(assignment: dict, extension: str, cliente: str, raiz: str | Path=RAIZ, cliente_dir: str | Path | None=None, parejas: frozenset=frozenset(), nombres: dict | None=None) -> Path:
    plantilla = assignment.get('nombre_corto') or assignment['template']
    carpeta_cliente = carpeta(Path(cliente_dir).name if cliente_dir else cliente)
    scope = assignment['scope']
    destino = Path(raiz).joinpath(carpeta_cliente, carpeta(assignment['insurer']), *subcarpetas(scope, nombres))
    con_pareja = (assignment['insurer'], subcarpetas(scope, nombres), identidad_de(scope, cliente, nombres)) in parejas
    return destino / nombre_de_entrega(cliente, plantilla, scope, extension, con_pareja, nombres)
