<#
  修复：不在连接回调里调用 ssapc API（会阻塞协议栈线程，导致连接建立失败）

  现象：
    连接回调里立刻调用 ssapc_exchange_info_req()，
    导致连接从未进入 CONNECTED（无 [+] 日志），10 秒后超时断开。

  之前踩过的同类坑：
    在连接回调里 osal_msleep / 阻塞调用 → 协议栈线程被卡住 → 链路异常。

  改法：
    1. 连接回调只记录 conn_id 并置标志 g_gt_need_discover = 1
    2. 由 server 任务循环（每秒醒来）检测标志后再发起服务发现

  用法：
    powershell -ExecutionPolicy Bypass -File .\fix_GT_defer_discover.ps1
#>

$ErrorActionPreference = 'Stop'
$dir = 'D:\s\application\samples\products\sle_uart_1_vs_8'
$adv = Join-Path $dir 'sle_uart_server\sle_uart_server_adv.c'
$mn  = Join-Path $dir 'sle_uart.c'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' 修复：服务发现延后到任务线程' -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$a = [System.IO.File]::ReadAllText($adv, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$m = [System.IO.File]::ReadAllText($mn,  [System.Text.Encoding]::UTF8).Replace("`r`n","`n")

if ($a.Contains('gt_try_discover')) {
    Write-Host '[跳过] 已经打过了' -ForegroundColor Yellow
    exit 0
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
foreach ($p in @($adv,$mn)) { Copy-Item -LiteralPath $p -Destination ($p + '.bak_def_' + $stamp) }

# ---------- A. 连接回调里只置标志 ----------
$oldA = @'
/* 连接建立时区分：T 链路 还是 G 链路 */
void gt_on_conn_classified(uint16_t conn_id, const sle_addr_t *addr)
{
    if (addr->addr[5] == GT_T_ADDR_TAIL) {
        ssap_exchange_info_t info = { 0 };
        g_gt_t_conn = conn_id;
        info.mtu_size = 520;
        info.version = 1;
        (void)ssapc_exchange_info_req(1, conn_id, &info);
        sample_at_log_print("[GT] T link conn:%d, discover start\r\n", conn_id);
    } else {
        g_gt_g_conn = conn_id;
        sample_at_log_print("[GT] G link conn:%d\r\n", conn_id);
    }
}
'@ -replace "`r`n","`n"

$newA = @'
/* 待发现标志：由任务线程处理，避免在连接回调里调用协议栈 API */
static volatile uint8_t g_gt_need_discover = 0;

/* 由任务线程调用：对 T 链路发起服务发现 */
void gt_try_discover(void)
{
    ssap_exchange_info_t info = { 0 };
    if ((g_gt_need_discover == 0) || (g_gt_t_conn == 0xFFFF)) {
        return;
    }
    g_gt_need_discover = 0;
    info.mtu_size = 520;
    info.version = 1;
    (void)ssapc_exchange_info_req(1, g_gt_t_conn, &info);
    sample_at_log_print("[GT] discover start conn:%d\r\n", g_gt_t_conn);
}

/* 连接建立时区分：T 链路 还是 G 链路（只记录，不做协议栈调用） */
void gt_on_conn_classified(uint16_t conn_id, const sle_addr_t *addr)
{
    if (addr->addr[5] == GT_T_ADDR_TAIL) {
        g_gt_t_conn = conn_id;
        g_gt_need_discover = 1;
        sample_at_log_print("[GT] T link conn:%d (discover deferred)\r\n", conn_id);
    } else {
        g_gt_g_conn = conn_id;
        sample_at_log_print("[GT] G link conn:%d\r\n", conn_id);
    }
}
'@ -replace "`r`n","`n"

if (-not $a.Contains($oldA)) { Write-Host '[A] 分类函数锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($oldA, $newA)
Write-Host '[1/3] 连接回调已改为只置标志' -ForegroundColor Green

# 头文件声明
$advh = Join-Path $dir 'sle_uart_server\sle_uart_server_adv.h'
$ah = [System.IO.File]::ReadAllText($advh, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
if (-not $ah.Contains('gt_try_discover')) {
    $anchor = 'void gt_on_conn_classified(uint16_t conn_id, const sle_addr_t *addr);' + "`n"
    if ($ah.Contains($anchor)) {
        $ah = $ah.Replace($anchor, $anchor + 'void gt_try_discover(void);' + "`n")
        [System.IO.File]::WriteAllText($advh, $ah, (New-Object System.Text.UTF8Encoding($false)))
        Write-Host '[2/3] 头文件已声明 gt_try_discover' -ForegroundColor Green
    }
}

# ---------- B. 任务循环里调用 ----------
$oldB = @'
        /* periodic_seek_checked: 没有出链路就重新扫描（自愈） */
        if (g_t1_link_up == 0) {
            t1_rearm_seek();
        }
'@ -replace "`r`n","`n"

$newB = @'
        /* 服务发现在任务线程执行，避免阻塞协议栈 */
        gt_try_discover();
        /* periodic_seek_checked: 没有出链路就重新扫描（自愈） */
        if (g_t1_link_up == 0) {
            t1_rearm_seek();
        }
'@ -replace "`r`n","`n"

if (-not $m.Contains($oldB)) { Write-Host '[B] 任务循环锚点未找到' -ForegroundColor Red; exit 2 }
$m = $m.Replace($oldB, $newB)

if (-not $m.Contains('#include "sle_uart_server_adv.h"')) {
    Write-Host '[B] 缺少 adv 头文件引用' -ForegroundColor Yellow
}

[System.IO.File]::WriteAllText($adv, $a, (New-Object System.Text.UTF8Encoding($false)))
[System.IO.File]::WriteAllText($mn,  $m, (New-Object System.Text.UTF8Encoding($false)))

Write-Host '[3/3] 任务循环已加入发现调用' -ForegroundColor Green
Write-Host ''
Write-Host '===== 校验 =====' -ForegroundColor Cyan
Write-Host ('  延迟标志: ' + $a.Contains('g_gt_need_discover'))
Write-Host ('  任务调用: ' + $m.Contains('gt_try_discover();'))
Write-Host ('  回调里无 ssapc: ' + (-not ($a -match 'gt_on_conn_classified[\s\S]{0,400}ssapc_exchange_info_req')))
Write-Host ''
Write-Host '完成。请重新编 SERVER 并烧到 GT。' -ForegroundColor Cyan
