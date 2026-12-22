<#
  GT 优化：T 链路不可用时缓存数据，恢复后自动补发

  背景：
    GT 双角色时，T 链路会周期性断开（约 10 秒一次）。
    之前改连接参数（0xC80 / latency 0）反而破坏了多连接，所以这次不动参数。

  做法：
    1. gt_forward_to_t 发现 T 链路不可用 → 把数据存入缓冲区
    2. T 链路恢复、拿到句柄后 → 自动把缓存补发出去
    3. 缓存上限 256 字节，超出丢弃并打印

  用法：
    powershell -ExecutionPolicy Bypass -File .\patch_GT_buffer.ps1
#>

$ErrorActionPreference = 'Stop'
$adv = 'D:\s\application\samples\products\sle_uart_1_vs_8\sle_uart_server\sle_uart_server_adv.c'

Write-Host '==============================================' -ForegroundColor Cyan
Write-Host ' GT：断链缓存 + 自动补发' -ForegroundColor Cyan
Write-Host '==============================================' -ForegroundColor Cyan

$a = [System.IO.File]::ReadAllText($adv, [System.Text.Encoding]::UTF8).Replace("`r`n","`n")

if ($a.Contains('gt_buf_flush')) {
    Write-Host '[跳过] 已经打过了' -ForegroundColor Yellow
    exit 0
}

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
Copy-Item -LiteralPath $adv -Destination ($adv + '.bak_buf_' + $stamp)

# ---------- A. 在 GT 代码块里加缓冲与补发 ----------
$oldA = @'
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
'@ -replace "`r`n","`n"

$newA = @'
/* ===== 断链缓存：T 不可用时先存起来，恢复后补发 ===== */
#define GT_BUF_SIZE   256
static uint8_t  g_gt_buf[GT_BUF_SIZE] = { 0 };
static uint16_t g_gt_buf_len = 0;

static void gt_buf_flush(void)
{
    ssapc_write_param_t param = { 0 };
    if ((g_gt_buf_len == 0) || (g_gt_t_conn == 0xFFFF) || (g_gt_t_handle == 0)) {
        return;
    }
    param.handle = g_gt_t_handle;
    param.type = SSAP_PROPERTY_TYPE_VALUE;
    param.data = g_gt_buf;
    param.data_len = g_gt_buf_len;
    (void)ssapc_write_req(0, g_gt_t_conn, &param);
    sample_at_log_print("[GT] flush %d buffered bytes\r\n", g_gt_buf_len);
    g_gt_buf_len = 0;
}

/* G 写来的数据 → 转给 T（T 不在时缓存） */
void gt_forward_to_t(const uint8_t *data, uint16_t len)
{
    ssapc_write_param_t param = { 0 };
    if ((len == 0) || (data == NULL)) {
        return;
    }
    if ((g_gt_t_conn == 0xFFFF) || (g_gt_t_handle == 0)) {
        /* T 链路暂时不可用 → 缓存，恢复后补发 */
        if ((uint32_t)g_gt_buf_len + len <= GT_BUF_SIZE) {
            (void)memcpy_s(g_gt_buf + g_gt_buf_len, GT_BUF_SIZE - g_gt_buf_len, data, len);
            g_gt_buf_len += len;
            sample_at_log_print("[GT] T down, buffered %d (total %d)\r\n", len, g_gt_buf_len);
        } else {
            sample_at_log_print("[GT] buffer full, drop %d\r\n", len);
        }
        return;
    }
    param.handle = g_gt_t_handle;
    param.type = SSAP_PROPERTY_TYPE_VALUE;
    param.data = (uint8_t *)data;
    param.data_len = len;
    (void)ssapc_write_req(0, g_gt_t_conn, &param);
    sample_at_log_print("[GT] G->T %d bytes (handle:0x%02x)\r\n", len, g_gt_t_handle);
    gt_buf_flush();
}
'@ -replace "`r`n","`n"

if (-not $a.Contains($oldA)) { Write-Host '[A] 转发函数锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($oldA, $newA)
Write-Host '[1/3] 已加入缓存与补发' -ForegroundColor Green

# ---------- B. 拿到 T 句柄后补发 ----------
$oldB = @'
    g_gt_t_handle = property->handle;
    g_gt_t_conn = conn_id;
    sample_at_log_print("[GT] T handle:0x%02x conn:%d\r\n", g_gt_t_handle, g_gt_t_conn);
'@ -replace "`r`n","`n"

$newB = @'
    g_gt_t_handle = property->handle;
    g_gt_t_conn = conn_id;
    sample_at_log_print("[GT] T handle:0x%02x conn:%d\r\n", g_gt_t_handle, g_gt_t_conn);
    /* 链路恢复：把断链期间缓存的数据补发出去 */
    gt_buf_flush();
'@ -replace "`r`n","`n"

if (-not $a.Contains($oldB)) { Write-Host '[B] 句柄回调锚点未找到' -ForegroundColor Red; exit 2 }
$a = $a.Replace($oldB, $newB)
Write-Host '[2/3] 句柄回调已补发' -ForegroundColor Green

# ---------- C. 需要在 gt_buf_flush 之前声明 gt_find_property_cbk 里调用的顺序 ----------
# gt_buf_flush 定义在 gt_forward_to_t 之前、gt_find_property_cbk 之后 ->
# 检查 gt_find_property_cbk 是否在 gt_forward_to_t 之前定义
$idxFind = $a.IndexOf('static void gt_find_property_cbk')
$idxFlush = $a.IndexOf('static void gt_buf_flush')
if ($idxFind -ge 0 -and $idxFlush -ge 0 -and $idxFind -lt $idxFlush) {
    Write-Host '[3/3] 顺序检查：find_property 在前，需要前置声明' -ForegroundColor Yellow
    $decl = 'static void gt_buf_flush(void);' + "`n" + "`n"
    $anchor = '/* 发现 T 的属性句柄 */' + "`n"
    if ($a.Contains($anchor)) {
        $a = $a.Replace($anchor, $decl + $anchor)
        Write-Host '      已加前置声明' -ForegroundColor Green
    }
} else {
    Write-Host '[3/3] 顺序检查：无需前置声明' -ForegroundColor Green
}

[System.IO.File]::WriteAllText($adv, $a, (New-Object System.Text.UTF8Encoding($false)))

Write-Host ''
Write-Host '===== 校验 =====' -ForegroundColor Cyan
Write-Host ('  缓存函数: ' + $a.Contains('gt_buf_flush'))
Write-Host ('  断链缓存: ' + $a.Contains('T down, buffered'))
Write-Host ('  句柄后补发: ' + ($a -match 'gt_buf_flush\(\);\n\s*\}\n\s*\n/\* 交换信息'))
Write-Host ''
Write-Host '完成。请重新编 SERVER 并烧到 GT。' -ForegroundColor Cyan
