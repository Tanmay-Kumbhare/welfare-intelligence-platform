@echo off
setlocal

:: Determine project root directory
set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"

if exist "%ROOT_DIR%\backend" (
    set "PROJECT_DIR=%ROOT_DIR%"
) else if exist "%ROOT_DIR%\welfare-intelligence-platform\backend" (
    set "PROJECT_DIR=%ROOT_DIR%\welfare-intelligence-platform"
) else (
    echo [ERROR] Project directories not found.
    pause
    exit /b 1
)

set "BACKEND_DIR=%PROJECT_DIR%\backend"
set "FRONTEND_DIR=%PROJECT_DIR%\frontend"

echo ==============================================================================
echo                 Starting Welfare Intelligence Platform
echo ==============================================================================
echo.

:: Ensure Docker containers (PostgreSQL and Redis) are running
echo Ensuring database and cache services are running...
docker compose up -d db redis >nul 2>&1

:: 0. Ensure backend .env exists
if not exist "%BACKEND_DIR%\.env" (
    if exist "%BACKEND_DIR%\.env.example" (
        echo [INFO] Creating backend\.env from .env.example...
        copy /Y "%BACKEND_DIR%\.env.example" "%BACKEND_DIR%\.env" >nul
        echo [WARN] Please verify DATABASE_URL and other secrets in backend\.env if needed.
    ) else (
        echo [ERROR] backend\.env is missing and no .env.example was found.
        pause
        exit /b 1
    )
)

:: 1. Ensure backend virtual environment and dependencies (supports venv or .venv)
set "BACKEND_VENV=%BACKEND_DIR%\venv"
if not exist "%BACKEND_VENV%\Scripts\python.exe" (
    if exist "%BACKEND_DIR%\.venv\Scripts\python.exe" (
        set "BACKEND_VENV=%BACKEND_DIR%\.venv"
    )
)
if not exist "%BACKEND_VENV%\Scripts\python.exe" (
    echo Creating Python virtual environment in backend\venv...
    python -m venv "%BACKEND_VENV%"
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
    echo Installing backend dependencies...
    "%BACKEND_VENV%\Scripts\pip.exe" install -r "%BACKEND_DIR%\requirements.txt"
    if errorlevel 1 (
        echo [ERROR] Failed to install backend dependencies.
        pause
        exit /b 1
    )
)

:: 2. Ensure frontend dependencies
if not exist "%FRONTEND_DIR%\node_modules" (
    echo Installing frontend dependencies...
    pushd "%FRONTEND_DIR%"
    call npm install
    if errorlevel 1 (
        popd
        echo [ERROR] Failed to install frontend dependencies.
        pause
        exit /b 1
    )
    popd
)

:: 3. Start Backend using virtual environment
echo Starting Backend Server (FastAPI / Uvicorn on port 8000)...
start "VidyaSetu - Backend" /D "%BACKEND_DIR%" cmd /k "call "%BACKEND_VENV%\Scripts\activate.bat" && python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"

:: 4. Start Frontend
echo Starting Frontend Server (Vite on port 5173)...
start "VidyaSetu - Frontend" /D "%FRONTEND_DIR%" cmd /k "npm run dev"

:: 5. Wait for backend port 8000 to be ready, then open Frontend
echo.
echo Waiting for backend server to initialize...
set /a WAIT_COUNT=0
:wait_backend
powershell -NoProfile -Command "if ((New-Object System.Net.Sockets.TcpClient).ConnectAsync('127.0.0.1', 8000).Wait(500)) { exit 0 } else { exit 1 }" >nul 2>&1
if %errorlevel%==0 goto backend_ready
set /a WAIT_COUNT+=1
if %WAIT_COUNT% geq 20 goto backend_ready
ping 127.0.0.1 -n 2 >nul
goto wait_backend

:backend_ready
echo Opening Frontend in default browser...
start http://localhost:5173

echo.
echo ==============================================================================
echo Application launched!
echo - Frontend UI: http://localhost:5173
echo - Backend API: http://localhost:8000
echo - API Docs:    http://localhost:8000/docs
echo.
echo Backend and frontend are running in separate terminal windows.
echo Use stop.bat to stop both services.
echo ==============================================================================
