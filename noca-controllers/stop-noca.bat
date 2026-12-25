@echo off
rem Stop the three NOCA controller processes started by start-noca.bat.
for %%N in (computer_controller.exe browser_controller.exe terminal_controller.exe) do (
    taskkill /IM %%N /T /F >nul 2>&1
)
echo NOCA controllers stopped.
