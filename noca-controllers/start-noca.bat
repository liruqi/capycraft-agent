@echo off
rem NOCA controllers launcher: sets local TLS/token credentials, then starts the three services.
setlocal
set "PATH=%SystemRoot%\System32;%SystemRoot%;%PATH%"
set "SCRIPT_DIR=%~dp0"

rem If all three ports are already listening, do nothing (re-running used to restart Computer controller).
set "RUNNING=0"
for %%P in (8000 8001 8002) do (
    netstat -an | findstr ":%%P " | findstr LISTENING >nul 2>&1 && set /a RUNNING+=1
)
if %RUNNING%==3 (
    echo NOCA controllers are already running on ports 8000, 8001 and 8002.
    echo To restart them, run stop-noca.bat first.
    exit /b 0
)

set "NOCA_SERVICE_AUTH_TOKEN_FILE=%SCRIPT_DIR%credentials\service-auth-token"
set "NOCA_SERVICE_TLS_CERT_FILE=%SCRIPT_DIR%credentials\server-cert.pem"
set "NOCA_SERVICE_TLS_KEY_FILE=%SCRIPT_DIR%credentials\server-key.pem"
set "NOCA_SERVICE_TLS_CA_FILE=%SCRIPT_DIR%credentials\server-cert.pem"
set "NOCA_SERVICE_AUTH_PUBLIC_DOCS=false"
call "%SCRIPT_DIR%run_executables.bat"
endlocal
