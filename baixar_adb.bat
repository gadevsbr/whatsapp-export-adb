@echo off
rem Baixa o adb oficial do Google (com as 2 DLLs que ele exige no Windows)
rem e deixa os 3 arquivos em platform-tools\ aqui na pasta do projeto.
rem Nao precisa instalar nada nem mexer no PATH.
setlocal
cd /d "%~dp0"
echo Baixando o platform-tools oficial do Google...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $zip=Join-Path $env:TEMP 'platform-tools.zip'; Invoke-WebRequest 'https://dl.google.com/android/repository/platform-tools-latest-windows.zip' -OutFile $zip; $tmp=Join-Path $env:TEMP 'platform-tools-extraido'; if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }; Expand-Archive $zip $tmp -Force; New-Item -ItemType Directory -Force 'platform-tools' | Out-Null; Copy-Item \"$tmp\platform-tools\adb.exe\",\"$tmp\platform-tools\AdbWinApi.dll\",\"$tmp\platform-tools\AdbWinUsbApi.dll\" 'platform-tools\' -Force; Remove-Item $zip,$tmp -Recurse -Force"
if errorlevel 1 (
  echo.
  echo Falhou o download. Confira a internet e tente de novo.
  pause
  exit /b 1
)
echo.
platform-tools\adb.exe version
echo.
echo Pronto. Conecte o celular com depuracao USB e rode:
echo   platform-tools\adb.exe devices
echo   py exportar_whatsapp.py --diagnostico
if /i not "%~1"=="/nopause" pause
