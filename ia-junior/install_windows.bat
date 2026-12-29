@echo off
title Installation IA Junior
echo === Installation de IA Junior (Windows) ===
where python >nul 2>&1 || (
  echo Python 3 est requis : https://www.python.org/downloads/
  pause
  exit /b 1
)
python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python setup_model.py
echo Lancement d'IA Junior...
python ia_junior.py
pause
