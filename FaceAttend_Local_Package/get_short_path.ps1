$longPath = 'C:\Users\user\Documents\MY WEBSITES\AI Face Recognition Time & Attendance System\FaceAttend_Local_Package\'
$code = @'
using System;
using System.Text;
using System.Runtime.InteropServices;
public class Win32 {
    [DllImport("kernel32.dll", CharSet = CharSet.Auto, SetLastError = true)]
    public static extern int GetShortPathName(string longPath, StringBuilder shortPath, int bufSize);
}
'@
Add-Type -TypeDefinition $code
$sb = New-Object System.Text.StringBuilder 512
[Win32]::GetShortPathName($longPath, $sb, 512) | Out-Null
Write-Host "Short path: $($sb.ToString())"
