<#
  修复：adv.c 里 'unused' 未声明

  原因：unused() 宏只在部分文件的头里可用，adv.c 没有。
  改法：GT 代码块里的 unused(x); 全部换成 (void)x;

  用法：
    powershell -ExecutionPolicy Bypass -File .\fix_GT_unused.ps1
#>

$ErrorActionPreference = 'Stop'
$adv = 'D:\s\application\samples\products\sle_uart_1_vs_8\sle_uart_server\sle_uart_server_adv.c'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' 修复 unused() 未声明' -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$a = [System.IO.File]::ReadAllText($adv, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")

if (-not $a.Contains('unused(')) {
    Write-Host '[跳过] 没有 unused(' -ForegroundColor Yellow
    exit 0
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
Copy-Item -LiteralPath $adv -Destination ($adv + '.bak_unused_' + $stamp)

$before = ([regex]::Matches($a, 'unused\(')).Count
$a = [regex]::Replace($a, 'unused\((\w+)\);', '(void)$1;')
$a = [regex]::Replace($a, '\bunused\((\w+)\)', '(void)$1')
$after = ([regex]::Matches($a, 'unused\(')).Count

[System.IO.File]::WriteAllText($adv, $a, (New-Object System.Text.UTF8Encoding($false)))

Write-Host ("[完成] unused( 出现次数: $before -> $after") -ForegroundColor Green
Write-Host ''
$i = 0
foreach ($ln in (Get-Content -LiteralPath $adv -Encoding UTF8)) {
    $i++
    if ($ln -match '\(void\)') { Write-Host ('  L' + $i + ': ' + $ln.Trim()) }
}
