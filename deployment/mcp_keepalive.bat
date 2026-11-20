@echo off
rem MCP keepalive (AT-06 mitigation): restart server.py 5s after exit
:loop
cd /d D:\htn-agent\mcp_server
"D:\ANACONDA\python.exe" server.py
echo [keepalive] server exited, restart in 5s
ping -n 6 127.0.0.1 >nul
goto loop
