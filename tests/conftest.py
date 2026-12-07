import os
import tempfile

# Las pruebas no tocan el registro ni la caché reales del usuario.
_tmp = tempfile.mkdtemp(prefix="geofotos-test-")
os.environ["XDG_DATA_HOME"] = os.path.join(_tmp, "data")
os.environ["XDG_CACHE_HOME"] = os.path.join(_tmp, "cache")
