# 윈도우 PC를 아이패드 버튼판에 붙임. 새로 까는 것도, 관리자 권한도, 여는 포트도 없음.
# start.cmd가 이 파일을 켜고, 하는 일은 옆의 deck.cs에 있음.
param([switch]$Auto, [switch]$Remove)
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }
$dir = Join-Path $env:LOCALAPPDATA 'ipad-deck'
$file = Join-Path $dir 'link.json'
$boot = Join-Path ([Environment]::GetFolderPath('Startup')) 'ipad-deck.lnk'

function Ask-Yes($q) { $a = Read-Host "$q (y/n)"; return $a -match '^\s*(y|yes|ㅛ|응|네|예)\s*$' }

if ($Remove) {
    if (Test-Path -LiteralPath $boot) { Remove-Item -LiteralPath $boot; Write-Host '윈도우를 켤 때 저절로 켜지지 않게 했어.' } else { Write-Host '저절로 켜지게 해 둔 건 없어.' }
    if ((Test-Path -LiteralPath $file) -and (Ask-Yes '이 PC에 저장한 연결 코드도 지울까?')) { Remove-Item -LiteralPath $file; Write-Host '지웠어. 다시 붙이려면 start.cmd를 켜고 코드를 넣어.' }
    Write-Host '버튼판 창이 떠 있으면 닫아. 그다음 이 폴더를 지우면 끝이야.'
    Read-Host '엔터를 누르면 닫혀' | Out-Null
    exit 0
}

$one = New-Object System.Threading.Mutex $false, 'Local\ipad-deck'
$mine = $false
try { $mine = $one.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $mine = $true }
if (-not $mine) { Write-Host '이미 켜져 있어. 작업 표시줄에서 버튼판 창을 찾아봐.'; Start-Sleep 4; exit 0 }

try {
    $code = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'deck.cs'), [Text.Encoding]::UTF8)
    if ($PSVersionTable.PSEdition -eq 'Core') { Add-Type -TypeDefinition $code -IgnoreWarnings -WarningAction SilentlyContinue }
    else { Add-Type -TypeDefinition $code -Language CSharp -ReferencedAssemblies 'System', 'System.Core' -IgnoreWarnings -WarningAction SilentlyContinue }
} catch {
    Write-Host '이 PC가 스크립트를 막고 있어서 못 켰어. 아래 글을 알려줘.' -ForegroundColor Yellow
    Write-Host $_.Exception.Message
    exit 1
}
try { $Host.UI.RawUI.WindowTitle = '아이패드 버튼판' } catch { }
[IpadDeck.Win]::NoFreeze()

# 저장해 둔 연결. 코드는 이 윈도우 사용자만 풀 수 있게 윈도우가 암호화함
$c = $null; $key = ''
if (Test-Path -LiteralPath $file) {
    try {
        $c = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
        $key = (New-Object System.Net.NetworkCredential '', (ConvertTo-SecureString $c.code)).Password
    } catch { $c = $null }
}
if (-not $c) {
    if ($Auto) { Write-Host '연결 코드가 없어. start.cmd를 직접 켜서 한 번 넣어줘.'; exit 1 }
    Write-Host '리눅스 PC 터미널에서 python3 ~/ipad-deck/deck.py windows 를 실행하면 주소와 코드가 나와.'
    Write-Host ''
    while ($true) {
        $a = (Read-Host '주소 (예 192.168.0.5:8790)').Trim()
        if ($a -notmatch '^([A-Za-z0-9.-]{1,100})(?::(\d{2,5}))?$') { Write-Host '주소 모양이 달라. 숫자와 점만 넣어줘.'; continue }
        $addr = $Matches[1]; $port = 8790; if ($Matches[2]) { $port = [int]$Matches[2] }
        $key = ((Read-Host '코드 (띄어쓰기는 안 해도 돼)').ToLowerInvariant() -replace '[^a-z0-9]', '')
        if ($key.Length -ne 24) { Write-Host ('코드는 24자야. 지금은 ' + $key.Length + '자를 넣었어.'); continue }
        $n = (Read-Host ('세션 버튼에 보일 이 PC 이름 (그냥 엔터면 ' + $env:COMPUTERNAME + ')')).Trim() -replace '["\\\x00-\x1f]', ''
        if (-not $n) { $n = $env:COMPUTERNAME }
        if ($n.Length -gt 24) { $n = $n.Substring(0, 24) }
        try { (New-Object IpadDeck.Helper $addr, $port, $key, $n, $null).Try(); break }
        catch { $e = $_.Exception; while ($e.InnerException) { $e = $e.InnerException }; Write-Host ($e.Message + '. 다시 넣어줘.') -ForegroundColor Yellow; Write-Host '' }
    }
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $c = [pscustomobject]@{ host = $addr; port = $port; name = $n; code = (ConvertTo-SecureString $key -AsPlainText -Force | ConvertFrom-SecureString) }
    [IO.File]::WriteAllText($file, ($c | ConvertTo-Json), (New-Object System.Text.UTF8Encoding $false))
    try { Clear-Host } catch { }   # 친 코드가 화면에 안 남게
    Write-Host '붙었어.'
    if (Ask-Yes '윈도우를 켤 때 저절로 켜지게 할까? 나중에 stop.cmd로 끌 수 있어') {
        $s = (New-Object -ComObject WScript.Shell).CreateShortcut($boot)
        $s.TargetPath = Join-Path $PSScriptRoot 'start.cmd'; $s.Arguments = 'auto'; $s.WorkingDirectory = $PSScriptRoot; $s.WindowStyle = 7
        $s.Save(); Write-Host '시작 프로그램에 넣었어. 이 폴더를 옮기면 다시 해야 해.'
    }
}
(New-Object IpadDeck.Helper $c.host, ([int]$c.port), $key, $c.name, $null).Run()
