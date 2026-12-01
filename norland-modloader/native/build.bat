@echo off
setlocal enabledelayedexpansion

set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" (
    echo [ERROR] vswhere.exe not found. Please install Visual Studio 2022 C++ Build Tools.
    exit /b 1
)

for /f "usebackq tokens=*" %%i in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do (
    set "VS_DIR=%%i"
)

if "%VS_DIR%"=="" (
    echo [ERROR] Visual Studio C++ x64 toolset not found.
    exit /b 1
)

call "%VS_DIR%\Common7\Tools\VsDevCmd.bat" -arch=amd64 -host_arch=amd64 >nul
if errorlevel 1 (
    echo [ERROR] Failed to initialize VsDevCmd.bat
    exit /b 1
)

set "ROOT=%~dp0"
set "BIN=%ROOT%bin"
if not exist "%BIN%" mkdir "%BIN%"

echo [1/3] Building version.dll (x64 Proxy + VFS + Plugin Host)...
cl /nologo /std:c++20 /O2 /EHsc /W3 /LD ^
    /I"%ROOT%include" ^
    "%ROOT%src\version_proxy.cpp" ^
    /Fe:"%BIN%\version.dll" ^
    /Fo:"%BIN%\version_proxy.obj" ^
    /link /DEF:"%ROOT%src\version.def" /IMPLIB:"%BIN%\version_proxy.lib"
if errorlevel 1 exit /b 1

echo [2/3] Building example_native_plugin.dll...
cl /nologo /std:c++20 /O2 /EHsc /W3 /LD ^
    /I"%ROOT%include" ^
    "%ROOT%examples\example_native_plugin.cpp" ^
    /Fe:"%BIN%\example_native_plugin.dll" ^
    /Fo:"%BIN%\example_native_plugin.obj"
if errorlevel 1 exit /b 1

echo [3/3] Building test_host.exe...
cl /nologo /std:c++20 /O2 /EHsc /W3 ^
    "%ROOT%tests\test_host.cpp" ^
    version.lib ^
    /Fe:"%BIN%\test_host.exe" ^
    /Fo:"%BIN%\test_host.obj"
if errorlevel 1 exit /b 1

echo [OK] Build succeeded in %BIN%
exit /b 0
