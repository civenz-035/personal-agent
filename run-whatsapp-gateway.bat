@echo off
echo Installing WhatsApp Gateway dependencies...
cd whatsapp-gateway
call npm install
if %errorlevel% neq 0 (
    echo Failed to install dependencies
    exit /b 1
)

echo.
echo Starting WhatsApp Gateway...
echo.
call npm run dev
