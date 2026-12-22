<#
  T1 修正：任务循环改为周期唤醒，无链路时自动重扫

  问题：
    SLE_UART_SERVER_QUEUE_DELAY = 0xFFFFFFFF（永久等待）
    → 任务阻塞在消息队列，只有连接/断开事件才唤醒
    → 启动时如果没扫到 T2，T1 永远停摆（实测：只发心跳，无任何动作）

  改法：
    1. 队列等待改为有限超时（1 秒）
    2. 每次循环检查：没有出链路就重新扫描

  用法：
    powershell -ExecutionPolicy Bypass -File .\patch_t1_periodic_seek.ps1
#>

$ErrorActionPreference = 'Stop'
$mn = 'D:\s\application\samples\products\sle_uart_1_vs_8\sle_uart.c'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' T1：周期唤醒 + 自动重扫' -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$m = [System.IO.File]::ReadAllText($mn, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")

if ($m.Contains('periodic_seek_checked')) {
    Write-Host '[跳过] 已经打过了' -ForegroundColor Yellow
    exit 0
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
Copy-Item -LiteralPath $mn -Destination ($mn + '.bak_per_' + $stamp)
Write-Host '[1/3] 已备份' -ForegroundColor Green

# ---------- A：队列等待改为 1 秒 ----------
$oldA = "#define SLE_UART_SERVER_QUEUE_DELAY         0xFFFFFFFF`n"
$newA = "#define SLE_UART_SERVER_QUEUE_DELAY         1000   /* 1 秒超时，让任务能周期醒来做健康检查 */`n"
if (-not $m.Contains($oldA)) { Write-Host '[A] 队列延时锚点未找到' -ForegroundColor Red; exit 2 }
$m = $m.Replace($oldA, $newA)
Write-Host '[2/3] A 队列等待改为 1 秒' -ForegroundColor Green

# ---------- B：循环里加健康检查 ----------
$oldB = @"
        osal_msleep(SLE_UART_TASK_DURATION_MS);
    }
    sle_uart_server_delete_msgqueue();
"@ -replace "`r`n","`n"
$newB = @"
        /* periodic_seek_checked: 没有出链路就重新扫描（自愈） */
        if (g_t1_link_up == 0) {
            t1_rearm_seek();
        }
        osal_msleep(SLE_UART_TASK_DURATION_MS);
    }
    sle_uart_server_delete_msgqueue();
"@ -replace "`r`n","`n"
if (-not $m.Contains($oldB)) { Write-Host '[B] 循环锚点未找到' -ForegroundColor Red; exit 2 }
$m = $m.Replace($oldB, $newB)
Write-Host '[3/3] B 已加入周期健康检查' -ForegroundColor Green

[System.IO.File]::WriteAllText($mn, $m, (New-Object System.Text.UTF8Encoding($false)))

Write-Host ''
Write-Host '===== 校验 =====' -ForegroundColor Cyan
Write-Host ('  队列 1 秒超时: ' + $m.Contains('1000   /* 1 秒超时'))
Write-Host ('  周期健康检查: ' + $m.Contains('periodic_seek_checked'))
Write-Host ''
Write-Host '完成。请编 SERVER 并烧到 T1。' -ForegroundColor Cyan
