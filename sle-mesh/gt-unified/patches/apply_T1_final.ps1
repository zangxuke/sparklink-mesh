<#
  T1 固件：一次性改造脚本（合并全部 6 项修改）

  从"干净 server 源码"直接生成 T1 双角色固件，不再依赖补丁链。

  改造内容：
    ① 扫描前设置扫描参数（否则 sle_start_seek 返回 0x80006004）
    ② 初始化只注册扫描回调，不注册广播回调（避免被锁成 T 角色）
    ③ 初始化先扫描，连上 T2 后才注册 SSAP 服务 + 开广播
    ④ 扫描回调带"只连一次"保护 + 停止扫描（避免连接风暴）
    ⑤ SSAP 服务只注册一次（避免句柄累积导致对端发现失败 0xee）
    ⑥ 断开后延迟重连（不在回调里直接调协议栈）

  使用前提：源码为干净 server（可用 restore_server_plain.ps1 恢复）
  用法：
    powershell -ExecutionPolicy Bypass -File .\apply_T1_final.ps1 -Target 0x61
#>

param(
    [int]$Target = 0x61
)

$ErrorActionPreference = 'Stop'
$dir  = 'D:\s\application\samples\products\sle_uart_1_vs_8'
$adv  = Join-Path $dir 'sle_uart_server\sle_uart_server_adv.c'
$srv  = Join-Path $dir 'sle_uart_server\sle_uart_server.c'
$hdr  = Join-Path $dir 'sle_uart_server\sle_uart_server.h'
$mn   = Join-Path $dir 'sle_uart.c'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' T1 固件：一次性改造' -ForegroundColor Cyan
Write-Host (' 目标地址尾字节: 0x{0:x2}' -f $Target) -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$a = [System.IO.File]::ReadAllText($adv, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$s = [System.IO.File]::ReadAllText($srv, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$h = [System.IO.File]::ReadAllText($hdr, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")
$m = [System.IO.File]::ReadAllText($mn,  [System.Text.Encoding]::UTF8).Replace("`r`n","`n")

if ($a.Contains('t1_seek_result_cbk')) {
    Write-Host '[跳过] 已经改造过了' -ForegroundColor Yellow
    exit 0
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
foreach ($p in @($adv,$srv,$hdr,$mn)) { Copy-Item -LiteralPath $p -Destination ($p + '.bak_t1f_' + $stamp) }
Write-Host '[1/6] 已备份四个文件' -ForegroundColor Green

# ================= ① adv.c 头文件 =================
$old = '#include "sle_device_discovery.h"' + "`n"
$new = '#include "sle_device_discovery.h"' + "`n" + '#include "sle_connection_manager.h"' + "`n"
if (-not $a.Contains($old)) { Write-Host '[①] 头文件锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($old, $new)

# ================= ② adv.c 新增 T1 逻辑 =================
$old = "errcode_t sle_uart_announce_register_cbks(void)`n"
$new = @"
/* ================= T1 双角色逻辑 ================= */
#define T1_TARGET_TAIL   $('0x{0:x2}' -f $Target)

uint8_t g_t1_link_up = 0;

static void t1_arm_seek(void)
{
    sle_seek_param_t param = { 0 };
    param.own_addr_type = 0;
    param.filter_duplicates = 0;
    param.seek_filter_policy = 0;
    param.seek_phys = 1;
    param.seek_type[0] = 1;
    param.seek_interval[0] = 100;
    param.seek_window[0] = 100;
    (void)sle_set_seek_param(&param);
    (void)sle_start_seek();
}

static void t1_seek_result_cbk(sle_seek_result_info_t *data)
{
    if (data == NULL) {
        return;
    }
    if (g_t1_link_up) {
        return;
    }
    if (data->addr.addr[5] == T1_TARGET_TAIL) {
        errcode_t cret;
        g_t1_link_up = 1;
        (void)sle_stop_seek();
        cret = sle_connect_remote_device(&data->addr);
        sample_at_log_print("[T1] target hit, connect ret:0x%x\r\n", cret);
        if (cret != ERRCODE_SLE_SUCCESS) {
            g_t1_link_up = 0;
        }
    }
}

static void t1_seek_enable_cbk(errcode_t status)
{
    sample_at_log_print("[T1] seek enable status:%d\r\n", status);
}

void t1_on_disconnect(void)
{
    g_t1_link_up = 0;
    sample_at_log_print("[T1] link down\r\n");
}

errcode_t t1_seek_register_only(void)
{
    sle_announce_seek_callbacks_t cbks = {0};
    cbks.seek_result_cb = t1_seek_result_cbk;
    cbks.seek_enable_cb = t1_seek_enable_cbk;
    return sle_announce_seek_register_callbacks(&cbks);
}

errcode_t sle_uart_announce_register_cbks(void)
"@ -replace "`r`n","`n"
if (-not $a.Contains($old)) { Write-Host '[②] 回调插入锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($old, $new)

# ================= ③ adv.c 注册扫描回调 =================
$old = "    seek_cbks.announce_terminal_cb = sle_announce_terminal_cbk;`n"
$new = "    seek_cbks.announce_terminal_cb = sle_announce_terminal_cbk;`n    seek_cbks.seek_result_cb = t1_seek_result_cbk;`n    seek_cbks.seek_enable_cb = t1_seek_enable_cbk;`n"
if (-not $a.Contains($old)) { Write-Host '[③] 注册锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($old, $new)
Write-Host '[2/6] adv.c 已改造' -ForegroundColor Green

# ================= ④ server.c 导出服务注册 =================
$old = "errcode_t sle_uart_server_init(ssaps_read_request_callback ssaps_read_callback, ssaps_write_request_callback`n"
$new = @"
/* 供任务线程在连上目标后再注册服务 */
errcode_t sle_uart_server_add_service(void)
{
    return sle_uart_server_add();
}

errcode_t sle_uart_server_init(ssaps_read_request_callback ssaps_read_callback, ssaps_write_request_callback
"@ -replace "`r`n","`n"
if (-not $s.Contains($old)) { Write-Host '[④] 服务导出锚点未找到' -ForegroundColor Red; exit 2 }
$s = $s.Replace($old, $new)

# ================= ⑤ server.c 初始化改为"先扫描" =================
$old = "    ret = sle_uart_announce_register_cbks();`n"
$new = "    ret = t1_seek_register_only();`n"
if (-not $s.Contains($old)) { Write-Host '[⑤a] 注册回调锚点未找到' -ForegroundColor Red; exit 2 }
$s = $s.Replace($old, $new)

$old = "    ret = sle_uart_server_add();`n"
$new = "    /* T1：SSAP 服务延后到连上目标后再注册 */`n"
if (-not $s.Contains($old)) { Write-Host '[⑤b] 服务注册锚点未找到' -ForegroundColor Red; exit 2 }
$s = $s.Replace($old, $new)

$old = "    ret = sle_uart_server_adv_init();`n"
$new = @"
    /* T1：先设置扫描参数，再开始扫描 */
    {
        sle_seek_param_t sp = { 0 };
        sp.own_addr_type = 0;
        sp.filter_duplicates = 0;
        sp.seek_filter_policy = 0;
        sp.seek_phys = 1;
        sp.seek_type[0] = 1;
        sp.seek_interval[0] = 100;
        sp.seek_window[0] = 100;
        (void)sle_set_seek_param(&sp);
    }
    ret = sle_start_seek();
    sample_at_log_print("%s [T1] seek started ret:0x%x\r\n", SLE_UART_SERVER_LOG, ret);
"@ -replace "`r`n","`n"
if (-not $s.Contains($old)) { Write-Host '[⑤c] 广播初始化锚点未找到' -ForegroundColor Red; exit 2 }
$s = $s.Replace($old, $new)

# ================= ⑥ server.c 断开时清标志 =================
$old = "    } else if (conn_state == SLE_ACB_STATE_DISCONNECTED) {`n        sle_conn_del(conn_id);`n"
$new = "    } else if (conn_state == SLE_ACB_STATE_DISCONNECTED) {`n        sle_conn_del(conn_id);`n        t1_on_disconnect();`n"
if (-not $s.Contains($old)) { Write-Host '[⑥] 断开锚点未找到' -ForegroundColor Red; exit 2 }
$s = $s.Replace($old, $new)
Write-Host '[3/6] server.c 已改造' -ForegroundColor Green

# ================= ⑦ 头文件声明 =================
$old = "void sle_uart_server_register_msg(sle_uart_server_msg_queue sle_uart_server_msg);`n"
$new = "void sle_uart_server_register_msg(sle_uart_server_msg_queue sle_uart_server_msg);`n" +
      "errcode_t sle_uart_server_add_service(void);`n" +
      "errcode_t t1_seek_register_only(void);`n" +
      "void t1_on_disconnect(void);`n"
if (-not $h.Contains($old)) { Write-Host '[⑦] 头文件锚点未找到' -ForegroundColor Red; exit 2 }
$h = $h.Replace($old, $new)
Write-Host '[4/6] 头文件已更新' -ForegroundColor Green

# ================= ⑧ sle_uart.c 任务：一次性注册服务 + 注册广播回调 + 开广播 =================
$old = "static void *sle_uart_server_task(const char *arg)`n"
$new = "/* T1：服务只注册一次 */`nstatic uint8_t g_service_added = 0;`n`nstatic void *sle_uart_server_task(const char *arg)`n"
if (-not $m.Contains($old)) { Write-Host '[⑧a] 任务锚点未找到' -ForegroundColor Red; exit 2 }
$m = $m.Replace($old, $new)

$old = "                    ret = sle_start_announce(SLE_ADV_HANDLE_DEFAULT);`n"
$new = @"
                    /* 先确保服务已注册，再注册广播回调，最后开广播 */
                    if (!g_service_added) {
                        if (sle_uart_server_add_service() == ERRCODE_SLE_SUCCESS) {
                            g_service_added = 1;
                        } else {
                            osal_printk("%s add service fail, will retry\r\n", SLE_UART_SERVER_LOG);
                        }
                    }
                    (void)sle_uart_announce_register_cbks();
                    ret = sle_uart_server_adv_init();
"@ -replace "`r`n","`n"
if (-not $m.Contains($old)) { Write-Host '[⑧b] 开广播锚点未找到' -ForegroundColor Red; exit 2 }
$m = $m.Replace($old, $new)
Write-Host '[5/6] sle_uart.c 已改造' -ForegroundColor Green

$enc = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($adv, $a, $enc)
[System.IO.File]::WriteAllText($srv, $s, $enc)
[System.IO.File]::WriteAllText($hdr, $h, $enc)
[System.IO.File]::WriteAllText($mn,  $m, $enc)

Write-Host ''
Write-Host '===== 校验 =====' -ForegroundColor Cyan
Write-Host ('  ① 扫描参数（adv）      : ' + $a.Contains('sle_seek_param_t param'))
Write-Host ('  ② 只注册扫描回调        : ' + $a.Contains('t1_seek_register_only'))
Write-Host ('  ③ 只连一次              : ' + $a.Contains('g_t1_link_up'))
Write-Host ('  ④ 初始化先扫描          : ' + $s.Contains('[T1] seek started'))
Write-Host ('  ⑤ 服务延后注册          : ' + $s.Contains('sle_uart_server_add_service(void)'))
Write-Host ('  ⑥ 断开清标志            : ' + $s.Contains('t1_on_disconnect();'))
Write-Host ('  ⑦ 服务只注册一次        : ' + $m.Contains('g_service_added'))
Write-Host ('  ⑧ 连接后注册服务+广播   : ' + ($m.Contains('sle_uart_server_add_service()') -and $m.Contains('ret = sle_uart_server_adv_init();')))
Write-Host ''
Write-Host '[6/6] 完成。请编 SERVER 并烧到 T1。' -ForegroundColor Cyan
