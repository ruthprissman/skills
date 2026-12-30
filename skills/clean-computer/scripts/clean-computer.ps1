# clean-computer.ps1 - what slows this Windows PC and what fills its disk, for people who work with Claude Code.
#
#   (no switches)              report memory. Closes nothing.
#   -Disk                      report disk. Deletes nothing.
#   -Close key1,key2           close ONLY the items with these keys, taken from the memory report.
#   -Show key                  open one temp folder in File Explorer, to look inside. Changes nothing.
#   -DeleteTemp key1,key2      delete ONLY these old Claude temp folders, taken from the disk report.
#                              The key of group A stands for exactly the folders that were counted in that report.
#
# Before closing or deleting, every rule is checked again. An item that no longer passes is skipped.
# Never closes: conversations in use, this conversation, the Claude app, VS Code, your own browser, Docker.
# Never deletes: anything outside %LOCALAPPDATA%\Temp\claude. Never sends anything anywhere, and writes no files.
param(
  [switch]$Disk,
  [string[]]$Close,
  [string[]]$DeleteTemp,
  [string]$Show,
  [int]$IdleHours = 12,
  [int]$Days = 7
)
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
if ($IdleHours -lt 3) { $IdleHours = 3 }
if ($Days -lt 3) { $Days = 3 }
# -File passes "a,b" as one string
$Close = @($Close | ForEach-Object { "$_" -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$DeleteTemp = @($DeleteTemp | ForEach-Object { "$_" -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$now = Get-Date
$claudeDir = if ($env:CLAUDE_CONFIG_DIR) { $env:CLAUDE_CONFIG_DIR } else { Join-Path $env:USERPROFILE '.claude' }

function Get-Records {
  Get-ChildItem (Join-Path $claudeDir 'sessions') -Filter *.json | ForEach-Object {
    try { Get-Content -LiteralPath $_.FullName -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json } catch { }
  }
}
function Get-TranscriptPath($r) {
  if (-not $r.sessionId) { return $null }
  $projects = Join-Path $claudeDir 'projects'
  $t = Join-Path (Join-Path $projects ("$($r.cwd)" -replace '[^A-Za-z0-9]', '-')) "$($r.sessionId).jsonl"
  if (Test-Path -LiteralPath $t) { return $t }
  Get-ChildItem $projects -Directory | ForEach-Object { Join-Path $_.FullName "$($r.sessionId).jsonl" } | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
# a piece of a file that another program may be writing to
function Read-Part($path, [long]$bytes, [switch]$FromStart) {
  try {
    $fs = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite, Delete')
    try {
      $n = [int][math]::Min($bytes, $fs.Length)
      if (-not $FromStart) { [void]$fs.Seek(-$n, 'End') }
      $buf = New-Object byte[] $n; $got = 0
      while ($got -lt $n) { $x = $fs.Read($buf, $got, $n - $got); if ($x -le 0) { break }; $got += $x }
      [Text.Encoding]::UTF8.GetString($buf, 0, $got)
    } finally { $fs.Close() }
  } catch { '' }
}

function To-Local($iso) {
  $d = [DateTime]::MinValue
  if ([DateTime]::TryParse($iso, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::None, [ref]$d)) { $d }
}

# ------------------------------------------------------------------ disk
if ($Disk -or $DeleteTemp.Count -or $Show) {
  # Walks one folder. Does not follow links (a link may lead into a real project).
  # With a cutoff it stops at the first file that is newer: the folder is in use.
  $walker = {
    param($path, $cutoff, $deadline)
    $r = [pscustomobject]@{ Path = $path; Bytes = 0.0; Newest = [DateTime]::MinValue; Recent = $false; Partial = $false; Names = @(); Wanted = 0 }
    # anything that is not on this list may be the user's own work, so its folder goes to group B
    $technical = '.js', '.mjs', '.cjs', '.jsx', '.ts', '.mts', '.cts', '.tsx', '.py', '.pyc', '.ps1', '.sh', '.bat', '.cmd', '.sql', '.css', '.scss', '.map', '.json', '.jsonl', '.log', '.out', '.err', '.tmp', '.lock', '.tsbuildinfo', '.yml', '.yaml', '.toml', '.diff', '.patch', '.idx', '.pack', '.rev', '.sample', '.gitignore', '.gitattributes', '.node', '.wasm'
    $found = New-Object System.Collections.ArrayList
    $q = New-Object System.Collections.Stack
    $root = [IO.DirectoryInfo]$path; $q.Push(@($root, $false))
    if ($root.LastWriteTime -gt $r.Newest) { $r.Newest = $root.LastWriteTime }
    while ($q.Count) {
      if ([DateTime]::Now -gt $deadline) { $r.Partial = $true; break }
      $d, $lib = $q.Pop()
      try {
        foreach ($i in $d.EnumerateFileSystemInfos()) {
          if ($i.LastWriteTime -gt $r.Newest) { $r.Newest = $i.LastWriteTime }
          if ($cutoff -and $i.LastWriteTime -gt $cutoff) { $r.Recent = $true; return $r }
          if ($i -is [IO.DirectoryInfo]) {
            if (-not ($i.Attributes -band [IO.FileAttributes]::ReparsePoint)) { $q.Push(@($i, ($lib -or $i.Name -in 'node_modules', '.git', 'site-packages', '.venv', 'venv'))) }
          } else {
            $r.Bytes += $i.Length
            if ($cutoff -and -not $lib -and $technical -notcontains $i.Extension.ToLower()) { [void]$found.Add($i) }
          }
        }
      } catch { $r.Partial = $true }
    }
    $r.Wanted = $found.Count
    $r.Names = @($found | Sort-Object Length -Descending | Select-Object -First 4 | ForEach-Object { $_.Name })
    $r
  }
  function Invoke-Walk($jobs, [int]$seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    $pool = [RunspaceFactory]::CreateRunspacePool(1, 4); $pool.Open()
    $run = foreach ($j in $jobs) {
      $ps = [PowerShell]::Create(); $ps.RunspacePool = $pool
      [void]$ps.AddScript($walker).AddArgument($j.Path).AddArgument($j.Cutoff).AddArgument($deadline)
      [pscustomobject]@{ Job = $j; Ps = $ps; H = $ps.BeginInvoke() }
    }
    foreach ($x in $run) { $o = $x.Ps.EndInvoke($x.H) | Select-Object -Last 1; $x.Ps.Dispose(); [pscustomobject]@{ Job = $x.Job; R = $o } }
    $pool.Close()
  }
  function GB($b) { '{0,6:N1} GB' -f ($b / 1GB) }

  # Claude temp folders: <root>\s\<number>\scratchpad, and in older versions <root>\<project>\<conversation id>\scratchpad
  $temp = @()
  $TempRoot = Join-Path $env:LOCALAPPDATA 'Temp\claude'
  $rootOk = (Test-Path -LiteralPath $TempRoot) -and -not ((Get-Item -LiteralPath $TempRoot -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)
  if ($rootOk) {
    $TempRoot = (Get-Item -LiteralPath $TempRoot -Force).FullName.TrimEnd('\')
    foreach ($g in Get-ChildItem -LiteralPath $TempRoot -Directory -Force) {
      if (($g.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $g.Name -cnotmatch '^[A-Za-z0-9_-]+$') { continue }
      foreach ($d in Get-ChildItem -LiteralPath $g.FullName -Directory -Force) {
        if ($d.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        $okName = if ($g.Name -eq 's') { $d.Name -cmatch '^[0-9]{6,}$' } else { $d.Name -cmatch '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' }
        if ($okName -and (Test-Path -LiteralPath (Join-Path $d.FullName 'scratchpad'))) { $temp += $d }
      }
    }
  }
  # Folders that belong to a conversation that is open now. Two signs, either one is enough:
  # the conversation mentions the folder, or the folder was created when the conversation began.
  $open = @{}; $cantTell = 0
  if ($env:CLAUDE_CODE_SESSION_ID) { $open[$env:CLAUDE_CODE_SESSION_ID] = $true }
  $live = @{}; foreach ($p in Get-Process) { $live[[int]$p.Id] = $true }
  foreach ($r in Get-Records | Where-Object { $live.ContainsKey([int]$_.pid) }) {
    $open["$($r.sessionId)"] = $true
    $t = Get-TranscriptPath $r
    if (-not $t) { continue }  # nothing was written in it yet
    $head = Read-Part $t 3MB -FromStart
    $began = To-Local ([regex]::Match($head, '"timestamp":"(\d{4}-\d\d-\d\dT[^"]+)"').Groups[1].Value)
    if (-not $began) { $cantTell++; continue }
    foreach ($m in [regex]::Matches($head + (Read-Part $t 3MB), 'claude[\\/]+s[\\/]+(\d{6,})[\\/]+scratchpad')) { $open[$m.Groups[1].Value] = $true }
    foreach ($d in $temp) { if ($d.CreationTime -gt $began.AddHours(-1) -and $d.CreationTime -lt $began.AddMinutes(10)) { $open[$d.Name] = $true } }
  }
  function Rel($path) { $x = $path.Substring($TempRoot.Length + 1); if ($x -like 's\*') { $x.Substring(2) } else { $x -replace '\\', '/' } }

  if ($Show) {
    $d = @($temp | Where-Object { (Rel $_.FullName) -ceq $Show })
    if ($d.Count -eq 1) { Start-Process explorer.exe -ArgumentList "`"$($d[0].FullName)`""; '== opened in File Explorer. Nothing was changed' } else { '== no such temp folder' }
    exit 0
  }
  $nOpen = @($temp | Where-Object { $open.ContainsKey($_.Name) }).Count
  $jobs = @($temp | Where-Object { -not $open.ContainsKey($_.Name) } | ForEach-Object { [pscustomobject]@{ Kind = 'temp'; Label = (Rel $_.FullName); Path = $_.FullName; Cutoff = $now.AddDays(-3) } })

  if (-not $DeleteTemp.Count) {
    $downloads = (Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders').'{374DE290-123F-4565-9164-39C4925E467B}'
    $downloads = if ($downloads) { [Environment]::ExpandEnvironmentVariables($downloads) } else { Join-Path $env:USERPROFILE 'Downloads' }
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $u = $env:USERPROFILE; $l = $env:LOCALAPPDATA
    $report = @(
      @('Downloads', $downloads), @('Recycle Bin', "$($env:SystemDrive)\`$Recycle.Bin\$sid"),
      @('Claude: saved conversations', (Join-Path $claudeDir 'projects')),
      @('Codex: saved conversations', "$u\.codex\sessions"), @('Codex: images it made', "$u\.codex\generated_images"),
      @('npm cache', "$l\npm-cache"), @('pip cache', "$l\pip\Cache"), @('uv cache', "$l\uv\cache"), @('bun cache', "$u\.bun\install\cache"),
      @('Playwright test browsers', "$l\ms-playwright"), @('Hugging Face models', "$u\.cache\huggingface"), @('Docker data', "$l\Docker")
    )
    $other = @($report | Where-Object { Test-Path -LiteralPath $_[1] } | ForEach-Object { [pscustomobject]@{ Kind = 'report'; Label = $_[0]; Path = $_[1]; Cutoff = $null } })
    $jobs = $other + $jobs
  }
  $res = @(Invoke-Walk $jobs 45)
  $done = @($res | Where-Object { $_.Job.Kind -eq 'temp' -and $_.R -and -not $_.R.Recent -and -not $_.R.Partial })
  $unmeasured = @($res | Where-Object { $_.Job.Kind -eq 'temp' -and ((-not $_.R) -or ($_.R.Partial -and -not $_.R.Recent)) }).Count
  # the key of group A holds the time of the report, so that a later run counts from the same moment
  $askA = @($DeleteTemp | Where-Object { $_ -match '^A-(\d{14})-(\d+)-(\d+)-[0-9A-F]{12}$' }) | Select-Object -First 1
  $limit = $now.AddDays(-$Days)
  if ($askA) { $x = $askA -split '-'; $limit = [DateTime]::ParseExact($x[1], 'yyyyMMddHHmmss', $null).AddDays(-[math]::Max(3, [int]$x[2])) }
  $old = @($done | Where-Object { $_.R.Newest -lt $limit })
  $plain = @($old | Where-Object { $_.R.Wanted -eq 0 })
  $files = @($old | Where-Object { $_.R.Wanted -gt 0 } | Sort-Object { $_.R.Bytes } -Descending)
  $sha = [Security.Cryptography.SHA256]::Create()
  function KeyA($stamp, $d) { 'A-{0}-{1}-{2}-{3}' -f $stamp, $d, $plain.Count, ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::ASCII.GetBytes((($plain | ForEach-Object { $_.Job.Label } | Sort-Object) -join ',')))) -replace '-').Substring(0, 12) }
  if ($cantTell) { $old = @(); $plain = @(); $files = @() }
  function Sum-Bytes($a) { [double](($a | ForEach-Object { $_.R.Bytes } | Measure-Object -Sum).Sum) }

  if (-not $DeleteTemp.Count) {
    '== disks'
    Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { '  {0} free {1:N0} of {2:N0} GB' -f $_.DeviceID, ($_.FreeSpace / 1GB), ($_.Size / 1GB) }
    '== known places that take space (not a scan of the whole disk). Report only, this script never deletes these'
    $res | Where-Object { $_.Job.Kind -eq 'report' -and $_.R.Bytes -gt 100MB } | Sort-Object { $_.R.Bytes } -Descending | ForEach-Object { '  {0}{1}  {2}  [{3}]' -f (GB $_.R.Bytes), $(if ($_.R.Partial) { ' or more' } else { '' }), $_.Job.Label, $_.Job.Path }
    "== Claude temp folders (one per conversation) in $TempRoot"
    "  all: $($temp.Count) folders. Kept because they may belong to an open conversation: $nOpen. Changed in the last 3 days: $(@($res | Where-Object { $_.Job.Kind -eq 'temp' -and $_.R.Recent }).Count). Not measured in time: $unmeasured."
    "  no change for 3+ days:      $($done.Count) folders, $(GB (Sum-Bytes $done))"
    "  no change for $Days+ days:      $($old.Count) folders, $(GB (Sum-Bytes $old))"
    "== can delete, no change for $Days+ days"
    if ($cantTell) { "  nothing is offered: $cantTell open conversations could not be read, so it is not clear which folders are theirs" }
    "  A. only technical files:   $($plain.Count) folders, $(GB (Sum-Bytes $plain))$(if ($plain.Count) { "   key: $(KeyA $now.ToString('yyyyMMddHHmmss') $Days)" })"
    "  B. may hold your own files: $($files.Count) folders, $(GB (Sum-Bytes $files))"
    $files | ForEach-Object { '     {0} {1}  last change {2}  {3} files, for example: {4}' -f $_.Job.Label, (GB $_.R.Bytes), $_.R.Newest.ToString('dd.MM.yyyy'), $_.R.Wanted, ($_.R.Names -join ', ') }
    '== REPORT ONLY: nothing was deleted'
    exit 0
  }

  $pick = @(); $refused = @()
  foreach ($n in $DeleteTemp) {
    if ($n -eq $askA) {
      if ($plain.Count -and (KeyA ($n -split '-')[1] ($n -split '-')[2]) -eq $n) { $pick += $plain } else { $refused += "group A changed since the report, run -Disk again" }
      continue
    }
    $m = @($old | Where-Object { $_.Job.Label -ceq $n })
    if ($m.Count) { $pick += $m } else { $refused += $n }
  }
  $pick = @($pick | Sort-Object { $_.Job.Path } -Unique)
  $freed = 0.0; $ok = 0; $failed = @()
  # Deletes one folder, from the inside out. A link is removed as a link: its target is never entered.
  function Remove-Tree($path) {
    $q = New-Object System.Collections.Stack; $q.Push("\\?\$path"); $dirs = New-Object System.Collections.Stack
    while ($q.Count) {
      $d = $q.Pop()
      try {
        if ([IO.File]::GetAttributes($d) -band [IO.FileAttributes]::ReparsePoint) { [IO.Directory]::Delete($d, $false); continue }
        $dirs.Push($d)
        foreach ($i in ([IO.DirectoryInfo]$d).GetFileSystemInfos()) {
          if ($i -is [IO.DirectoryInfo]) { $q.Push("$d\$($i.Name)"); continue }
          try { if ($i.IsReadOnly) { $i.IsReadOnly = $false }; $i.Delete() } catch { }
        }
      } catch { }
    }
    while ($dirs.Count) { try { [IO.Directory]::Delete($dirs.Pop(), $false) } catch { } }
  }
  foreach ($x in $pick) {
    $p = [IO.Path]::GetFullPath($x.Job.Path)
    if (-not $p.StartsWith($TempRoot + '\', [StringComparison]::OrdinalIgnoreCase)) { $failed += $x.Job.Label; continue }
    if (@($TempRoot, (Split-Path $p), $p | Where-Object { [IO.File]::GetAttributes($_) -band [IO.FileAttributes]::ReparsePoint }).Count) { $failed += $x.Job.Label; continue }
    $again = & $walker $p $limit (Get-Date).AddSeconds(60) | Select-Object -Last 1
    if (-not $again -or $again.Recent -or $again.Partial -or $again.Wanted -ne $x.R.Wanted) { $refused += "$($x.Job.Label) (changed since the report)"; continue }
    Remove-Tree $p
    if (Test-Path -LiteralPath $p) { $failed += $x.Job.Label } else { $ok++; $freed += $x.R.Bytes }
  }
  "== deleted $ok folders, $(GB $freed)"
  if ($failed.Count) { "  not fully deleted (a file is in use, or no access): $($failed -join ',')" }
  if ($refused.Count) { "  skipped, not in the list any more: $($refused -join ', ')" }
  Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object { '  {0} free {1:N0} of {2:N0} GB' -f $_.DeviceID, ($_.FreeSpace / 1GB), ($_.Size / 1GB) }
  exit 0
}

# ------------------------------------------------------------------ memory
function Mem {
  $os = Get-CimInstance Win32_OperatingSystem
  [pscustomobject]@{
    Total = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1); Free = [math]::Round($os.FreePhysicalMemory / 1MB, 1)
    Used = [math]::Round(($os.TotalVirtualMemorySize - $os.FreeVirtualMemory) / 1MB, 1); Max = [math]::Round($os.TotalVirtualMemorySize / 1MB, 1)
  }
}
# values are copied at snapshot time (Process properties are live and would read the same later)
function Snap {
  $h = @{}
  foreach ($p in Get-Process) {
    $cpu = 0.0; if ($p.TotalProcessorTime) { $cpu = $p.TotalProcessorTime.TotalSeconds }
    $h[[int]$p.Id] = [pscustomobject]@{ Name = $p.ProcessName; Cpu = $cpu; MB = $p.PrivateMemorySize64 / 1MB }
  }
  $h
}
$m0 = Mem
$s1 = Snap; $clock = [Diagnostics.Stopwatch]::StartNew()
$cut = $now.AddHours(-$IdleHours)
function Read-Processes {
  $script:all = @(Get-CimInstance Win32_Process)
  $script:byId = @{}; foreach ($p in $all) { $byId[[int]$p.ProcessId] = $p }
  $script:kids = @{}
  foreach ($p in $all) { $pp = [int]$p.ParentProcessId; if (-not $kids.ContainsKey($pp)) { $kids[$pp] = New-Object System.Collections.ArrayList }; [void]$kids[$pp].Add($p) }
}
Read-Processes

# real descendants only: a child is created after its parent (process numbers get reused)
function Get-Desc($root) {
  $out = New-Object System.Collections.ArrayList
  $queue = New-Object System.Collections.Queue; $queue.Enqueue($root)
  $seen = @{ ([int]$root.ProcessId) = $true }
  while ($queue.Count) {
    $x = $queue.Dequeue()
    if (-not $kids.ContainsKey([int]$x.ProcessId)) { continue }
    foreach ($k in $kids[[int]$x.ProcessId]) {
      if ($seen.ContainsKey([int]$k.ProcessId) -or $k.CreationDate -lt $x.CreationDate) { continue }
      $seen[[int]$k.ProcessId] = $true; [void]$out.Add($k); $queue.Enqueue($k)
    }
  }
  $out
}
function Get-Anc($p) {
  $out = New-Object System.Collections.ArrayList; $cur = $p
  for ($i = 0; $i -lt 50; $i++) {
    $pp = [int]$cur.ParentProcessId
    if (-not $byId.ContainsKey($pp) -or $byId[$pp].CreationDate -gt $cur.CreationDate) { break }
    $cur = $byId[$pp]; [void]$out.Add($cur)
  }
  $out
}
function Has-LiveParent($p) { $pp = [int]$p.ParentProcessId; $byId.ContainsKey($pp) -and $byId[$pp].CreationDate -le $p.CreationDate }
function Key($p) { '{0}-{1}' -f $p.ProcessId, $p.CreationDate.ToString('MMddHHmmss') }

# this conversation: never touched
$self = @{}
if ($byId.ContainsKey([int]$PID)) { $self[[int]$PID] = $true; foreach ($a in Get-Anc $byId[[int]$PID]) { $self[[int]$a.ProcessId] = $true } }
if ($env:CLAUDE_PID) { $self[[int]$env:CLAUDE_PID] = $true }

# When was the last message? The date of the file is not enough: opening the Claude app rewrites old conversations.
# Returns $null when it can't tell.
function Last-Message($r) {
  $t = Get-TranscriptPath $r
  if (-not $t) { return $null }
  $best = $null
  foreach ($size in 1MB, 12MB) {
    $lines = (Read-Part $t $size) -split "`n"
    for ($i = $lines.Count - 1; $i -ge 0; $i--) {
      if ($lines[$i] -notmatch '"type":"(user|assistant)"') { continue }
      foreach ($m in [regex]::Matches($lines[$i], '"timestamp":"(\d{4}-\d\d-\d\dT[^"]+)"')) {
        $d = To-Local $m.Groups[1].Value
        if ($d -and ($null -eq $best -or $d -gt $best)) { $best = $d }
      }
      if ($best) { break }
    }
    if ($best) { break }
  }
  if (-not $best) { return $null }
  $subDir = Join-Path ($t -replace '\.jsonl$', '') 'subagents'
  $sub = if (Test-Path -LiteralPath $subDir) { Get-ChildItem -LiteralPath $subDir -Filter *.jsonl | Sort-Object LastWriteTime -Descending | Select-Object -First 1 }
  if ($sub -and $sub.LastWriteTime -gt $best) { $best = $sub.LastWriteTime }
  if ($r.promptedAt) { $d = ([DateTime]'1970-01-01Z').ToUniversalTime().AddMilliseconds([double]$r.promptedAt).ToLocalTime(); if ($d -gt $best) { $best = $d } }
  $best
}

$items = @(); $kept = New-Object System.Collections.ArrayList; $unknown = 0
function Keep($text) { [void]$kept.Add("  keep  $text") }

# who listens on which port, and who is connected to it
function Read-Connections {
  $script:listen = @{}; $script:links = @(); $script:portOwner = @{}
  foreach ($t in Get-NetTCPConnection -State Listen, Established) {
    $o = [int]$t.OwningProcess; $lp = [int]$t.LocalPort
    if ("$($t.State)" -eq 'Listen') { if (-not $listen.ContainsKey($o)) { $listen[$o] = @() }; $listen[$o] += $lp }
    else { $script:links += [pscustomobject]@{ Owner = $o; Local = $lp; Remote = [int]$t.RemotePort }; $portOwner["$lp-$($t.RemotePort)"] = $o }
  }
  $script:netOk = $listen.Count -gt 0  # Windows itself always listens on some port
}
Read-Connections
function Get-Ports($tree) { @($tree | ForEach-Object { $listen[[int]$_.ProcessId] } | Where-Object { $_ } | Sort-Object -Unique) }
function In-Use($tree) {
  if (-not $netOk) { return $true }  # can't tell, so it stays
  $ids = @{}; foreach ($p in $tree) { $ids[[int]$p.ProcessId] = $true }
  foreach ($c in $links) {
    if (-not $ids.ContainsKey($c.Owner) -or -not $listen.ContainsKey($c.Owner) -or $listen[$c.Owner] -notcontains $c.Local) { continue }
    $other = $portOwner["$($c.Remote)-$($c.Local)"]
    if ($null -eq $other -or -not $ids.ContainsKey([int]$other)) { return $true }
  }
  $false
}
$serverRe = '[\\/]vite[\\/]|[\\/]next[\\/]dist[\\/]|webpack-dev-server|react-scripts|[\\/]astro[\\/]|[\\/]live-server[\\/]|[\\/]http-server[\\/]|[\\/]serve[\\/]'

# 1. conversations nobody has written in for $IdleHours hours
$records = @{}; foreach ($r in Get-Records) { $records[[int]$r.pid] = $r }
$claudes = @($all | Where-Object { $_.Name -eq 'claude.exe' -or $records.ContainsKey([int]$_.ProcessId) })
$conv = @{}
foreach ($c in $claudes) {
  $id = [int]$c.ProcessId; $r = $records[$id]
  $same = $false; if ($r) { try { $same = [math]::Abs(([DateTime]::FromFileTime([int64]$r.procStart) - $c.CreationDate).TotalSeconds) -le 2 } catch { } }
  if (-not $same) { if ("$($c.CommandLine)" -match 'stream-json') { $unknown++ }; continue }
  $conv[$id] = $true
  $where = switch ("$($r.entrypoint)") { 'claude-desktop' { 'Claude app' } 'claude-vscode' { 'VS Code' } default { 'terminal' } }
  $label = "'$($r.name)' ($where, folder $(Split-Path -Leaf "$($r.cwd)"))"
  if ($self.ContainsKey($id) -or "$($r.sessionId)" -eq "$env:CLAUDE_CODE_SESSION_ID") { Keep "$label : this conversation"; continue }
  if ("$($r.status)" -ne 'idle') { Keep "$label : working now"; continue }
  if ($c.CreationDate -gt $now.AddHours(-1)) { Keep "$label : opened in the last hour"; continue }
  $last = Last-Message $r
  if (-not $last) { Keep "$label : can't tell when it was last used"; continue }
  if ($last -gt $cut) { Keep "$label : last message $($last.ToString('dd.MM HH:mm'))"; continue }
  if ($where -eq 'terminal') { Keep "$label : open in a terminal window, last message $($last.ToString('dd.MM HH:mm')). Closing that window closes it"; continue }
  $desc = @(Get-Desc $c)
  # started well after the conversation itself = something it was asked to run
  $later = @($desc | Where-Object { $_.CreationDate -gt $c.CreationDate.AddMinutes(5) })
  if (@($later | Where-Object { $_.CreationDate -gt $cut }).Count) { Keep "$label : started something in the last $IdleHours hours"; continue }
  if (@($desc | Where-Object { $_.Name -eq 'claude.exe' -and $records.ContainsKey([int]$_.ProcessId) }).Count) { Keep "$label : another conversation runs inside it"; continue }
  if (In-Use (@($c) + $desc)) { Keep "$label : a site or tool that it runs is connected now, for example open in a browser"; continue }
  $sites = @(Get-Ports @($desc | Where-Object { $_.Name -eq 'node.exe' -and "$($_.CommandLine)" -match $serverRe }))
  $also = if ($sites.Count) { ". Closing it also stops the local site http://localhost:$($sites -join ' / ')" } else { '' }
  $items += [pscustomobject]@{ Kind = 'conversation'; P = $c; Label = "$label, last message $($last.ToString('dd.MM HH:mm'))$also"; Tree = @($c) + $desc; R = $r }
}
# everything that belongs to any Claude or VS Code extension process is handled only through its conversation
$owned = @{}; foreach ($c in $claudes) { foreach ($d in @(Get-Desc $c)) { $owned[[int]$d.ProcessId] = $true } }

# 2. local servers (vite, next and the like) left running
$servers = @($all | Where-Object { $_.Name -eq 'node.exe' -and $_.CreationDate -lt $cut -and -not $owned.ContainsKey([int]$_.ProcessId) -and "$($_.CommandLine)" -match $serverRe })
$serverIds = @{}; foreach ($s in $servers) { $serverIds[[int]$s.ProcessId] = $true }
foreach ($s in $servers) {
  if (@(Get-Anc $s | Where-Object { $serverIds.ContainsKey([int]$_.ProcessId) }).Count) { continue }  # goes with its parent
  $tree = @($s) + @(Get-Desc $s)
  $ports = @(Get-Ports $tree)
  $dir = [regex]::Match("$($s.CommandLine)", '([^"\\/]+)[\\/]node_modules').Groups[1].Value
  $label = "local server$(if ($dir) { " of '$dir'" })$(if ($ports.Count) { ", http://localhost:$($ports -join ' / ')" }), running since $($s.CreationDate.ToString('dd.MM HH:mm'))"
  if (-not $ports.Count) { Keep "$label : not a site, can't tell what it does"; continue }
  if (In-Use $tree) { Keep "$label : connected now, for example open in a browser"; continue }
  $items += [pscustomobject]@{ Kind = 'server'; P = $s; Label = $label; Tree = $tree }
}

# 3. helpers and test browsers whose starter is already gone
$testRe = 'ms-playwright|mcp-chrome|playwright_|puppeteer'
$mcpRe = '@playwright[\\/]mcp|@21st-dev[\\/]magic|@modelcontextprotocol|mcp-server|server-mcp|[\\/@-]mcp(@|[\\/"\s]|$)'
foreach ($o in $all | Where-Object { $_.CreationDate -lt $cut -and -not $owned.ContainsKey([int]$_.ProcessId) -and $_.Name -in 'node.exe', 'cmd.exe', 'chrome.exe', 'chrome-headless-shell.exe' }) {
  $isTest = $o.Name -like 'chrome*' -and "$($o.CommandLine)" -match $testRe
  $isMcp = $o.Name -notlike 'chrome*' -and "$($o.CommandLine)" -match $mcpRe
  if (-not ($isTest -or $isMcp) -or (Has-LiveParent $o)) { continue }
  $tree = @($o) + @(Get-Desc $o)
  $label = "$(if ($isTest) { 'test browser' } else { 'helper program' }) whose starter is already closed, probably from an old conversation, since $($o.CreationDate.ToString('dd.MM HH:mm'))"
  if (In-Use $tree) { Keep "$label : something is connected to it now"; continue }
  $items += [pscustomobject]@{ Kind = 'leftover'; P = $o; Label = $label; Tree = $tree }
}

# working right now? processor time over a few seconds
$left = 5000 - $clock.ElapsedMilliseconds; if ($left -gt 0) { Start-Sleep -Milliseconds $left }
$s2 = Snap; $secs = $clock.Elapsed.TotalSeconds
function Delta($id) { if ($s1.ContainsKey($id) -and $s2.ContainsKey($id)) { $s2[$id].Cpu - $s1[$id].Cpu } else { 0.0 } }
$go = @()
foreach ($i in $items) {
  $ids = @($i.Tree | ForEach-Object { [int]$_.ProcessId })
  if (@($ids | Where-Object { $self.ContainsKey($_) }).Count) { Keep "$($i.Label) : part of this conversation"; continue }
  $cpu = 0.0; foreach ($id in $ids) { $cpu += Delta $id }
  $tools = @($i.Tree | Where-Object { $_.Name -match '^(ffmpeg|ffprobe|whisper|remotion|blender|git)\.exe$' -or ($_.Name -match '^python' -and $_.CreationDate -gt $i.P.CreationDate.AddMinutes(5)) } | ForEach-Object { $_.Name } | Sort-Object -Unique)
  if ($cpu / $secs -gt 0.2 -or $tools.Count) { Keep "$($i.Label) : working now $($tools -join ',')"; continue }
  $mb = 0.0; foreach ($id in $ids) { if ($s2.ContainsKey($id)) { $mb += $s2[$id].MB } }
  $i | Add-Member MB $mb; $i | Add-Member Key (Key $i.P); $go += $i
}
$go = @($go | Sort-Object Kind, @{ Expression = 'MB'; Descending = $true })

if (-not $Close.Count) {
  '== memory'
  "  free now: $($m0.Free) of $($m0.Total) GB. Total in use, including what moved to the disk: $($m0.Used) of $($m0.Max) GB"
  '== who uses the most memory'
  $s2.Values | Group-Object Name | ForEach-Object { [pscustomobject]@{ N = $_.Name; C = $_.Count; G = ($_.Group | Measure-Object MB -Sum).Sum / 1024 } } | Sort-Object G -Descending | Select-Object -First 8 | ForEach-Object { '  {0,6:N1} GB  {1} ({2})' -f $_.G, $_.N, $_.C }
  $b = @{ own = 0.0; test = 0.0 }
  foreach ($c in $all | Where-Object { $_.Name -in 'chrome.exe', 'chrome-headless-shell.exe', 'msedge.exe' }) { $k = if ("$($c.CommandLine)" -match "$testRe|--headless") { 'test' } else { 'own' }; if ($s2.ContainsKey([int]$c.ProcessId)) { $b[$k] += $s2[[int]$c.ProcessId].MB } }
  '  browsers: your own Chrome and Edge {0:N1} GB, test browsers that Claude opened {1:N1} GB' -f ($b.own / 1024), ($b.test / 1024)
  '== who works the processor now (1.0 = one full core)'
  $s2.Keys | ForEach-Object { [pscustomobject]@{ N = $s2[$_].Name; D = (Delta $_) / $secs } } | Group-Object N | ForEach-Object { [pscustomobject]@{ N = $_.Name; D = ($_.Group | Measure-Object D -Sum).Sum } } | Sort-Object D -Descending | Select-Object -First 4 | ForEach-Object { '  {0,4:N1}  {1}' -f $_.D, $_.N }
  "== can close (conversations: no message for $IdleHours+ hours)"
  foreach ($i in $go) { '  {0}  {1,5:N0} MB  {2}: {3}' -f $i.Key, $i.MB, $i.Kind, $i.Label }
  '  total: {0} items, about {1:N1} GB' -f $go.Count, (($go | Measure-Object MB -Sum).Sum / 1024)
  if (-not $netOk) { "  the connections could not be read, so it is not clear what is in use" }
  '== stays open'
  if ($kept.Count) { $kept } else { '  (none)' }
  if ($unknown) { "  $unknown Claude processes have no record, so they stay open" }
  '== REPORT ONLY: nothing was closed'
  exit 0
}

$closed = 0
foreach ($k in $Close) {
  $i = $go | Where-Object { $_.Key -eq $k } | Select-Object -First 1
  if (-not $i) { "  skipped $k : not in the list any more (closed already, or in use again)"; continue }
  $p = Get-Process -Id ([int]$i.P.ProcessId)
  if (-not $p -or -not $p.StartTime -or [math]::Abs(($p.StartTime - $i.P.CreationDate).TotalSeconds) -gt 2) { "  skipped $k : already closed"; continue }
  if ($i.Kind -eq 'conversation') {
    $r2 = $null; try { $r2 = Get-Content -LiteralPath (Join-Path $claudeDir "sessions\$($i.P.ProcessId).json") -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json } catch { }
    $last = if ($r2) { Last-Message $r2 }
    if (-not $last -or "$($r2.sessionId)" -ne "$($i.R.sessionId)" -or "$($r2.status)" -ne 'idle' -or $last -gt $cut) { "  skipped $k : in use again"; continue }
  }
  Read-Processes; Read-Connections
  $known = @{}; foreach ($q in $i.Tree) { $known[[int]$q.ProcessId] = $true }
  $tree = @($i.P) + @(Get-Desc $i.P)
  if (@($tree | Where-Object { -not $known.ContainsKey([int]$_.ProcessId) }).Count -or (In-Use $tree)) { "  skipped $k : in use again"; continue }
  $null = & "$env:SystemRoot\System32\taskkill.exe" /PID ([int]$i.P.ProcessId) /T /F 2>&1
  Start-Sleep -Milliseconds 300
  if (Get-Process -Id ([int]$i.P.ProcessId)) { "  could not close: $($i.Label)" } else { $closed++; "  closed $($i.Kind): $($i.Label)" }
}
Start-Sleep -Seconds 3
$m1 = Mem
"== closed $closed of $($Close.Count)"
"  total in use: $($m0.Used) -> $($m1.Used) GB (of $($m1.Max)).  free: $($m0.Free) -> $($m1.Free) GB (of $($m1.Total))"
exit 0
