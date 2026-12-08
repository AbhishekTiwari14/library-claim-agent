param(
    [int]$Port = 8000,
    [string]$TesseractPath = $env:TESSERACT_CMD
)

$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    if (-not $TesseractPath) {
        $portable = Join-Path $PSScriptRoot 'data\ocr-tools\portable\tesseract.exe'
        if (Test-Path -LiteralPath $portable -PathType Leaf) {
            $TesseractPath = $portable
        }
    }
    if ($TesseractPath) {
        $env:TESSERACT_CMD = (Get-Command -Name $TesseractPath -CommandType Application).Source
    }
    if (Test-Path -LiteralPath '.env' -PathType Leaf) {
        foreach ($line in Get-Content -LiteralPath '.env') {
            if ($line -match '^\s*(GOOGLE_API_KEY|GEMINI_API_KEY|GEMINI_LIVE_MODEL|GEMINI_LIVE_LANGUAGE|GEMINI_VISION_MODEL|GEMINI_VISION_FALLBACK_MODEL|GEMINI_VISION_FALLBACK_MODELS|GEMINI_VISION_ENABLED|GEMINI_VISION_MAX_FRAMES|GEMINI_VISION_CONCURRENCY|GEMINI_VISION_RPM|GEMINI_VISION_REQUEST_TIMEOUT_S|GEMINI_VISION_DEADLINE_S|GEMINI_VISION_READINESS_TTL_S|PRICING_DEADLINE_S|PRICING_PER_ITEM_TIMEOUT_S|PRICING_CONCURRENCY|PRICING_HOST_MIN_INTERVAL_S)\s*=\s*(.*)$') {
                $name = $Matches[1]
                if (-not [Environment]::GetEnvironmentVariable($name)) {
                    [Environment]::SetEnvironmentVariable($name, $Matches[2].Trim().Trim([char]34, [char]39))
                }
            }
        }
    }
    & .\.venv\Scripts\python.exe -m uvicorn claim_agent.api:create_app --factory --host 127.0.0.1 --port $Port
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
