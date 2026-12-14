@echo off
rem ============================================================
rem  instalar_e_rodar.bat - baixa e instala TUDO e abre o menu
rem  - Python 3.12 (python.org) se nao tiver, instalacao por usuario
rem  - dependencias do requirements.txt (hoje: nenhuma, so stdlib)
rem  - adb.exe + DLLs (platform-tools oficial do Google)
rem  Depois mostra o menu: diagnostico / testar 1 / rodar tudo.
rem ============================================================
setlocal EnableExtensions
cd /d "%~dp0"
title Exportar WhatsApp via ADB

rem ---------- 1) Python ----------
set "PY="
where py >nul 2>&1 && set "PY=py"
if not defined PY if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
if not defined PY (
    echo Python nao encontrado. Baixando o instalador oficial...
    curl -L --fail -o "%TEMP%\python-3.12.8-amd64.exe" https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe
    if errorlevel 1 goto :erro_download
    echo Instalando o Python so para o seu usuario, sem pedir admin...
    "%TEMP%\python-3.12.8-amd64.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_launcher=1
    if errorlevel 1 goto :erro_instalar
    set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
)
if not exist "%PY%" if not "%PY%"=="py" goto :erro_instalar
echo Python OK:
"%PY%" --version

rem ---------- 2) Dependencias ----------
echo Instalando dependencias do requirements.txt...
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto :erro_pip

rem ---------- 3) ADB ----------
if not exist "platform-tools\adb.exe" (
    echo ADB nao encontrado. Baixando o platform-tools oficial...
    call baixar_adb.bat /nopause
)
if not exist "platform-tools\adb.exe" goto :erro_adb
echo ADB OK. Aparelhos conectados:
platform-tools\adb.exe devices
echo Se a lista estiver vazia ou "unauthorized": conecte o cabo,
echo desbloqueie a tela e aceite "Permitir depuracao USB" no celular.
echo.

rem ---------- 4) Menu ----------
echo [1] Diagnostico - so olha a tela, nao exporta nada
echo [2] Testar com 1 conversa
echo [3] Rodar tudo - 05/05/2026 a 14/12/2026, incluindo arquivadas
echo [0] Sair
set /p "OPCAO=Escolha: "
if "%OPCAO%"=="1" "%PY%" exportar_whatsapp.py --diagnostico
if "%OPCAO%"=="2" "%PY%" exportar_whatsapp.py --limite 1
if "%OPCAO%"=="3" "%PY%" exportar_whatsapp.py --inicio 05/05/2026 --fim 14/12/2026 --incluir-arquivadas
echo.
echo Relatorio em: %~dp0exportacao-whatsapp\relatorio_candidatas.md
pause
exit /b 0

:erro_download
echo ERRO: nao consegui baixar o Python. Confira a internet e rode de novo.
pause
exit /b 1

:erro_instalar
echo ERRO: o Python nao instalou. Instale de python.org marcando
echo "Add python.exe to PATH" e rode este .bat de novo.
pause
exit /b 1

:erro_pip
echo ERRO: pip falhou ao instalar o requirements.txt.
pause
exit /b 1

:erro_adb
echo ERRO: adb.exe nao apareceu em platform-tools. Rode baixar_adb.bat
echo na mao para ver o erro, ou confira a internet.
pause
exit /b 1
