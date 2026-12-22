<#
  修复：GT 的 client 回调注册时机太晚

  问题：
    注册放在了 sle_uart_server_adv_init() 里，
    而 T1 设计里 adv_init 要"连上 T 之后"才被调用 → 注册太晚，
    导致 connect 回调里的 ssapc_exchange_info_req 无效，服务发现不触发。

  改法：
    在 sle_uart_server_init() 开头（enable_sle 之后）立即注册 client 回调。
    同时把 adv_init 里的那次调用去掉（避免重复注册）。

  用法：
    powershell -ExecutionPolicy Bypass -File .\fix_GT_register_early.ps1
#>

$ErrorActionPreference = 'Stop'
$dir = 'D:\s\application\samples\products\sle_uart_1_vs_8'
$adv = Join-Path $dir 'sle_uart_server\sle_uart_server_adv.c'
$srv = Join-Path $dir 'sle_uart_server\sle_uart_server.c'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' 修复：client 回调提前注册' -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$a = [System.IO.File]::ReadAllText($adv, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$s = [System.IO.File]::ReadAllText($srv, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")

if ($s.Contains('gt_register_client_cbks();') -and $s.Contains('/* GT 早期注册')) {
    Write-Host '[跳过] 已经改过了' -ForegroundColor Yellow
    exit 0
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
foreach ($p in @($adv,$srv)) { Copy-Item -LiteralPath $p -Destination ($p + '.bak_reg_' + $stamp) }

# ---------- A. adv.c：去掉 adv_init 里的注册 ----------
$oldA = @"
    errcode_t ret;
    gt_register_client_cbks();
    sle_set_default_announce_param();
"@ -replace "`r`n","`n"
$newA = @"
    errcode_t ret;
    sle_set_default_announce_param();
"@ -replace "`r`n","`n"
if ($a.Contains($oldA)) {
    $a = $a.Replace($oldA, $newA)
    Write-Host '[1/2] 已从 adv_init 移除注册' -ForegroundColor Green
} else {
    Write-Host '[1/2] adv_init 里没有该调用（可能已移除）' -ForegroundColor Yellow
}

# ---------- B. server.c：在 enable_sle 之后立即注册 ----------
$oldB = @"
    /* 使能SLE */
    if (enable_sle() != ERRCODE_SUCC) {
        sample_at_log_print("[SLE Server] sle enbale fail !\r\n");
        return -1;
    }
"@ -replace "`r`n","`n"
$newB = @"
    /* 使能SLE */
    if (enable_sle() != ERRCODE_SUCC) {
        sample_at_log_print("[SLE Server] sle enbale fail !\r\n");
        return -1;
    }

    /* GT 早期注册：client 回调必须在建立 T 链路之前就绪 */
    gt_register_client_cbks();
"@ -replace "`r`n","`n"
if (-not $s.Contains($oldB)) { Write-Host '[B] enable_sle 锚点未找到' -ForegroundColor Red; exit 2 }
$s = $s.Replace($oldB, $newB)
Write-Host '[2/2] 已在 server_init 中提前注册' -ForegroundColor Green

[System.IO.File]::WriteAllText($adv, $a, (New-Object System.Text.UTF8Encoding($false)))
[System.IO.File]::WriteAllText($srv, $s, (New-Object System.Text.UTF8Encoding($false)))

Write-Host ''
Write-Host '===== 校验 =====' -ForegroundColor Cyan
Write-Host ('  adv_init 里已移除: ' + (-not $a.Contains("    gt_register_client_cbks();`n    sle_set_default_announce_param();")))
Write-Host ('  server_init 里已加: ' + $s.Contains('/* GT 早期注册'))
Write-Host ''
Write-Host '完成。请重新编 SERVER。' -ForegroundColor Cyan
