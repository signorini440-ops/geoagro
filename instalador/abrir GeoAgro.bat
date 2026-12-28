@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "GEOAGRO_MAPBIOMAS=%USERPROFILE%\Downloads\GeoAgro_mapbiomas"
set "GEOAGRO_CACHE_CAR=%~dp0cache_car"
set "PYTHONPATH=%~dp0app"
start "" /min cmd /c "timeout /t 4 /nobreak >nul & start http://localhost:8000"
echo GeoAgro aberta em http://localhost:8000 . Deixe esta janela aberta (pode minimizar). Feche para desligar.
:ligar
venv\Scripts\python.exe -m geoagro.web --porta 8000 --pasta "%~dp0fichas" 2>> "%~dp0erros_geoagro.txt"
if errorlevel 1 (
  echo %date% %time% o programa parou com erro %errorlevel%, ligando de novo>> "%~dp0erros_geoagro.txt"
  echo O programa parou. Ligando de novo em 3 segundos...
  timeout /t 3 /nobreak >nul
  goto ligar
)
