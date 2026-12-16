# live_tail.ps1 — Real-time filtered log viewer for FaceAttend AI
# Called by LIVE_TERMINAL.bat with the log file path as first argument

param([string]$LogFile)

if (-not $LogFile) {
    $LogFile = Join-Path $PSScriptRoot "agent\logs\recognition.log"
}

# Noise patterns to filter out (FFmpeg/H264/RTSP C-level stderr spam)
$noisePattern = '\[h264|\[hevc|\[avc|\[rtsp|\[tcp|\[udp|\[mjpeg|\[mp4|' +
                'error while decoding MB|bytestream|concealing|out of range|' +
                'CABAC_MAX_BIN|cu_qp_delta|Could not find ref|' +
                '\[swscale|\[mov|\[mp4'

# Wait until the file exists
while (-not (Test-Path $LogFile)) {
    Write-Host "  [WAITING] Log not ready yet..." -ForegroundColor DarkYellow
    Start-Sleep -Seconds 2
}

Write-Host "  [LIVE] Streaming from: $LogFile" -ForegroundColor Cyan
Write-Host ""

# Stream and filter
Get-Content -Path $LogFile -Wait -Tail 30 -Encoding UTF8 | ForEach-Object {
    if ($_ -notmatch $noisePattern) {
        # Color code by log level
        if ($_ -match 'ERROR|CRITICAL') {
            Write-Host $_ -ForegroundColor Red
        } elseif ($_ -match 'WARNING|WARN') {
            Write-Host $_ -ForegroundColor Yellow
        } elseif ($_ -match 'UNKNOWN FACE|UNKNOWN') {
            Write-Host $_ -ForegroundColor Magenta
        } elseif ($_ -match 'check_in|CHECK.IN|Check-In') {
            Write-Host $_ -ForegroundColor Green
        } elseif ($_ -match 'check_out|CHECK.OUT|Check-Out') {
            Write-Host $_ -ForegroundColor Cyan
        } elseif ($_ -match 'COOLDOWN') {
            Write-Host $_ -ForegroundColor DarkGray
        } else {
            Write-Host $_ -ForegroundColor White
        }
    }
}
