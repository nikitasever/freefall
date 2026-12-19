import hashlib
from urllib.request import urlopen
from freefall.studio19 import MODEL,DIGEST

with urlopen("https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx",timeout=120) as response:
    data=response.read(5000000)
if hashlib.sha256(data).hexdigest()!=DIGEST:
    raise ValueError("Model checksum failed")
MODEL.parent.mkdir(exist_ok=True)
MODEL.write_bytes(data)
