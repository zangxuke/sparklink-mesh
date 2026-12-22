<#
  G 修正（中继链版）：只连 GT（0x62），不再连叶子 T

  用途：
    从"三角拓扑"改为"链式中继"：
        G ──> GT(0x62) ──> T(0x61)
    G 只连 GT，由 GT 再转给 T。

  用法：
    powershell -ExecutionPolicy Bypass -File .\patch_G_only_gt.ps1
#>

$ErrorActionPreference = 'Stop'
$cli = 'D:\s\application\samples\products\sle_uart_1_vs_8\sle_uart_client\sle_uart_client.c'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' G：只连 GT（0x62）' -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$c = [System.IO.File]::ReadAllText($cli, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")

if ($c.Contains('ONLY_GT_MODE')) {
    Write-Host '[跳过] 已经打过了' -ForegroundColor Yellow
    exit 0
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
Copy-Item -LiteralPath $cli -Destination ($cli + '.bak_onlygt_' + $stamp)

$old = @"
            /* 两台任一即可连，不要求顺序：避免第一台故障时卡死 */
            if ((seek_result_data->addr.addr[5] == g_target_seq[0]) ||
                (seek_result_data->addr.addr[5] == g_target_seq[1])) {
"@ -replace "`r`n","`n"

$new = @"
            /* ONLY_GT_MODE：只连 GT（0x62），叶子节点由 GT 负责 */
            if (seek_result_data->addr.addr[5] == g_target_seq[1]) {
"@ -replace "`r`n","`n"

if (-not $c.Contains($old)) { Write-Host '[!] 锚点未找到' -ForegroundColor Red; exit 2 }

$c = $c.Replace($old, $new)
[System.IO.File]::WriteAllText($cli, $c, (New-Object System.Text.UTF8Encoding($false)))

Write-Host '[完成] G 现在只连 0x62（GT）' -ForegroundColor Green
Write-Host ''
$i = 0
foreach ($ln in (Get-Content -LiteralPath $cli -Encoding UTF8)) {
    $i++
    if ($ln -match 'ONLY_GT_MODE|g_target_seq\[1\]') { Write-Host ('  L' + $i + ': ' + $ln.Trim()) }
}
