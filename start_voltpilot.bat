@echo off
cd /d "%~dp0"
echo Starting VoltPilot Workbench on http://localhost:8503 ...
".venv\Scripts\python.exe" -m streamlit run app\streamlit_app.py --server.port 8503 --server.fileWatcherType none --browser.gatherUsageStats false
pause
