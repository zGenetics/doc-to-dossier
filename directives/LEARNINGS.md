# Notas de mantenimiento

- **Recuento de fuentes.** Dos archivos con el mismo contenido pueden tener nombres distintos. La deduplicación ocurre antes de contar las fuentes que respaldan un campo. El caso está cubierto en `test_dossier.py`.
- **Ubicación de la evidencia.** Word y Excel se leen por bloques lógicos. Para una referencia de página impresa usa el PDF correspondiente y comprueba la numeración.
- **Formatos externos.** El empaquetador admite familias de formatos en un directorio de trabajo independiente. Prueba ese recorrido en una clonación limpia que carezca de recetas locales.
