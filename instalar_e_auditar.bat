@echo off
rem ============================================================
rem  instalar_e_auditar.bat - solucao principal, sem automatizar tela
rem  Baixa/instala o Python se faltar, instala o requirements.txt
rem  e roda a auditoria do backup criptografado do WhatsApp.
rem  Antes: copie o msgstore.db.crypt15 do celular para esta pasta
rem  ou para Downloads, e tenha a chave de 64 caracteres em maos.
rem ============================================================
setlocal EnableExtensions
cd /d "%~dp0"
title Auditoria de reservas sem voucher - backup WhatsApp

set "PY="
where py >nul 2>&1 && set "PY=py"
if not defined PY if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
if not defined PY (
    echo Python nao encontrado. Baixando o instalador oficial...
    curl -L --fail -o "%TEMP%\python-3.12.8-amd64.exe" https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe
    if errorlevel 1 goto :erro
    echo Instalando o Python so para o seu usuario, sem pedir admin...
    "%TEMP%\python-3.12.8-amd64.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_launcher=1
    if errorlevel 1 goto :erro
    set "PY=%LocalAppData%\Programs\Python\Python312\python.exe"
)
echo Python OK:
"%PY%" --version
echo Instalando dependencias do requirements.txt...
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto :erro
echo.
"%PY%" auditar_backup.py --inicio 05/05/2026 --fim 14/12/2026
if errorlevel 1 goto :erro
echo.
start "" "%~dp0auditoria-backup"
pause
exit /b 0

:erro
echo.
echo Algo falhou acima. Se foi a chave ou o arquivo do backup,
echo confira e rode o .bat de novo.
pause
exit /b 1
