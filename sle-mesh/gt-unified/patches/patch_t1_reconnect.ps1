<#
  T1 修正：出链路断开后自动重连 T2

  问题：
    t1_on_disconnect() 只清标志，不重新扫描。
    T1 到 T2 的链路一旦断开，就永远不再连接 → 三角形缺一条边。

  改法：
    1. adv.c 导出 t1_rearm_seek()（清标志 + 重新设置参数 + 扫描）
    2. sle_uart.c 的任务消息分支：无出链路时执行重连，有出链路时才注册服务 + 广播

  用法：
    powershell -ExecutionPolicy Bypass -File .\patch_t1_reconnect.ps1
#>

$ErrorActionPreference = 'Stop'
$dir = 'D:\s\application\samples\products\sle_uart_1_vs_8'
$adv = Join-Path $dir 'sle_uart_server\sle_uart_server_adv.c'
$hdr = Join-Path $dir 'sle_uart_server\sle_uart_server_adv.h'
$mn  = Join-Path $dir 'sle_uart.c'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' T1：断开后自动重连 T2' -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$a = [System.IO.File]::ReadAllText($adv, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$h = [System.IO.File]::ReadAllText($hdr, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$m = [System.IO.File]::ReadAllText($mn,  [System.Text.Encoding]::UTF8).Replace("`r`n","`n")

if ($a.Contains('t1_rearm_seek')) {
    Write-Host '[跳过] 已经打过了' -ForegroundColor Yellow
    exit 0
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
foreach ($p in @($adv,$hdr,$mn)) { Copy-Item -LiteralPath $p -Destination ($p + '.bak_rc_' + $stamp) }
Write-Host '[1/4] 已备份' -ForegroundColor Green

# ---------- A：导出重连函数 ----------
$oldA = "void t1_on_disconnect(void)`n"
$newA = @"
void t1_rearm_seek(void)
{
    g_t1_link_up = 0;
    t1_arm_seek();
    sample_at_log_print("[T1] rearm seek\r\n");
}

void t1_on_disconnect(void)
"@ -replace "`r`n","`n"
if (-not $a.Contains($oldA)) { Write-Host '[A] 锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($oldA, $newA)
Write-Host '[2/4] A 已导出 t1_rearm_seek()' -ForegroundColor Green

# ---------- B：头文件声明 ----------
$oldB = "void t1_on_disconnect(void);`n"
$newB = "void t1_on_disconnect(void);`n" + "void t1_rearm_seek(void);`n" + "extern uint8_t g_t1_link_up;`n"
if (-not $h.Contains($oldB)) {
    $idx = $h.LastIndexOf('#endif')
    if ($idx -ge 0) { $h = $h.Substring(0,$idx) + "void t1_rearm_seek(void);`nextern uint8_t g_t1_link_up;`n" + $h.Substring($idx) }
} else {
    $h = $h.Replace($oldB, $newB)
}
Write-Host '[3/4] B 头文件已声明' -ForegroundColor Green

# ---------- C：任务分支区分"有/无出链路" ----------
$oldC = @"
                    /* 先确保服务已注册，再注册广播回调，最后开广播 */
"@ -replace "`r`n","`n"
$newC = @"
                    if (g_t1_link_up == 0) {
                        /* 出链路已断：重新扫描找 T2 */
                        t1_rearm_seek();
                        ret = 0;
                    } else {
                    /* 先确保服务已注册，再注册广播回调，最后开广播 */
"@ -replace "`r`n","`n"
if (-not $m.Contains($oldC)) { Write-Host '[C] 任务分支锚点未找到' -ForegroundColor Red; exit 2 }
$m = $m.Replace($oldC, $newC)

# 闭合 else 块
$oldD = "                    ret = sle_uart_server_adv_init();                    try_cnt++;" + "`n"
$newD = @"
                    ret = sle_uart_server_adv_init();
                    }
                    try_cnt++;
"@ -replace "`r`n","`n"
if (-not $m.Contains($oldD)) { Write-Host '[D] 闭合锚点未找到' -ForegroundColor Red; exit 2 }
$m = $m.Replace($oldD, $newD)
Write-Host '[4/4] C 任务已区分有/无出链路' -ForegroundColor Green

$enc = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($adv, $a, $enc)
[System.IO.File]::WriteAllText($hdr, $h, $enc)
[System.IO.File]::WriteAllText($mn,  $m, $enc)

Write-Host ''
Write-Host '===== 校验 =====' -ForegroundColor Cyan
Write-Host ('  重连函数: ' + $a.Contains('t1_rearm_seek'))
Write-Host ('  头文件声明: ' + $h.Contains('t1_rearm_seek'))
Write-Host ('  任务分支: ' + $m.Contains('t1_rearm_seek();'))
Write-Host ''
Write-Host '完成。请编 SERVER 并烧到 T1。' -ForegroundColor Cyan
