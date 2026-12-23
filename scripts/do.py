"""Chama uma ferramenta do servidor em uma linha, para clientes sem o MCP carregado.

uso: python -I do.py act "{steps: ...}" (JSON)     python -I do.py windows
Imagens são gravadas na pasta temporária e o caminho é impresso. No fim, o tempo gasto.
"""
import base64
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server as s


def main(argv):
    if not argv:
        sys.exit(__doc__)
    start = time.perf_counter()
    name = argv[0]
    args = json.loads(argv[1] if len(argv) > 1 else "{}")
    for block in s._call_tool(name, args):
        if block["type"] == "image":
            path = os.path.join(tempfile.gettempdir(), "windows_desktop_shot.jpg")
            with open(path, "wb") as f:
                f.write(base64.b64decode(block["data"]))
            print(path)
        else:
            print(block["text"])
    print(f"[{time.perf_counter() - start:.2f}s]")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(sys.argv[1:])
