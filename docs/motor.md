# Motor documental por etapas

El comando general de [la demostración](../README.md) sirve para casos con campos definidos por expresiones regulares. Los comandos por etapas permiten aportar una extracción estructurada, mantener versiones de cada dato, repartir formatos entre participantes y generar un expediente por categorías. Ambos recorridos comparten los lectores, la consolidación de candidatos y los motores de llenado.

## Arquitectura

| Capa | Responsabilidad | Entrada al código |
| --- | --- | --- |
| Directivas | Criterios de operación, revisión y privacidad | [Guía de expediente](../directives/expediente.md) |
| Orquestación | Orden de ejecución, tratamiento de errores y decisión de entrega | [dossier.py](../execution/dossier.py) y [flujo general](../execution/_flujo.py) |
| Ejecución | Lectura, extracción, validación, compilación y empaquetado | [Módulos y comandos](../execution/) |

Los comandos especializados se ejecutan desde la raíz del repositorio. Consulta cada interfaz con `python execution/<script>.py --help`. Usa rutas nuevas para cada corrida y conserva los JSON intermedios en el espacio privado del caso.

## Preparar un formato propio

Para probar el flujo especializado, crea una carpeta `trabajo/entrada` con las fuentes y otra `trabajo/formatos/LOCAL/con_marcadores`. Guarda en esta última un Word llamado `Ficha.docx` con el párrafo `Proyecto: {{obra.denominacion}}`. Crea `trabajo/extraccion.json` con los datos sintéticos siguientes.

```json
{
  "obra": {
    "denominacion": {
      "value": "Biblioteca de prueba",
      "source": "nota.txt",
      "page": 1,
      "method": "text"
    }
  }
}
```

El catálogo de [campos](../execution/schemas/campos.json) describe registros, listas y tipos. Una receta relaciona los campos con posiciones o marcadores en un formato. El identificador `LOCAL` representa la familia de formatos que elijas. Mantén tu familia y sus recetas en un directorio privado.

```sh
python execution/insert_markers.py --from-template trabajo/formatos/LOCAL/con_marcadores/Ficha.docx --out trabajo/reglas/LOCAL/Ficha.json
python execution/build_case.py --regex trabajo/extraccion.json --out trabajo/candidatos.json
python execution/init_case.py --client-dir trabajo/entrada --policy revision_guiada --assignment scope=tomador,insurer=LOCAL,template=Ficha --out trabajo/caso.json
python execution/validate_case.py --case trabajo/candidatos.json --manifest trabajo/caso.json --rules execution/rules/solicitud_fianza_v1.json --tipo-tomador persona_juridica --marcadores-dir trabajo/reglas --out trabajo/validacion.json --approved-out trabajo/aprobado.json
```

Continúa cuando la validación permita generar el borrador revisado. En el ejemplo se usa un solo campo y un único participante.

```sh
python execution/compile_assignment.py --approved trabajo/aprobado.json --manifest trabajo/caso.json --out-dir trabajo/salidas --rules execution/rules/solicitud_fianza_v1.json --marcadores-dir trabajo/reglas
python execution/generar_entrega.py --manifest trabajo/caso.json --validation trabajo/validacion.json --approved-dir trabajo/salidas --plantillas-dir trabajo/formatos --marcadores-dir trabajo/reglas --entregas-dir trabajo/entregas
```

Abre el Word bajo `trabajo/entregas` y comprueba que se lea **Proyecto: Biblioteca de prueba**. Para mantener formatos más complejos, `verify_markers.py` revisa la correspondencia entre las recetas y los campos. `estado_plantillas.py` detecta formatos que requieren regeneración.

## Extraer desde fuentes reales

Configura Poppler en el PATH. Para PDF escaneados o fotos, instala Tesseract y el idioma correspondiente. El análisis especializado reconoce estructuras habituales de documentos peruanos. Si la estructura de origen cambia, revisa los patrones y usa muestras ficticias para comprobar los analizadores.

```sh
python execution/dump_client_text.py --client-dir trabajo/entrada --out-dir trabajo/textos --ocr-cache trabajo/cache
python execution/inventariar_documentos.py --texto-dir trabajo/textos --out trabajo/inventario.json
python execution/check_identities.py --dump-dir trabajo/textos --out trabajo/identidades.json
python execution/extract_client_data.py --client-dir trabajo/entrada --ocr-cache trabajo/cache --out trabajo/extraccion.json
```

Verifica la cobertura de lectura, las identidades y los campos detectados antes de construir candidatos. El volcado permite localizar páginas de interés con `seleccionar_paginas.py`. También puedes aportar otra extracción en JSON con `build_case.py --llm`. El usuario o su aplicación provee ese archivo. El motor consolida los resultados localmente.

## Revisión y reglas

- **Identidades y participantes.** Separa fuentes de personas o entidades diferentes. Usa `build_case.py --participant ID=archivo.json` por integrante. El manifiesto admite los ámbitos `tomador`, `consorcio`, `participant:<id>` y `persona:<participante>/<persona>`.
- **Discrepancias.** La política `revision_guiada` exige resolver los bloqueos. Registra la elección y su justificación con `apply_decisions.py`. Repite la validación con `--decisions`. La política `revision_ia` admite borradores para revisión con campos pendientes.
- **Listas.** Los motores admiten filas repetibles, casillas y campos alternativos. En Word se puede usar `{{accionistas[].nombre}}` en una fila de tabla para expandirla. En Excel se definen bloques mediante recetas. Para contrastar antecedentes con sus soportes usa `revisar_experiencias.py` y `decidir_experiencia.py`.
- **Reglas locales.** Copia el perfil pertinente de [rules](../execution/rules/) a tu directorio de trabajo y adáptalo al proceso. Los criterios de vigencia y evidencia son parámetros de ejemplo. Las declaraciones personales, el origen de fondos, la modalidad y los importes de cobertura requieren configuración o datos explícitos. Para habilitar los cálculos opcionales configura `pct_suma_asegurada` y `dias_hasta_vigencia` en `cobertura`.
- **Control de cambios.** Usa `run_regression.py --data` con un caso sintético y tus rutas de formatos y resultados esperados. Para comparar analizadores sobre dos versiones del mismo texto usa `comparar_parsers.py`.

## Organizar la entrega por categorías

El empaquetador avanzado trabaja con el inventario y los originales. Para un solo caso puedes apuntar `--formatos-dir` a la carpeta que contiene los subdirectorios de cada familia. Sustituye la fecha por la de la entrega.

```sh
python execution/empaquetar_expediente.py --originales trabajo/entrada --inventario trabajo/inventario.json --cliente DEMO --fecha 2030-01-01 --formatos-dir trabajo/entregas/entrada --sin-pdf --out trabajo/expediente.zip
```

Inspecciona el índice del ZIP, incluidos los archivos sin categoría. Con `--sin-pdf` se conservan los editables y se omite la conversión automática. Para convertir usa una instalación local de Office en Windows o LibreOffice. Los comandos `separar_oferta.py`, `captar_anexo1.py` y `captar_promesa.py` ofrecen herramientas adicionales para analizar ofertas en PDF.
