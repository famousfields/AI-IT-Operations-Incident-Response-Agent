@echo off
rem Starts the backend and the dashboard in two windows. Pending database migrations run first.
start "Backend" /d "%~dp0backend" cmd /k ".venv\Scripts\python -m alembic upgrade head && .venv\Scripts\python -m uvicorn app.main:app --reload"
start "Frontend" /d "%~dp0frontend" cmd /k node node_modules/vite/bin/vite.js
