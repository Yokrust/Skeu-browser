# Skeu Browser

Navegador de escritorio basado en Firefox ESR. El botón **Cuaderno** abre las notas de la página activa. El **Índice** permite leerlas sin conexión. El selector **Material** cambia entre Frutiger Aero y Frutiger Metro.

## Abrir en macOS

Con Python 3.9 o posterior, abre **Abrir Skeu.command** en Finder o ejecuta `python3 tools/mac.py`. En el primer arranque se descarga la imagen de Mozilla fijada en `upstream.json`, se verifica su SHA-256 y se prepara una copia local de desarrollo. La aplicación se abre con su propio perfil en `.skeu/profile`. Esa carpeta contiene tus notas y se excluye de Git. Las actualizaciones de ESR se incorporan al actualizar la revisión fijada del proyecto.

## Desarrollo

```sh
python3 tools/mac.py --test
```

La prueba arranca el navegador dos veces con un perfil temporal y sirve dos páginas de prueba en la interfaz de red local. Para preparar el árbol fuente completo en un directorio de desarrollo dedicado, usa el tag de `upstream.json`.

```sh
git clone --depth 1 --branch FIREFOX_153_9_0esr_RELEASE https://github.com/mozilla-firefox/firefox.git ../skeu-esr
python3 tools/prepare-source.py ../skeu-esr
cd ../skeu-esr
./mach bootstrap
./mach build
./mach run
```

El arranque local para macOS reutiliza el ejecutable de ESR y empaqueta los mismos cambios de interfaz que se aplican al código fuente. La compilación completa requiere el entorno de desarrollo de Mozilla. [Compilar Firefox en macOS](https://source.firefox.dev/docs/setup/macos_build.html)

Las decisiones y el alcance del proyecto se mantienen en [Skeu Browser en Linear](https://linear.app/ynon/project/skeu-browser-63fb310322c0).
