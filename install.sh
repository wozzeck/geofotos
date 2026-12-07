#!/bin/sh
# Instala GeoFotos para el usuario actual: entorno Python, orden «geofotos» y entrada en el menú.
set -e
DIR=$(cd "$(dirname "$0")" && pwd)
command -v exiftool >/dev/null || { echo "Falta exiftool: sudo apt install libimage-exiftool-perl"; exit 1; }
command -v ffmpeg >/dev/null || echo "Aviso: sin ffmpeg no habrá miniaturas de vídeo (sudo apt install ffmpeg)"
command -v gio >/dev/null || echo "Aviso: sin gio (GVFS) no se pueden conectar carpetas remotas desde la aplicación"
[ -x "$DIR/.venv/bin/python" ] || python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q --upgrade pip
"$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"

mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/scalable/apps"
cat > "$HOME/.local/bin/geofotos" <<EOS
#!/bin/sh
PYTHONPATH="$DIR" exec "$DIR/.venv/bin/python" -m geofotos "\$@"
EOS
chmod +x "$HOME/.local/bin/geofotos"
cp "$DIR/static/icon.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/geofotos.svg"
cat > "$HOME/.local/share/applications/geofotos.desktop" <<EOS
[Desktop Entry]
Type=Application
Name=GeoFotos
GenericName=Ubicación de fotos
Comment=Poner, mover y quitar la ubicación de fotos y vídeos sobre un mapa
Exec=$HOME/.local/bin/geofotos
Icon=geofotos
Terminal=false
Categories=Graphics;Photography;
StartupWMClass=GeoFotos
EOS
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
echo "Instalado. Ábrelo desde el menú (GeoFotos) o con la orden: geofotos"
