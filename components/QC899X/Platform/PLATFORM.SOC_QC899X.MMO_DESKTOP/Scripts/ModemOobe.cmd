@echo off

REM MBB
call :updateDeviceIfNoDriver \Windows\OEM\Drivers\qcmbb.wp8994.inf QCMS\QCOM0EA0

\Windows\OEM\devcon.exe status @QCMS\QCOM0EA0\*1 | findstr "43" > nul
if %errorlevel%==0 (
    \Windows\OEM\devcon.exe remove @QCMS\QCOM0EA0\*1
    \Windows\OEM\devcon.exe dp_add \Windows\OEM\Drivers\qcmbbnull.inf
    \Windows\OEM\devcon.exe rescan
)

\Windows\OEM\devcon.exe status @QCMS\QCOM0EA0\*0 | findstr "43" > nul
if %errorlevel%==0 (
    \Windows\OEM\devcon.exe remove @QCMS\QCOM0EA0\*0
    \Windows\OEM\devcon.exe dp_add \Windows\OEM\Drivers\qcmbbnull.inf
    \Windows\OEM\devcon.exe rescan
)

REM HID message brokers
call :installRootDeviceOnce hidmessagebroker_g1.inf Root\HidMessageBroker_G1
call :installRootDeviceOnce hidmessagebroker_g2.inf Root\HidMessageBroker_G2
call :installRootDeviceOnce hidmessagebroker_g3.inf Root\HidMessageBroker_G3
call :installRootDeviceOnce hidmessagebroker_g4.inf Root\HidMessageBroker_G4

goto :eof

REM 
REM Arguments:
REM 
REM 1: Driver Inf filename in driver store's file repository
REM 2: Root device hardware id
REM 
:installRootDeviceOnce
for /f "delims=" %%f in ('dir /b /s \Windows\System32\DriverStore\FileRepository\%1') do call :installRootDeviceIfMissing "%%f" %2
goto :eof

:installRootDeviceIfMissing
\Windows\OEM\devcon.exe hwids "%2" | findstr /I /C:"%~n1" > nul
if "%ERRORLEVEL%"=="0" goto :eof
\Windows\OEM\devcon.exe install %1 %2
goto :eof

REM 
REM Arguments:
REM 
REM 1: Driver Inf filename in driver store's file repository
REM 2: Driver Inf hardware id
REM 3: Root driver hardware id
REM 
:installRootDevice 
for /f "delims=*" %%f in ('dir /b /s \Windows\System32\DriverStore\FileRepository\%1') do \Windows\OEM\devcon.exe install %%f %3
\Windows\OEM\devcon.exe sethwid @%3 := +%2
for /f "delims=*" %%f in ('dir /b /s \Windows\System32\DriverStore\FileRepository\%1') do \Windows\OEM\devcon.exe update %%f %3
goto :eof

REM 
REM Arguments:
REM 
REM 1: Driver Inf filename
REM 2: Driver Inf hardware id
REM 
:updateDeviceIfNoDriver
\Windows\OEM\devcon.exe status "%2" | findstr /E "Driver is running."
if "%ERRORLEVEL%"=="0" goto :eof
\Windows\OEM\devcon.exe update %1 %2
goto :eof