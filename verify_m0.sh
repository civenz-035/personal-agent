#!/usr/bin/env bash
set -euo pipefail

BASE_URL="http://127.0.0.1:8000"

echo "=== Checking /api/health ==="
curl -sS -w "\nHTTP_STATUS:%{http_code}\n" "${BASE_URL}/api/health"

echo ""
echo "=== Checking /docs ==="
DOCS_CODE=$(curl -s -o /dev/null -w "%{http_code}" "${BASE_URL}/docs")
echo "DOCS_HTTP_STATUS:${DOCS_CODE}"




