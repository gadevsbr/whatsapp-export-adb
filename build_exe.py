#!/usr/bin/env python3
"""
Monta o whatsapp-export-adb.exe (Windows x64), um arquivo só com tudo
embutido: Python portátil + exportar_whatsapp.py + adb.exe e suas DLLs.

Como funciona: compila exe/launcher.c com o mingw-w64 e anexa ao final do
executável um ZIP sem compressão (STORED) com o payload. Na primeira
execução o launcher extrai para %LOCALAPPDATA%\\whatsapp-export-adb\\app.

Pré-requisitos da máquina de build (Linux ou Windows):
  - gcc do mingw-w64 (x86_64-w64-mingw32-gcc) ou variável MINGW_CC
  - internet, para baixar o Python embutível e o platform-tools oficiais

Uso:  python3 build_exe.py [--saida whatsapp-export-adb.exe]
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
CACHE = RAIZ / "build-cache"
PYTHON_VERSAO = "3.12.8"
URL_PYTHON = (f"https://www.python.org/ftp/python/{PYTHON_VERSAO}/"
              f"python-{PYTHON_VERSAO}-embed-amd64.zip")
URL_PLATFORM_TOOLS = ("https://dl.google.com/android/repository/"
                      "platform-tools-latest-windows.zip")


def baixar(url: str, destino: Path) -> Path:
    if destino.exists() and destino.stat().st_size > 0:
        print(f"cache: {destino.name}")
        return destino
    print(f"baixando {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "build-exe"})
    with urllib.request.urlopen(req) as resp, destino.open("wb") as f:
        shutil.copyfileobj(resp, f)
    return destino


def montar_payload(payload_zip: Path) -> None:
    python_zip = baixar(URL_PYTHON, CACHE / f"python-{PYTHON_VERSAO}-embed.zip")
    tools_zip = baixar(URL_PLATFORM_TOOLS, CACHE / "platform-tools.zip")

    with zipfile.ZipFile(payload_zip, "w", zipfile.ZIP_STORED) as payload:
        # Python portátil (python.exe, DLLs, stdlib zipada, .pyd)
        with zipfile.ZipFile(python_zip) as z:
            for nome in z.namelist():
                if nome.endswith("/"):
                    continue
                payload.writestr(f"python/{nome}", z.read(nome))
        # ADB oficial + as duas DLLs obrigatórias
        with zipfile.ZipFile(tools_zip) as z:
            for arquivo in ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll",
                            "NOTICE.txt"):
                origem = f"platform-tools/{arquivo}"
                if origem in z.namelist():
                    payload.writestr(origem, z.read(origem))
        # o script
        payload.write(RAIZ / "exportar_whatsapp.py",
                      "app/exportar_whatsapp.py")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--saida", type=Path,
                   default=RAIZ / "whatsapp-export-adb.exe")
    args = p.parse_args()

    mingw = os.environ.get("MINGW_CC") or shutil.which("x86_64-w64-mingw32-gcc")
    zig = shutil.which("zig")
    if mingw:
        comando_cc = [mingw]
    elif zig:
        comando_cc = [zig, "cc", "-target", "x86_64-windows-gnu"]
    else:
        print("Compilador Windows não encontrado: instale o mingw-w64 "
              "(apt install gcc-mingw-w64-x86-64) ou o Zig (ziglang.org).",
              file=sys.stderr)
        return 1

    CACHE.mkdir(exist_ok=True)
    payload_zip = CACHE / "payload.zip"
    montar_payload(payload_zip)
    print(f"payload: {payload_zip.stat().st_size / 1e6:.1f} MB")

    launcher = CACHE / "launcher.exe"
    subprocess.run(
        comando_cc + ["-O2", "-municode", "-static", "-o", str(launcher),
         str(RAIZ / "exe" / "launcher.c"), "-lshell32", "-lole32"],
        check=True)

    with args.saida.open("wb") as out:
        out.write(launcher.read_bytes())
        out.write(payload_zip.read_bytes())

    sha = hashlib.sha256(args.saida.read_bytes()).hexdigest()
    print(f"{args.saida}  {args.saida.stat().st_size / 1e6:.1f} MB")
    print(f"sha256: {sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
