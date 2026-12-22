<#
  GT 一体补丁：让 GT 同时具备 server（对 G）与 client（对 T）两套能力，并互相转发

  依赖：先跑完
    restore_server_plain.ps1
    apply_T1_final.ps1
    patch_t1_reconnect.ps1
    patch_t1_periodic_seek.ps1

  改动：
    1. adv.c  ：新增 GT client 栈（发现 T 的服务、写数据给 T、收 T 的通知）
    2. server.c：新增「通知指定连接」函数；连接建立时区分 T 链路 / G 链路
    3. sle_uart.c：server 收到 G 的写入后，转发给 T
    4. 两个头文件补声明

  用法：
    powershell -ExecutionPolicy Bypass -File .\patch_GT_forward.ps1
#>

$ErrorActionPreference = 'Stop'
$dir = 'D:\s\application\samples\products\sle_uart_1_vs_8'
$adv = Join-Path $dir 'sle_uart_server\sle_uart_server_adv.c'
$advh = Join-Path $dir 'sle_uart_server\sle_uart_server_adv.h'
$srv = Join-Path $dir 'sle_uart_server\sle_uart_server.c'
$srvh = Join-Path $dir 'sle_uart_server\sle_uart_server.h'
$mn  = Join-Path $dir 'sle_uart.c'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' GT 一体：双栈 + 双向转发' -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$a  = [System.IO.File]::ReadAllText($adv,  [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$ah = [System.IO.File]::ReadAllText($advh, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$s  = [System.IO.File]::ReadAllText($srv,  [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$sh = [System.IO.File]::ReadAllText($srvh, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$m  = [System.IO.File]::ReadAllText($mn,   [System.Text.Encoding]::UTF8).Replace("`r`n","`n")

if ($a.Contains('gt_register_client_cbks')) {
    Write-Host '[跳过] 已经打过了' -ForegroundColor Yellow
    exit 0
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
foreach ($p in @($adv,$advh,$srv,$srvh,$mn)) { Copy-Item -LiteralPath $p -Destination ($p + '.bak_gt_' + $stamp) }
Write-Host '[1/6] 已备份' -ForegroundColor Green

# ============ A. adv.c：加 include ============
$oldA = '#include "bts_le_gap.h"' + "`n"
$newA = '#include "bts_le_gap.h"' + "`n" + '#include "sle_ssap_client.h"' + "`n"
if (-not $a.Contains($oldA)) { Write-Host '[A] include 锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($oldA, $newA)
Write-Host '[2/6] A include 已加' -ForegroundColor Green

# ============ B. adv.c：插入 GT 双栈代码 ============
$gtBlock = @'
/* ================= GT 一体：client 侧（对 T） ================= */
#define GT_T_ADDR_TAIL   0x61

static uint16_t g_gt_t_conn   = 0xFFFF;   /* 我主动连的 T 的连接号 */
static uint16_t g_gt_t_handle = 0;        /* T 的可写属性句柄 */
static uint16_t g_gt_g_conn   = 0xFFFF;   /* G 连进来的连接号 */

/* 发现 T 的属性句柄 */
static void gt_find_property_cbk(uint8_t client_id, uint16_t conn_id,
    ssapc_find_property_result_t *property, errcode_t status)
{
    unused(client_id);
    if ((status != 0) || (property == NULL)) {
        return;
    }
    g_gt_t_handle = property->handle;
    g_gt_t_conn = conn_id;
    sample_at_log_print("[GT] T handle:0x%02x conn:%d\r\n", g_gt_t_handle, g_gt_t_conn);
}

/* 交换信息完成后开始发现服务 */
static void gt_exchange_info_cbk(uint8_t client_id, uint16_t conn_id,
    ssap_exchange_info_t *param, errcode_t status)
{
    ssapc_find_structure_param_t find_param = { 0 };
    unused(param);
    if (status != 0) {
        return;
    }
    find_param.type = SSAP_FIND_TYPE_PROPERTY;
    find_param.start_hdl = 1;
    find_param.end_hdl = 0xFFFF;
    (void)ssapc_find_structure(client_id, conn_id, &find_param);
}

/* T 发来的数据 → 转给 G */
static void gt_notification_cbk(uint8_t client_id, uint16_t conn_id,
    ssapc_handle_value_t *data, errcode_t status)
{
    unused(client_id);
    unused(conn_id);
    if ((status != 0) || (data == NULL) || (data->data_len == 0)) {
        return;
    }
    if (g_gt_g_conn == 0xFFFF) {
        return;
    }
    sample_at_log_print("[GT] T->G %d bytes\r\n", data->data_len);
    (void)sle_uart_server_notify_conn(g_gt_g_conn, data->data, data->data_len);
}

/* G 写来的数据 → 转给 T */
void gt_forward_to_t(const uint8_t *data, uint16_t len)
{
    ssapc_write_param_t param = { 0 };
    if ((g_gt_t_conn == 0xFFFF) || (g_gt_t_handle == 0) || (len == 0) || (data == NULL)) {
        return;
    }
    param.handle = g_gt_t_handle;
    param.type = SSAP_PROPERTY_TYPE_VALUE;
    param.data = (uint8_t *)data;
    param.data_len = len;
    (void)ssapc_write_req(0, g_gt_t_conn, &param);
    sample_at_log_print("[GT] G->T %d bytes (handle:0x%02x)\r\n", len, g_gt_t_handle);
}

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

/* 注册 client 回调 */
void gt_register_client_cbks(void)
{
    static ssapc_callbacks_t cbk = { 0 };
    cbk.exchange_info_cb = gt_exchange_info_cbk;
    cbk.ssapc_find_property_cbk = gt_find_property_cbk;
    cbk.notification_cb = gt_notification_cbk;
    cbk.indication_cb = gt_notification_cbk;
    (void)ssapc_register_callbacks(&cbk);
    sample_at_log_print("[GT] client cbks registered\r\n");
}

'@ -replace "`r`n","`n"

$oldB = 'errcode_t sle_uart_server_adv_init(void)' + "`n"
$newB = $gtBlock + $oldB
if (-not $a.Contains($oldB)) { Write-Host '[B] adv_init 锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($oldB, $newB)
Write-Host '[3/6] B GT 双栈代码已插入' -ForegroundColor Green

# ============ C. adv.c：adv_init 里注册 client 回调 ============
$oldC = @"
    errcode_t ret;
    sle_set_default_announce_param();
"@ -replace "`r`n","`n"
$newC = @"
    errcode_t ret;
    gt_register_client_cbks();
    sle_set_default_announce_param();
"@ -replace "`r`n","`n"
if (-not $a.Contains($oldC)) { Write-Host '[C] adv_init 函数体锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($oldC, $newC)
Write-Host '[4/6] C client 回调注册已加' -ForegroundColor Green

# ============ D. adv.h：声明 ============
$oldD = 'errcode_t t1_seek_register_only(void);' + "`n"
$newD = $oldD + 'void gt_register_client_cbks(void);' + "`n" + 'void gt_forward_to_t(const uint8_t *data, uint16_t len);' + "`n" + 'void gt_on_conn_classified(uint16_t conn_id, const sle_addr_t *addr);' + "`n"
if (-not $ah.Contains($oldD)) { Write-Host '[D] adv.h 锚点未找到' -ForegroundColor Red; exit 2 }
$ah = $ah.Replace($oldD, $newD)

# ============ E. server.h：声明通知函数 ============
$oldE = 'uint16_t get_connect_id(void);' + "`n"
$newE = $oldE + 'errcode_t sle_uart_server_notify_conn(uint16_t conn_id, const uint8_t *data, uint16_t len);' + "`n"
if (-not $sh.Contains($oldE)) { Write-Host '[E] server.h 锚点未找到' -ForegroundColor Red; exit 2 }
$sh = $sh.Replace($oldE, $newE)

# ============ F. server.c：新增通知函数 ============
$fnNotify = @'

/* GT 一体：向指定连接发通知（转发用） */
errcode_t sle_uart_server_notify_conn(uint16_t conn_id, const uint8_t *data, uint16_t len)
{
    ssaps_ntf_ind_t param = { 0 };
    uint8_t buf[512] = { 0 };
    if ((data == NULL) || (len == 0)) {
        return ERRCODE_SLE_FAIL;
    }
    if (len > sizeof(buf)) {
        len = sizeof(buf);
    }
    if (memcpy_s(buf, sizeof(buf), data, len) != EOK) {
        return ERRCODE_SLE_FAIL;
    }
    param.handle = g_property_handle;
    param.type = SSAP_PROPERTY_TYPE_VALUE;
    param.value = buf;
    param.value_len = len;
    return ssaps_notify_indicate(g_server_id, conn_id, &param);
}
'@ -replace "`r`n","`n"

$oldF = @"
    return ssaps_notify_indicate(g_server_id, g_sle_conn_hdl, &param);
}
"@ -replace "`r`n","`n"
if (-not $s.Contains($oldF)) { Write-Host '[F] notify 函数锚点未找到' -ForegroundColor Red; exit 2 }
$s = $s.Replace($oldF, $oldF + $fnNotify)
Write-Host '[5/6] F 通知函数已加' -ForegroundColor Green

# ============ G. server.c：连接回调里分类 ============
$oldG = @"
        g_sle_conn_hdl = conn_id;
        sle_conn_add(conn_id);
"@ -replace "`r`n","`n"
$newG = @"
        g_sle_conn_hdl = conn_id;
        sle_conn_add(conn_id);
        gt_on_conn_classified(conn_id, addr);
"@ -replace "`r`n","`n"
if (-not $s.Contains($oldG)) { Write-Host '[G] 连接回调锚点未找到' -ForegroundColor Red; exit 2 }
$s = $s.Replace($oldG, $newG)

# ============ H. sle_uart.c：写入后转发 ============
$oldH = @"
        uapi_uart_write(CONFIG_SLE_UART_BUS, (uint8_t *)write_cb_para->value, write_cb_para->length, 0);
"@ -replace "`r`n","`n"
$newH = @"
        uapi_uart_write(CONFIG_SLE_UART_BUS, (uint8_t *)write_cb_para->value, write_cb_para->length, 0);
        /* GT 一体：把 G 写来的数据转发给 T */
        gt_forward_to_t((const uint8_t *)write_cb_para->value, (uint16_t)write_cb_para->length);
"@ -replace "`r`n","`n"
if (-not $m.Contains($oldH)) { Write-Host '[H] 写入回调锚点未找到' -ForegroundColor Red; exit 2 }
$m = $m.Replace($oldH, $newH)

$enc = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($adv,  $a,  $enc)
[System.IO.File]::WriteAllText($advh, $ah, $enc)
[System.IO.File]::WriteAllText($srv,  $s,  $enc)
[System.IO.File]::WriteAllText($srvh, $sh, $enc)
[System.IO.File]::WriteAllText($mn,   $m,  $enc)

Write-Host '[6/6] 全部写入完成' -ForegroundColor Green
Write-Host ''
Write-Host '===== 校验 =====' -ForegroundColor Cyan
Write-Host ('  GT client 注册   : ' + $a.Contains('gt_register_client_cbks'))
Write-Host ('  T 句柄发现        : ' + $a.Contains('gt_find_property_cbk'))
Write-Host ('  G->T 转发         : ' + $a.Contains('gt_forward_to_t'))
Write-Host ('  T->G 转发         : ' + $a.Contains('sle_uart_server_notify_conn'))
Write-Host ('  连接分类          : ' + $s.Contains('gt_on_conn_classified'))
Write-Host ('  写入回调已挂转发  : ' + $m.Contains('gt_forward_to_t'))
Write-Host ''
Write-Host '完成。下一步：set_node_offset -Offset 0x01，然后编 SERVER。' -ForegroundColor Cyan
