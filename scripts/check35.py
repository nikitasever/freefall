"""Non-interactive offline self-test. No capture, key access or inference."""
import sys
import struct
from pathlib import Path


def main():
    root=Path(__file__).resolve().parents[1]
    if sys.version_info[:2]!=(3,12) or struct.calcsize("P")!=8 or Path(sys.executable).resolve().parent!=root/"runtime":
        raise RuntimeError("Run check-v35.cmd from the extracted x64 package")
    import tkinter,win32api,win32gui,win32com.client,pythoncom,psutil,comtypes
    import sounddevice,openpyxl,docx,pptx,pypdfium2,playwright.sync_api
    import httpx,websockets,cryptography
    import unified_worker,freefall.live32,freefall.memory33
    from PIL import Image
    from freefall.recovery import protect
    from freefall.providers import get_provider
    for vendor in ("ollama","lmstudio","vllm"):
        get_provider(vendor+":probe")
    with Image.open(root/"assets/orbit34.png") as im:
        im.verify()
    if protect(protect(b"Freefall"),True)!=b"Freefall":
        raise RuntimeError("DPAPI")
    print("Tcl",tkinter.Tcl().eval("info patchlevel"))
    print("PASS - Freefall", (root/"BUILD.txt").read_text().strip(),sys.version)


if __name__=="__main__":
    main()
