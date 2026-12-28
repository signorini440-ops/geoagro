@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem o codigo fica em "app" (programa instalado) ou na pasta de cima (projeto baixado do GitHub)
set "APP=%~dp0app"
if not exist "%APP%\geoagro" set "APP=%~dp0.."
echo Instalando a Ficha Rural (pode levar alguns minutos)...
where py >nul 2>nul
if errorlevel 1 (
  echo Python nao encontrado. Instalando o Python...
  winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
  set "PATH=%LOCALAPPDATA%\Programs\Python\Launcher;%PATH%"
)
if not exist venv py -3 -m venv venv
call venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r "%APP%\requirements.txt"
if errorlevel 1 (
  echo.
  echo Algo deu errado na instalacao. Veja a mensagem acima.
  pause
  exit /b 1
)
echo.
echo Pronto! Para usar, de dois cliques em "abrir Ficha Rural.bat".
pause
