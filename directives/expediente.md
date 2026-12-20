# Operar un expediente

## Preparar el caso

Mantén separadas las carpetas de entrada, formatos y resultados. Usa un directorio de trabajo privado para conservar los datos, las decisiones y los documentos generados. Los archivos de trabajo pueden contener datos personales. Para reproducir un problema usa información inventada.

- Elige el perfil y enumera sus campos obligatorios. El comando general admite nombres como `grupo.campo`, en minúsculas, con cifras y guiones bajos.
- Usa expresiones regulares de confianza. El motor activa las opciones de búsqueda multilínea y coincidencia sin distinción de mayúsculas. El valor extraído conserva su escritura original.
- Prepara documentos DOCX y XLSX con marcadores. Mantén el marcador completo en un solo párrafo o celda. Comprueba que cada formato tenga al menos un campo que el motor pueda rellenar.
- Para texto plano usa UTF-8. Para Excel guarda primero los cálculos en la aplicación de origen. El lector usa el último valor guardado de las fórmulas.

## Revisar

1. Consulta el inventario para comprobar que estén todas las fuentes. En un PDF mixto revisa también las páginas que tienen algo de texto digital sobre una imagen. El comando general usa OCR en páginas vacías e imágenes. El volcado avanzado permite controlar la densidad mínima.
2. Contrasta cada candidato con el archivo indicado en `source`, la unidad de `page` y el fragmento de `evidence`. Los conteos de fuentes se basan en archivos únicos por contenido, no en el número de repeticiones del texto.
3. Cuando dos documentos se contradigan, revisa las versiones y el contexto antes de elegir el identificador del candidato. Si quedan dudas, conserva el estado pendiente. Una fuente adicional puede exigir otra revisión.
4. Ejecuta de nuevo con `--decisiones` y un destino nuevo. Verifica el expediente final, las tablas, los saltos de página y los adjuntos.

## Compartir

El ZIP básico incluye el índice y los formatos completados. Añade los originales solo cuando sean necesarios para el destinatario. El empaquetador especializado incluye fuentes por diseño y permite especificar una lista con `--documentos`. Revisa nombres, propiedades, anotaciones y archivos adjuntos antes de compartir cualquier salida.
