<#
  只修改节点的地址偏移值（不重新应用其它补丁）

  用法：
    powershell -ExecutionPolicy Bypass -File .\set_node_offset.ps1 -Offset 0x02
#>

param(
    [Parameter(Mandatory = $true)]
    [string]$Offset
)

$ErrorActionPreference = 'Stop'
$adv = 'D:\s\application\samples\products\sle_uart_1_vs_8\sle_uart_server\sle_uart_server_adv.c'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host (' 设置节点偏移 = ' + $Offset) -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$a = [System.IO.File]::ReadAllText($adv, [System.Text.Encoding]::UTF8).Replace("`r`n", "`n")

if ($a -notmatch 'NODE_ADDR_OFFSET') {
    Write-Host '源码里没有 NODE_ADDR_OFFSET，请先跑 patch_revert_to_offset.ps1' -ForegroundColor Red
    exit 2
}

$old = [regex]::Match($a, '#define NODE_ADDR_OFFSET\s+0x[0-9a-fA-F]+').Value
if (-not $old) {
    Write-Host '找不到 #define NODE_ADDR_OFFSET' -ForegroundColor Red
    exit 2
}

$a = $a.Replace($old, '#define NODE_ADDR_OFFSET   ' + $Offset)
$enc = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($adv, $a, $enc)

Write-Host ('[OK] ' + $old.Trim() + '  ->  #define NODE_ADDR_OFFSET   ' + $Offset) -ForegroundColor Green
Write-Host ''
Write-Host '===== 校验 =====' -ForegroundColor Cyan
$i = 0
foreach ($ln in (Get-Content -LiteralPath $adv -Encoding UTF8)) {
    $i++
    if ($ln -match 'NODE_ADDR_OFFSET|local_addr\[5\] \^=') { Write-Host ('  L' + $i + ': ' + $ln.Trim()) }
}
Write-Host ''
Write-Host '完成。请重编 SERVER 后烧到需要该偏移的板子。' -ForegroundColor Cyan

