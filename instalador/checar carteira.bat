@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "GEOAGRO_MAPBIOMAS=%USERPROFILE%\Downloads\GeoAgro_mapbiomas"
set "GEOAGRO_CACHE_CAR=%~dp0cache_car"
set "PYTHONPATH=%~dp0app"
for /f "delims=" %%i in ('powershell -NoProfile -Command "[Environment]::GetFolderPath('Desktop')"') do set "MESA=%%i"
rem dia 1 a 7 do mes: atualiza as copias do CAR e do PRODES da regiao
for /f %%i in ('powershell -NoProfile -Command "(Get-Date).Day"') do set DIA=%%i
if %DIA% LEQ 7 venv\Scripts\python.exe -m geoagro.copias >> "%~dp0copias_log.txt" 2>&1
venv\Scripts\python.exe -m geoagro.monitor --aviso "%MESA%\GeoAgro - AVISO carteira.txt" > "%~dp0carteira_log.txt" 2>&1
