$iniPath = 'FaceAttend_Local_Package\bundled\php-8.2\php.ini'
$lines = [System.IO.File]::ReadAllLines($iniPath)
$newLines = @()
foreach ($line in $lines) {
    $l = $line
    if ($l -eq ';extension_dir = "ext"') { $l = 'extension_dir = "ext"' }
    if ($l -eq ';extension=curl') { $l = 'extension=curl' }
    if ($l -eq ';extension=fileinfo') { $l = 'extension=fileinfo' }
    if ($l -eq ';extension=mbstring') { $l = 'extension=mbstring' }
    if ($l -eq ';extension=openssl') { $l = 'extension=openssl' }
    if ($l -eq ';extension=pdo_sqlite') { $l = 'extension=pdo_sqlite' }
    if ($l -eq ';extension=sqlite3') { $l = 'extension=sqlite3' }
    if ($l -eq ';extension=pdo_mysql') { $l = 'extension=pdo_mysql' }
    if ($l -eq ';extension=mysqli') { $l = 'extension=mysqli' }
    $newLines += $l
}
[System.IO.File]::WriteAllLines($iniPath, $newLines)
Write-Host "php.ini updated successfully"
