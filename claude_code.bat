@echo off
cd /d "%~dp0"
where claude >nul 2>nul || (echo Claude Code is not installed. In PowerShell run:  irm https://claude.ai/install.ps1 ^| iex & pause & exit /b 1)
claude
