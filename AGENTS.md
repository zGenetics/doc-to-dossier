# Guía de desarrollo de Doc to Dossier

El proyecto usa Python 3.14. Ejecuta los comandos desde la raíz. Lee el [mapa del motor](docs/motor.md) y la [guía de revisión](directives/expediente.md) antes de cambiar el flujo.

## Contratos

- Mantén los comandos en `execution/`. Los módulos reutilizables comienzan con guion bajo. Conserva las opciones de CLI, los nombres de los campos y los códigos de salida que consumen otros comandos.
- Usa JSON por la salida estándar y registros por la salida de error. Documenta las excepciones de cada comando.
- Conserva la evidencia al normalizar un valor. Una decisión humana se vincula a su candidato y a la revisión en la que se tomó.
- Genera muestras sintéticas en directorios temporales. Evita incorporar archivos de trabajo, nombres reales, rutas personales, secretos, formularios o recetas privadas al repositorio.

## Comprobar un cambio

```sh
python -m unittest discover -s execution/tests
```

Prueba también la [demostración](README.md) y el caso de conflicto en dos carpetas nuevas. Inspecciona el contenido final del Word, Excel y ZIP. Cuando cambien reglas, revisa los casos de ausencia de evidencias y fuentes duplicadas. Antes de enviar cambios revisa los archivos preparados con `git diff --cached`.

Registra en [LEARNINGS.md](directives/LEARNINGS.md) los hallazgos reproducibles que ayuden a evitar un problema en otra sesión. Este archivo es la guía común para los asistentes de desarrollo.
