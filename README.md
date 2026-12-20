# Doc to Dossier

Convierte documentos dispersos en un expediente revisable. El motor extrae datos de PDF, Word, Excel, imágenes y texto, compara los valores entre fuentes y completa tus propios formatos DOCX y XLSX. Todo el flujo básico se ejecuta en tu equipo.

Por ejemplo, una solicitud en Word identifica un proyecto y una hoja de cálculo detalla las unidades solicitadas. Ambos documentos deben tener la misma referencia. Si coinciden, el motor prepara una ficha, una hoja de control y un ZIP con índice. Si difieren, muestra los valores y su origen para que decidas cuál usar.

```mermaid
flowchart LR
    A[Documentos] --> B[Lectura y OCR]
    B --> C[Valores y evidencias]
    C --> D{¿Cumplen las reglas?}
    D -->|Sí| E[Word y Excel]
    D -->|No| F[Revisión]
    F -->|Decisión o nueva fuente| C
    E --> G[Expediente ZIP]
```

## Pruébalo en cinco minutos

Usa Python 3.14 en un entorno virtual. La demostración genera entradas y formatos ficticios en una carpeta nueva. Solo necesitas las dependencias de Python.

```sh
git clone https://github.com/zGenetics/doc-to-dossier.git
cd doc-to-dossier
python -m venv .venv
```

En PowerShell activa el entorno con `.\.venv\Scripts\Activate.ps1`. En Linux y macOS usa `source .venv/bin/activate`.

```sh
python -m pip install -r requirements.txt
python examples/crear_demo.py demo
python execution/dossier.py demo/entrada --perfil demo/perfil.json --formatos demo/formatos --salida demo/salida
```

Abre `demo/salida/expediente.zip`. La referencia **DEMO-42** debe aparecer tanto en la ficha como en la hoja de control. En `datos.json` puedes rastrearla hasta los dos documentos de entrada.

| Archivo de salida | Qué permite comprobar |
| --- | --- |
| `inventario.json` | Documentos únicos, copias y método de lectura por unidad |
| `candidatos.json` | Valores detectados, archivo, página o bloque y fragmento de evidencia |
| `revision.json` | Selecciones, campos pendientes e identificador de la revisión |
| `datos.json` | Campos resueltos que alimentan los formatos |
| `formatos/` | Copias rellenadas de los documentos de salida |
| `expediente.zip` | Índice y formatos listos para revisar |

Cada ejecución usa una carpeta de salida nueva. Los originales se añaden al ZIP únicamente con `--incluir-originales`. Los JSON de trabajo quedan fuera del paquete.

## Adáptalo a tus documentos

1. Reúne las fuentes de **un solo caso** en una carpeta. Se procesan también sus subcarpetas.
2. Escribe un perfil JSON con los campos que esperas encontrar. Cada expresión tiene un grupo de captura. El ejemplo exige que dos archivos de contenido distinto confirmen la referencia.
3. Escribe `{{caso.referencia}}` en un párrafo de Word o una celda de Excel. Pon tus formatos en una carpeta independiente.
4. Ejecuta el comando de la demostración con tus rutas. Revisa las evidencias y el resultado antes de compartirlo.

```json
{
  "caso.referencia": {
    "patron": "Referencia: *([A-Z]+-[0-9]+)",
    "min_fuentes": 2
  }
}
```

Los campos del perfil son obligatorios. El motor compara texto tras unificar espacios. El catálogo avanzado permite normalizar, entre otros, importes y fechas. Los archivos idénticos cuentan una sola vez. En Word y Excel el número de unidad indica un bloque lógico. En PDF indica la página.

## Prueba una discrepancia

```sh
python examples/crear_demo.py revision --conflicto
python execution/dossier.py revision/entrada --perfil revision/perfil.json --formatos revision/formatos --salida revision/primera
```

El código de salida **3** indica que el expediente requiere revisión. Consulta las dos referencias en `primera/candidatos.json`, dentro de `fields → caso.referencia → candidates`. Copia `primera/revision.json` a `revision/decision.json`. En el objeto `seleccion` añade la clave `caso.referencia` con el `id` del candidato que respalde el documento correcto. Conserva el campo `revision`.

```sh
python execution/dossier.py revision/entrada --perfil revision/perfil.json --formatos revision/formatos --decisiones revision/decision.json --salida revision/final
```

Si cambian las evidencias, genera una nueva revisión. Una decisión solo puede elegir un candidato existente y debe cumplir el mínimo de fuentes. Para un campo ausente, corrige la extracción o añade el documento que lo acredita.

## OCR opcional

El lector de PDF usa `pdftotext` si está disponible y recurre a `pypdf` para texto digital. Para imágenes, escaneos y páginas sin texto, instala Poppler y Tesseract con los idiomas necesarios, añade sus ejecutables al PATH y pasa `--ocr spa` para español. Usa `tesseract --list-langs` para consultar los idiomas locales.

El motor avanzado admite un segundo OCR con RapidOCR y ONNX Runtime. Consulta los nombres de los tres modelos locales en [el adaptador de OCR](execution/_ocr_ppocr.py). Se buscan en `vendor/ppocr/`.

## Para proyectos más complejos

El [flujo avanzado](docs/motor.md) permite clasificar páginas, distinguir participantes, validar identidades, contrastar una extracción externa, aplicar decisiones por campo, completar tablas y agrupar el expediente por categoría. Incluye analizadores para documentos de contratación, identificación y fianzas de Perú. Adapta los criterios del perfil a tu caso antes de utilizarlos.

Para integrar el motor en otro programa, lee el JSON de la salida estándar y consulta el código de retorno. En `dossier.py`, **0** indica entrega completa, **1** error de proceso, **2** argumentos inválidos y **3** revisión pendiente. Los registros van a la salida de error.

- [Guía de operación y revisión](directives/expediente.md)
- [Arquitectura y comandos especializados](docs/motor.md)
- [Cómo contribuir y ejecutar las pruebas](AGENTS.md)

## Privacidad

Trabaja con formatos de confianza. Los documentos generados pueden conservar metadatos, comentarios, hojas ocultas y contenido de los archivos originales. Los JSON incluyen fragmentos de las fuentes. Revisa el contenido del paquete y sus propiedades antes de distribuirlo. Mantén los datos y las recetas personales fuera de Git.
