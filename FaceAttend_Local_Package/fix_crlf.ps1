$files = @(
    'FaceAttend_Local_Package\INSTALL.bat',
    'FaceAttend_Local_Package\START.bat',
    'FaceAttend_Local_Package\STOP.bat',
    'FaceAttend_Local_Package\UNINSTALL.bat',
    'FaceAttend_Local_Package\DEBUG_INSTALL.bat'
)
foreach ($file in $files) {
    if (Test-Path $file) {
        $content = [System.IO.File]::ReadAllText($file)
        # Replace bare LF with CRLF (avoid double-converting existing CRLF)
        $crlf = $content -replace "(?<!\r)\n", "`r`n"
        [System.IO.File]::WriteAllText($file, $crlf, [System.Text.Encoding]::ASCII)
        $bytes = [System.IO.File]::ReadAllBytes($file)
        $hasCR = $bytes -contains [byte]13
        Write-Host "Fixed $file - Has CRLF: $hasCR"
    } else {
        Write-Host "SKIPPED (not found): $file"
    }
}
Write-Host "All .bat files converted to CRLF successfully."
