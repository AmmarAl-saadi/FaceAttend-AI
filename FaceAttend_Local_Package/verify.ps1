$base = (Get-Item "FaceAttend_Local_Package").FullName
$vbs = (Resolve-Path "FaceAttend_Local_Package\launcher.vbs").Path

Start-Process wscript.exe -ArgumentList "`"$vbs`"" -WorkingDirectory $base -WindowStyle Hidden
Start-Sleep -Seconds 6

$p8000 = netstat -ano | Select-String ':8000.*LISTENING'
$p8765 = netstat -ano | Select-String ':8765.*LISTENING'

Write-Host "Port 8000: $p8000"
Write-Host "Port 8765: $p8765"

if ($p8000) {
    try {
        $res = Invoke-WebRequest -Uri "http://127.0.0.1:8000/login" -UseBasicParsing -TimeoutSec 5
        Write-Host "HTTP Response Code: $($res.StatusCode)"
    } catch {
        Write-Host "HTTP Error: $_"
    }
}
