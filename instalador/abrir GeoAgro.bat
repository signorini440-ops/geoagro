@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "GEOAGRO_MAPBIOMAS=%USERPROFILE%\Downloads\GeoAgro_mapbiomas"
set "GEOAGRO_CACHE_CAR=%~dp0cache_car"
set "PYTHONPATH=%~dp0app"
start "" /min cmd /c "timeout /t 4 /nobreak >nul & start "" http://localhost:8000"
echo GeoAgro aberta em http://localhost:8000 . Feche esta janela para desligar.
venv\Scripts\python.exe -m geoagro.web --porta 8000 --pasta "%~dp0fichas"
pause
