@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem o codigo fica em "app" (programa instalado) ou na pasta de cima (projeto baixado do GitHub)
set "APP=%~dp0app"
if not exist "%APP%\geoagro" set "APP=%~dp0.."
if exist "%USERPROFILE%\Downloads\GeoAgro_mapbiomas" set "GEOAGRO_MAPBIOMAS=%USERPROFILE%\Downloads\GeoAgro_mapbiomas"
if exist "%~dp0app\geoagro" set "GEOAGRO_CACHE_CAR=%~dp0cache_car"
set "PYTHONPATH=%APP%"
start "" /min cmd /c "timeout /t 4 /nobreak >nul & start http://localhost:8000"
echo Ficha Rural aberta em http://localhost:8000 . Deixe esta janela aberta (pode minimizar). Feche para desligar.
:ligar
venv\Scripts\python.exe -m geoagro.web --porta 8000 --pasta "%~dp0fichas" 2>> "%~dp0erros_geoagro.txt"
if %errorlevel% neq 0 (
  echo %date% %time% o programa parou com erro %errorlevel%, ligando de novo>> "%~dp0erros_geoagro.txt"
  echo O programa parou. Ligando de novo em 3 segundos...
  timeout /t 3 /nobreak >nul
  goto ligar
)
