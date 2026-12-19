@echo off
rem Double-click to fetch the newest lists and open the dashboard.
cd /d "%~dp0"
git pull --ff-only || pause
start "" "docs\index.html"
