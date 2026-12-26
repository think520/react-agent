@echo off
setlocal
set "VENV_PY=%~dp0..\.venv\Scripts\python.exe"
if exist "%VENV_PY%" (
  "%VENV_PY%" "%~dp0hook_context_guard.py"
) else (
  python "%~dp0hook_context_guard.py"
)
