# GeoFotos

Aplicación de escritorio para poner, mover y quitar la ubicación (GPS) de fotos y vídeos arrastrándolos sobre un mapa.

## Instalación

```sh
sudo apt install libimage-exiftool-perl ffmpeg   # exiftool es imprescindible; ffmpeg, para miniaturas de vídeo
git clone https://github.com/wozzeck/geofotos.git
cd geofotos && ./install.sh
```

Crea `.venv/`, la orden `~/.local/bin/geofotos` y la entrada «GeoFotos» del menú. Se abre en una ventana propia de Chrome (o Chromium) con un perfil aparte, y al cerrarla se para el servidor local.

## Uso

| Acción | Resultado |
|---|---|
| Arrastrar foto(s) de la lista al mapa | Les pone esa ubicación |
| Arrastrar una foto del mapa a otro punto | La mueve |
| Clic en un grupo | Abre el mosaico de sus fotos |
| Arrastrar una foto del mosaico al mapa | La mueve a ese punto |
| Arrastrar un grupo entero | Mueve todas sus fotos a ese punto |
| Arrastrar del mapa o del mosaico a la lista | Quita la ubicación |
| Soltar encima de otra foto del mapa | Copia su ubicación exacta |
| Clic en una foto de la lista | La selecciona y centra el mapa si está ubicada |
| Clic en una foto del mapa o del mosaico, o doble clic en la lista | Pantalla completa (← → para pasar, Esc para salir) |
| Supr, o el botón «Borrar» (junto a «N seleccionados» o en la pantalla completa) | Borra las seleccionadas o la que se está viendo, después de confirmarlo |

- Lista: ordenar por fecha, nombre, tamaño, tipo o carpeta; filtrar por nombre; interruptor «Ocultar ubicadas»; selección múltiple con Ctrl y Mayús.
- Vista de lista o de mosaico, con el tamaño de las miniaturas ajustable (deslizador o Ctrl + rueda sobre la lista). Cada vista recuerda su tamaño. En el mosaico, las flechas se mueven en las cuatro direcciones. Por encima de 150 px se piden miniaturas de 640 px; en una carpeta remota eso descarga la foto entera (≈0,8 s por foto en la LAN), y después queda en caché.
- Mapa: OpenStreetMap, satélite (Esri), ortofoto PNOA e IGN (España), OpenTopoMap y CARTO claro/oscuro, más una capa de nombres. El buscador acepta lugares (Nominatim) o coordenadas `40.41, -3.70`.
- Candado del mapa: bloquea la edición para que arrastrar desde una foto mueva el mapa.
- Ctrl+Z deshace el último cambio de la sesión. El botón de historial permite revertir cualquier cambio anterior.
- Borrar manda a la papelera del sistema. En Nextcloud, a «Archivos eliminados», desde donde se recupera. En servidores sin papelera (SFTP, SMB, FTP, WebDAV genérico), el aviso dice que es definitivo y el botón sale en rojo. Si la papelera falla (por ejemplo, en un disco sin papelera), no se borra nada hasta volver a confirmarlo.

## Carpetas remotas

«Abrir… → Conectar a un servidor» monta la URL con GVFS (`gio mount`): `sftp://`, `smb://`, `dav://`, `davs://`, `ftp://`, `nfs://`, `afp://`. Si el servidor pide usuario, contraseña o confirmar una huella, la pregunta aparece en el diálogo. Las carpetas ya montadas desde el gestor de archivos salen como accesos directos. También vale cualquier ruta montada a mano (sshfs, rclone mount, cifs…).

Las miniaturas de JPEG remotos usan la miniatura EXIF, así que no hace falta descargar la foto entera. Escribir el GPS sí reescribe el fichero completo, y en un vídeo grande eso significa subirlo entero.

En WebDAV (Nextcloud…) cada cambio descarga la foto con `gio copy`, la edita en local y la sube entera con un solo PUT. No se escribe con exiftool a través del montaje FUSE porque gvfsd-dav 1.54 deja una conexión HTTP sin liberar por cada escritura (al reabrir el fichero para conservar la fecha) y, hacia la 30.ª, todo el montaje se queda colgado. Si aun así el servidor deja de responder, el guardado falla con un aviso pasado un tiempo límite, en vez de quedarse esperando. Para reiniciar el montaje: `gio mount -u -f URL` y volver a montarlo.

## Qué escribe

- **Fotos** (JPEG, HEIC/HEIF, AVIF, PNG, WebP, TIFF, DNG y RAW: CR2, CR3, NEF, ARW, ORF, RW2, RAF, PEF, SRW): `GPSLatitude/Longitude` con sus `Ref` en EXIF. Si la foto ya tenía GPS en XMP, también lo actualiza.
- **Vídeos** MP4/MOV/M4V/3GP: `Keys:GPSCoordinates`, que es lo que lee Apple, y `UserData:GPSCoordinates` (©xyz, lo que leen Android y Google Fotos).
- Al mover una foto se borra la altitud, que ya no corresponde al sitio nuevo. Quitar la ubicación borra todo el bloque GPS.
- Se conserva la fecha de modificación del fichero, salvo en WebDAV, donde el protocolo no lo permite.
- AVI, MKV, WebM, MTS, GIF…: se muestran con un candado, porque exiftool no sabe escribir GPS en esos formatos.

## Registro de cambios

`~/.local/share/geofotos/cambios.jsonl` guarda una línea por fichero y cambio, con la fecha, la acción, la ruta (y la URI si es remota), la ubicación antes y después y **todas las etiquetas de ubicación previas**. Revertir un lote las restaura tal cual. Los borrados también quedan registrados, pero no se revierten desde la aplicación: se recuperan de la papelera. Si el fichero cambió de sitio después de ese lote, la aplicación avisa antes de pisarlo. Cada reversión queda registrada como un cambio más, así que también se puede deshacer.

Las miniaturas se guardan en caché en `~/.cache/geofotos/`; se puede borrar sin problema.

## Desarrollo

```sh
.venv/bin/python -m pytest -q tests                       # escritura, reversión, vídeos, HEIC, montajes
PYTHONPATH=. .venv/bin/python -m geofotos --no-browser --port 8800
```

El servidor solo escucha en `127.0.0.1`. Pide un token por sesión y rechaza las peticiones con otro `Host`, para que ninguna web pueda usar la API local.

## Bibliotecas incluidas

`static/vendor/` trae [Leaflet](https://leafletjs.com) 1.9.4 (BSD-2-Clause) y [Leaflet.markercluster](https://github.com/Leaflet/Leaflet.markercluster) 1.5.3 (MIT), cada una con su licencia al lado.
