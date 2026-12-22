<#
  GT 看门狗：链路标志卡死时强制重扫

  问题（今天多次出现）：
    g_t1_link_up 被置 1 后，若断开回调没触发，就永久不再扫描，
    表现为：有心跳、无任何动作、不广播、连不上（静默卡死）。

  修法：
    1. 跟踪"T 链路是否真的活着"（连接成功才置 1，断开清 0）
    2. 任务循环每轮检查：连续 3 轮（约 6-9 秒）没有活链路 → 强制重扫
    3. 强制重扫前打印 [GT] watchdog，便于观察

  前置：D:\s 的源码必须是 GT 版本（从 _sle\gt_snapshot 恢复）

  用法：
    powershell -ExecutionPolicy Bypass -File .\patch_GT_watchdog.ps1
#>

$ErrorActionPreference = 'Stop'
$dir = 'D:\s\application\samples\products\sle_uart_1_vs_8'
$adv  = Join-Path $dir 'sle_uart_server\sle_uart_server_adv.c'
$advh = Join-Path $dir 'sle_uart_server\sle_uart_server_adv.h'
$srv  = Join-Path $dir 'sle_uart_server\sle_uart_server.c'
$mn   = Join-Path $dir 'sle_uart.c'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' GT：看门狗（标志卡死自愈）' -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$a  = [System.IO.File]::ReadAllText($adv,  [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$ah = [System.IO.File]::ReadAllText($advh, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$s  = [System.IO.File]::ReadAllText($srv,  [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$m  = [System.IO.File]::ReadAllText($mn,   [System.Text.Encoding]::UTF8).Replace("`r`n","`n")

# 前置检查：必须是 GT 源码
if (-not $a.Contains('gt_try_discover')) {
    Write-Host '[终止] 当前不是 GT 源码，请先从 gt_snapshot 恢复' -ForegroundColor Red
    exit 3
}

if ($a.Contains('gt_watchdog')) {
    Write-Host '[跳过] 已经打过了' -ForegroundColor Yellow
    exit 0
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
foreach ($p in @($adv,$advh,$srv,$mn)) { Copy-Item -LiteralPath $p -Destination ($p + '.bak_wd_' + $stamp) }
Write-Host '[1/5] 已备份' -ForegroundColor Green

# ---------- A. adv.c：插入看门狗 ----------
$watchdog = @'
/* ===== 看门狗：链路标志卡死时强制重扫 ===== */
static volatile uint8_t g_gt_t_link_alive = 0;

void gt_link_state_changed(uint8_t up)
{
    g_gt_t_link_alive = up;
}

void gt_watchdog(void)
{
    static uint8_t idle_rounds = 0;
    if (g_gt_t_link_alive != 0) {
        idle_rounds = 0;
        return;
    }
    if (++idle_rounds < 3) {
        return;
    }
    idle_rounds = 0;
    sample_at_log_print("[GT] watchdog: no link, force rescan\r\n");
    t1_rearm_seek();
}

'@ -replace "`r`n","`n"

$anchorA = '/* 连接建立时区分：T 链路 还是 G 链路（只记录，不做协议栈调用） */' + "`n"
if (-not $a.Contains($anchorA)) { Write-Host '[A] 分类函数注释锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($anchorA, $watchdog + $anchorA)
Write-Host '[2/5] A 看门狗已插入' -ForegroundColor Green

# ---------- B. 连接成功时标记链路活着 ----------
$oldB = @'
    if (addr->addr[5] == GT_T_ADDR_TAIL) {
        g_gt_t_conn = conn_id;
        g_gt_need_discover = 1;
'@ -replace "`r`n","`n"
$newB = @'
    if (addr->addr[5] == GT_T_ADDR_TAIL) {
        g_gt_t_conn = conn_id;
        g_gt_need_discover = 1;
        g_gt_t_link_alive = 1;
'@ -replace "`r`n","`n"
if (-not $a.Contains($oldB)) { Write-Host '[B] 连接分类锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($oldB, $newB)
Write-Host '[3/5] B 连接成功已标记' -ForegroundColor Green

# ---------- C. 头文件声明 ----------
$oldC = 'void gt_try_discover(void);' + "`n"
$newC = $oldC + 'void gt_watchdog(void);' + "`n" + 'void gt_link_state_changed(uint8_t up);' + "`n"
if ($ah.Contains($oldC)) {
    $ah = $ah.Replace($oldC, $newC)
    Write-Host '[4/5] C 头文件已声明' -ForegroundColor Green
} else {
    Write-Host '[4/5] C 头文件锚点未找到（跳过）' -ForegroundColor Yellow
}

# ---------- D. 断开时清标记 ----------
$oldD = '        t1_on_disconnect();' + "`n"
$newD = '        t1_on_disconnect();' + "`n" + '        gt_link_state_changed(0);' + "`n"
if ($s.Contains($oldD)) {
    $s = $s.Replace($oldD, $newD)
    Write-Host '[5/5] D 断开已清标记' -ForegroundColor Green
} else {
    Write-Host '[5/5] D 断开锚点未找到（跳过）' -ForegroundColor Yellow
}

# ---------- E. 任务循环改为调用看门狗 ----------
$oldE = @'
        /* periodic_seek_checked: 没有出链路就重新扫描（自愈） */
        if (g_t1_link_up == 0) {
            t1_rearm_seek();
        }
'@ -replace "`r`n","`n"
$newE = @'
        /* 看门狗：没有活链路就强制重扫（含标志卡死的兜底） */
        gt_watchdog();
'@ -replace "`r`n","`n"
if ($m.Contains($oldE)) {
    $m = $m.Replace($oldE, $newE)
    Write-Host '      E 任务循环已改为看门狗' -ForegroundColor Green
} elseif ($m.Contains('gt_watchdog();')) {
    Write-Host '      E 已是看门狗调用' -ForegroundColor Yellow
} else {
    Write-Host '      E 任务循环锚点未找到' -ForegroundColor Red
}

$enc = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($adv,  $a,  $enc)
[System.IO.File]::WriteAllText($advh, $ah, $enc)
[System.IO.File]::WriteAllText($srv,  $s,  $enc)
[System.IO.File]::WriteAllText($mn,   $m,  $enc)

Write-Host ''
Write-Host '===== 校验 =====' -ForegroundColor Cyan
Write-Host ('  看门狗函数: ' + $a.Contains('void gt_watchdog(void)'))
Write-Host ('  链路标记: ' + $a.Contains('g_gt_t_link_alive = 1'))
Write-Host ('  断开清标记: ' + $s.Contains('gt_link_state_changed(0)'))
Write-Host ('  任务调用: ' + $m.Contains('gt_watchdog();'))
Write-Host ''
Write-Host '完成。请重新编 SERVER 并烧到 GT。' -ForegroundColor Cyan
