<#
  GT 顺序守卫：T 没连上之前不许广播

  问题：
    GT 一开机就广播 ...62，G 会抢先连进来（或者 T 连不上），
    导致"先出后入"顺序被破坏，链路周期性断开。

  改法：
    1. sle_uart_server_adv_init() 开头检查：没有 T 链路就跳过广播
    2. 拿到 T 的服务句柄后，再启动广播

  前置：D:\s 必须是 GT 版本（gt_snapshot_good）

  用法：
    powershell -ExecutionPolicy Bypass -File .\patch_GT_order_guard.ps1
#>

$ErrorActionPreference = 'Stop'
$adv = 'D:\s\application\samples\products\sle_uart_1_vs_8\sle_uart_server\sle_uart_server_adv.c'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' GT：顺序守卫（T 未连上不广播）' -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$a = [System.IO.File]::ReadAllText($adv, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")

if (-not $a.Contains('gt_try_discover')) {
    Write-Host '[终止] 当前不是 GT 源码，请先恢复 gt_snapshot_good' -ForegroundColor Red
    exit 3
}
if ($a.Contains('GT_ORDER_GUARD')) {
    Write-Host '[跳过] 已经打过了' -ForegroundColor Yellow
    exit 0
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
Copy-Item -LiteralPath $adv -Destination ($adv + '.bak_guard_' + $stamp)

# ---------- A. adv_init 开头加守卫 ----------
$oldA = "errcode_t sle_uart_server_adv_init(void)`n{`n    errcode_t ret;`n    sle_set_default_announce_param();`n"
$newA = @"
errcode_t sle_uart_server_adv_init(void)
{
    errcode_t ret;
    /* GT_ORDER_GUARD：先连上 T 才广播，防止 G 抢先占用导致连不上 T */
    if (g_gt_t_link_alive == 0) {
        sample_at_log_print("[GT] wait T link, skip announce\r\n");
        return ERRCODE_SLE_SUCCESS;
    }
    sle_set_default_announce_param();
"@ -replace "`r`n","`n"

if (-not $a.Contains($oldA)) { Write-Host '[A] adv_init 锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($oldA, $newA)

# ---------- B. 拿到 T 句柄后启动广播 ----------
$oldB = "    sample_at_log_print(`"[GT] T handle:0x%02x conn:%d\r\n`", g_gt_t_handle, g_gt_t_conn);`n"
$newB = @"
    sample_at_log_print("[GT] T handle:0x%02x conn:%d\r\n", g_gt_t_handle, g_gt_t_conn);
    /* T 已就绪：现在开始广播，允许 G 接入 */
    (void)sle_uart_server_adv_init();
"@ -replace "`r`n","`n"

if (-not $a.Contains($oldB)) { Write-Host '[B] 句柄打印锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($oldB, $newB)

[System.IO.File]::WriteAllText($adv, $a, (New-Object System.Text.UTF8Encoding($false)))

Write-Host '[完成] 顺序守卫已加入' -ForegroundColor Green
Write-Host ''
Write-Host ('  守卫存在: ' + $a.Contains('GT_ORDER_GUARD'))
Write-Host ('  句柄后广播: ' + ([regex]::Matches($a,'sle_uart_server_adv_init\(\);')).Count + ' 处调用')
Write-Host ''
Write-Host '完成。请重新编 SERVER 并烧到 GT。' -ForegroundColor Cyan
