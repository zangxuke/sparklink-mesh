<#
  从 .bak_t1_ 备份恢复"干净 server"源码（用于编 T2）

  背景：
    T1 固件（含扫描连接逻辑）已经编好并烧到 COM4。
    现在需要一份纯 server 固件给 T2（广播、接受连接）。

  用法：
    powershell -ExecutionPolicy Bypass -File .\restore_server_plain.ps1
#>

$ErrorActionPreference = 'Stop'
$dir = 'D:\s\application\samples\products\sle_uart_1_vs_8'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' 恢复干净 server 源码（给 T2 用）' -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$targets = @(
    @{ name = 'sle_uart_server\sle_uart_server_adv.c'; filter = 'sle_uart_server_adv.c.bak_t1_*' },
    @{ name = 'sle_uart_server\sle_uart_server.c';     filter = 'sle_uart_server.c.bak_t1_*' },
    @{ name = 'sle_uart.c';                            filter = 'sle_uart.c.bak_t1_*' }
)

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$okAll = $true

foreach ($t in $targets) {
    $dst = Join-Path $dir $t.name
    $base = Split-Path $dst -Leaf
    $bak = Get-ChildItem (Split-Path $dst -Parent) -File -Filter $t.filter | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($bak) {
        Copy-Item -LiteralPath $dst -Destination ($dst + '.bak_restore2_' + $stamp) -Force
        Copy-Item -LiteralPath $bak.FullName -Destination $dst -Force
        Write-Host ('  [OK] ' + $base + '  <- ' + $bak.Name) -ForegroundColor Green
    } else {
        Write-Host ('  [缺] ' + $base + ' 找不到备份 ' + $t.filter) -ForegroundColor Red
        $okAll = $false
    }
}

Write-Host ''
Write-Host '===== 校验 =====' -ForegroundColor Cyan
$adv = [System.IO.File]::ReadAllText((Join-Path $dir 'sle_uart_server\sle_uart_server_adv.c'), [System.Text.Encoding]::UTF8)
$srv = [System.IO.File]::ReadAllText((Join-Path $dir 'sle_uart_server\sle_uart_server.c'), [System.Text.Encoding]::UTF8)
$mn  = [System.IO.File]::ReadAllText((Join-Path $dir 'sle_uart.c'), [System.Text.Encoding]::UTF8)

Write-Host ('  无 T1 扫描逻辑: ' + (-not $adv.Contains('t1_seek_result_cbk')))
Write-Host ('  初始化先广播: ' + (-not $srv.Contains('[T1] seek started')))
Write-Host ('  SSAP 服务注册: ' + $srv.Contains('sle_uart_server_add()'))
Write-Host ('  连接后重启广播: ' + $mn.Contains('sle_start_announce(SLE_ADV_HANDLE_DEFAULT)'))
if ($adv -match '#define NODE_ADDR_OFFSET\s+(0x[0-9a-fA-F]+)') { Write-Host ('  地址偏移: ' + $matches[1]) }
Write-Host ('  含 connection_manager 头: ' + $adv.Contains('sle_connection_manager.h'))

Write-Host ''
if ($okAll) { Write-Host '完成。请编 SERVER 并烧到 COM12（当 T2）。' -ForegroundColor Cyan }
else { Write-Host '有文件未恢复，请检查。' -ForegroundColor Yellow }

