# בדיקת המחשב לפני קליפ ב-Blender. רק קורא נתונים. לא מתקין, לא משנה ולא שולח כלום.
# powershell -NoProfile -ExecutionPolicy Bypass -File check.ps1
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$data = Get-Content (Join-Path $here '..\references\hardware.json') -Raw -Encoding UTF8 | ConvertFrom-Json

function Clean($n) { (($n -replace '\((R|TM)\)|NVIDIA|AMD|Intel', '') -replace '\s+', ' ').Trim().ToLower() }
function Score($name) {
    $n = Clean $name; $best = $null; $len = 0
    foreach ($p in $data.scores.PSObject.Properties) {
        $k = Clean $p.Name
        if ($n.Contains($k) -and ($k.Contains('laptop') -eq $n.Contains('laptop')) -and $k.Length -gt $len) { $best = $p.Value; $len = $k.Length }
    }
    $best
}

$os = Get-CimInstance Win32_OperatingSystem
$cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name.Trim()
$ram = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB)
$laptop = [bool](Get-CimInstance Win32_Battery)
$board = Get-CimInstance Win32_BaseBoard
$free = [math]::Round((Get-PSDrive ($env:USERPROFILE.Substring(0, 1))).Free / 1GB)

# זיכרון הכרטיס: השדה הרגיל של Windows נעצר ב-4GB, לכן קוראים מהרישום
$vram = @{}
Get-ChildItem 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}' | ForEach-Object {
    $q = Get-ItemProperty $_.PSPath
    if ($q.DriverDesc -and $q.'HardwareInformation.qwMemorySize') { $vram[$q.DriverDesc] = [math]::Round($q.'HardwareInformation.qwMemorySize' / 1GB) }
}
$gpus = @(Get-CimInstance Win32_VideoController | Where-Object { $_.PNPDeviceID -like 'PCI*' })

$blender = @()
$blender += Get-ChildItem "$env:ProgramFiles\Blender Foundation\Blender*\blender.exe" | ForEach-Object FullName
$blender += Get-ChildItem "$env:LOCALAPPDATA\blender-song-clip\blender*\blender.exe" | ForEach-Object FullName
$s = "$env:USERPROFILE\scoop\apps\blender\current\blender.exe"; if (Test-Path $s) { $blender += $s }
$w = (Get-Command blender.exe).Source; if ($w -and $w -notmatch 'shims' -and $blender -notcontains $w) { $blender += $w }

$kind = if ($laptop) { 'מחשב נייד' } else { 'מחשב נייח' }
"המחשב: $kind, $($os.Caption), $($os.OSArchitecture)"
"מעבד: $cpu"
"זיכרון: ${ram}GB"
"מקום פנוי בכונן של המשתמש: ${free}GB"
$top = 0; $dedicated = $false
foreach ($g in $gpus) {
    $sc = Score $g.Name; $m = $vram[$g.Name]
    $own = $g.Name -match 'GeForce|Quadro|RTX|Radeon RX|Radeon Pro|Arc\(TM\) [AB]\d|Arc [AB]\d'
    if ($own) { $dedicated = $true }
    if ($own -and $sc -gt $top) { $top = $sc }
    $type = if ($own) { 'כרטיס מסך נפרד' } else { 'גרפיקה מובנית במעבד, לא כרטיס נפרד' }
    "כרטיס מסך: $($g.Name) ($type$(if ($own -and $m) { ", ${m}GB" })$(if ($sc) { ", ציון $sc" })), דרייבר $($g.DriverVersion) מ-$($g.DriverDate.ToString('dd.MM.yyyy'))"
}
if (-not $laptop) { "לוח אם: $($board.Manufacturer) $($board.Product)" }
''
'מה זה אומר:'
if ($os.OSArchitecture -notmatch '64') { '- המחשב לא 64 סיביות. Blender לא יעבוד עליו.' }
if ($ram -lt 8) { '- פחות מ-8GB זיכרון: לא מספיק לסרט כזה.' } elseif ($ram -lt 16) { "- ${ram}GB זיכרון: אפשר, בסצנות קטנות ובלי תוכנות פתוחות ברקע." } else { "- ${ram}GB זיכרון: מספיק." }
if ($free -lt 25) { "- ${free}GB פנויים: מעט. סרט של 3 דקות צריך בערך 15GB בזמן העבודה, או כונן אחר." }
if (-not $dedicated) { '- אין כרטיס מסך נפרד. סגנון מונפש (EEVEE) אפשרי, ברינדור של כמה שעות. סגנון מציאותי (Cycles) ייקח לילה, ולפעמים יותר.' }
elseif ($top -ge 2500) { '- כרטיס מהיר. שני הסגנונות מתאימים.' }
elseif ($top -ge 700) { '- כרטיס טוב. שני הסגנונות מתאימים, והמציאותי ייקח לילה.' }
else { '- כרטיס בסיסי, או כזה שאין לו ציון ברשימה. להתחיל בסגנון המונפש, ולמדוד.' }
if ($laptop) { '- נייד: בזמן הרינדור הוא צריך להיות מחובר לחשמל, פתוח, ועל משטח קשה. אי אפשר להחליף בו כרטיס מסך.' }
foreach ($g in $gpus) { if ($g.DriverDate -and $g.DriverDate -lt (Get-Date).AddMonths(-18)) { "- הדרייבר של $($g.Name) בן יותר משנה וחצי. כדאי לעדכן לפני שמתחילים." } }
''
if ($blender.Count) {
    foreach ($b in $blender) {
        $py = (Get-ChildItem (Join-Path (Split-Path $b) '*\python\bin\python.exe') | Select-Object -First 1).FullName
        "Blender: $b (גרסה $((Get-Item $b).VersionInfo.ProductVersion))"
        "PYTHON=$py"
    }
} else { 'Blender: לא מותקן' }
if (Get-Command winget) { 'winget: יש' } else { 'winget: אין. להתקין מהאתר הרשמי, blender.org' }
if (Get-Command codex) {
    cmd /c 'codex login status >nul 2>nul'
    if ($LASTEXITCODE -eq 0) { 'Codex: מותקן ומחובר' } else { 'Codex: מותקן, לא מחובר' }
} else { 'Codex: לא מותקן (לא חובה)' }
