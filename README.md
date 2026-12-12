# FRAME STUDIO

Aplicación de video portátil para Windows x64. Interfaz oscura con acentos dorados, comparador 16:9, timeline y herramientas Preparar, Reencuadrar, Proteger, Mejorar y Entregar. Clips de hasta 120 segundos y 1 GB.

## Funciones del motor Windows

- Preparación de una copia ligera para el navegador; exportación desde el original.
- Reencuadre horizontal, vertical y cuadrado; recorte por focal equivalente de 16 a 300 mm según la focal de origen indicada manualmente.
- Exposición, contraste, saturación, nitidez y reducción de ruido.
- Detección automática de rostros y matrículas al cargar: analiza todos los fotogramas de la copia de video, incluyendo entradas tardías. Hasta 36 zonas, con aviso si se alcanza el límite.
- Seguimiento con redetección y zonas manuales adicionales con CSRT. Desenfoque, mosaico y bloque sólido acompañan la trayectoria en el MP4 final.
- Ajuste por fotogramas: arrastrar una máscara para moverla y su esquina para redimensionarla. La corrección puede limitarse a un fotograma o suavizarse alrededor de él; se guarda para la exportación.
- Botones para avanzar o retroceder un fotograma, volver al original sin borrar el archivo y recuperar los ajustes anteriores.
- Señalización de tramos perdidos y confirmación de revisión antes de exportar si existen pérdidas.
- Exportación H.264/AAC con FPS constantes, progreso, cancelación y descarga.
- HLG/PQ se convierte a SDR. Los archivos permanecen en el PC.

La detección utiliza YuNet para rostros y YOLOX para matrículas, sin identificar personas ni leer los caracteres. Puede omitir objetos pequeños, desenfocados o tapados y producir falsos positivos. Revisa la cobertura completa y corrige las trayectorias antes de compartir el video. Las zonas manuales se siguen desde el momento de selección hasta el final y se señala el tramo previo sin analizar. Las focales simulan encuadres por recorte y no cambian la perspectiva ni recuperan detalle perdido.

## Abrir el paquete portátil

Extraer el ZIP completo en una carpeta con escritura y ejecutar `INICIAR.bat`. Incluye Python, FFmpeg y OpenCV; no requiere Node ni cuentas. Mantener la ventana abierta mientras se trabaja. Dirección local: `http://127.0.0.1:8010`.

## Ejecutar desde el código

Python 3.12, FFmpeg y FFprobe en PATH:

```powershell
python -m pip install -r requirements.txt
python descargar_modelos.py
python server.py
```

También se reconocen `runtime/ffmpeg/ffmpeg.exe` y `ffprobe.exe`. El código fuente no incluye los binarios ni los videos del usuario; `runtime/` y `projects/` están excluidos del repositorio.

## Publicación en Vercel

Importar este repositorio en Vercel. `vercel.json` genera `dist/` con `npm run build`, sin dependencias de frontend.

**Vercel publica la interfaz y una vista rápida en el navegador.** Allí puedes abrir MP4 compatibles y explorar controles sin enviar el archivo a servidores. El seguimiento CSRT, los filtros completos y la exportación requieren el motor Windows. No se presenta el despliegue estático como un servidor de procesamiento.

## Validación

Probada la detección con fotografías reales de rostro y matrícula dentro de un clip de prueba: entrada tardía, desaparición y reaparición. Se verificaron en los píxeles del MP4 la posición corregida y las exportaciones de bloque y mosaico. En el navegador se comprobaron carga con detección, movimiento y tamaño por arrastre, restauración del original y recuperación de ajustes. El enlace compartido se probó sin cookies.

Probados carga, vista procesada, solicitudes parciales para reproducción, MP4 con audio, dimensiones/FPS/duración, cancelación, rechazo de clips largos y coordenadas inválidas. El seguimiento se probó con un objeto texturado en movimiento y verificando píxeles del MP4 exportado: la máscara acompaña al objeto y abandona su posición inicial. También se probaron exportaciones con desenfoque y mosaico y bloqueo de exportación ante tramos sin confirmar. Estas pruebas sintéticas no reemplazan pruebas con material real de terreno.

## Dependencias

Los modelos se incluyen en el ZIP; para ejecutar el código fuente, `descargar_modelos.py` los instala y verifica SHA-256. Procedencia, enlaces, hashes y licencias están en `modelos.json`. YuNet: MIT, OpenCV Zoo. YOLOX-tiny para matrículas: Apache-2.0, open-lpr. Sus avisos se conservan en `runtime/models/`. No se redistribuyen imágenes de entrenamiento.

Python: PSF. OpenCV: Apache 2.0 y avisos incluidos en su distribución. NumPy: BSD. FFmpeg: licencia de la compilación distribuida; el paquete portátil conserva sus avisos. Fuentes y configuración de la compilación: https://www.gyan.dev/ffmpeg/builds/ y https://ffmpeg.org/download.html.
