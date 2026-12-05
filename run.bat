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

:: 1. Ensure backend virtual environment and dependencies
if not exist "%BACKEND_DIR%\venv\Scripts\python.exe" (
    echo Creating Python virtual environment in backend\venv...
    python -m venv "%BACKEND_DIR%\venv"
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
    echo Installing backend dependencies...
    "%BACKEND_DIR%\venv\Scripts\pip.exe" install -r "%BACKEND_DIR%\requirements.txt"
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
start "VidyaSetu - Backend" /D "%BACKEND_DIR%" cmd /k "call venv\Scripts\activate.bat && uvicorn app.main:app --reload --host 127.0.0.1 --port 8000"

:: 4. Start Frontend
echo Starting Frontend Server (Vite on port 5173)...
start "VidyaSetu - Frontend" /D "%FRONTEND_DIR%" cmd /k "npm run dev"

:: 3. Wait briefly and open default browser
echo.
echo Waiting for servers to initialize...
ping 127.0.0.1 -n 4 >nul

echo Opening Frontend and Swagger API Docs in default browser...
start http://localhost:5173
start http://localhost:8000/docs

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
