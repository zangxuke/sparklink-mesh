/**
 * Copyright (c) HiSilicon (Shanghai) Technologies Co., Ltd. 2023-2023. All rights reserved.
 *
 * Description: sle adv config for sle uart server. \n
 *
 * History: \n
 * 2023-07-17, Create file. \n
 */
#include "securec.h"
#include "errcode.h"
#include "osal_addr.h"
#include "product.h"
#include "sle_common.h"
#include "sle_uart_server.h"
#include "sle_device_discovery.h"
#include "sle_connection_manager.h"
#include "sle_errcode.h"
#include "osal_debug.h"
#include "osal_task.h"
#include "string.h"
#include "sle_uart_server_adv.h"
#include "bts_le_gap.h"
#include "sle_ssap_client.h"

/* 同批模块 MAC 相同时用此偏移区分，每块板编译不同值 */
#define NODE_ADDR_OFFSET   0x01

/* sle device name */
#define NAME_MAX_LENGTH 16
/* 连接调度间隔12.5ms，单位125us */
#define SLE_CONN_INTV_MIN_DEFAULT                 0x64
/* 连接调度间隔12.5ms，单位125us */
#define SLE_CONN_INTV_MAX_DEFAULT                 0x64
/* 连接调度间隔25ms，单位125us */
#define SLE_ADV_INTERVAL_MIN_DEFAULT              0xC8
/* 连接调度间隔25ms，单位125us */
#define SLE_ADV_INTERVAL_MAX_DEFAULT              0xC8
/* 超时时间5000ms，单位10ms */
#define SLE_CONN_SUPERVISION_TIMEOUT_DEFAULT      0x1F4
/* 超时时间4990ms，单位10ms */
#define SLE_CONN_MAX_LATENCY                      0x1F3
/* 广播发送功率 */
#define SLE_ADV_TX_POWER  10
/* 广播ID */
#define SLE_ADV_HANDLE_DEFAULT                    1
/* 最大广播数据长度 */
#define SLE_ADV_DATA_LEN_MAX                      251
/* 广播名称 */
static uint8_t sle_local_name[NAME_MAX_LENGTH] = "sle_uart_server";
#define SLE_SERVER_INIT_DELAY_MS    1000
#define sample_at_log_print(fmt, args...) osal_printk(fmt, ##args)
#define SLE_UART_SERVER_LOG "[sle uart server]"

static uint16_t sle_set_adv_local_name(uint8_t *adv_data, uint16_t max_len)
{
    errno_t ret;
    uint8_t index = 0;

    uint8_t *local_name = sle_local_name;
    uint8_t local_name_len = sizeof(sle_local_name) - 1;
    sample_at_log_print("%s local_name_len = %d\r\n", SLE_UART_SERVER_LOG, local_name_len);
    sample_at_log_print("%s local_name: ", SLE_UART_SERVER_LOG);
    for (uint8_t i = 0; i < local_name_len; i++) {
        sample_at_log_print("0x%02x ", local_name[i]);
    }
    sample_at_log_print("\r\n");
    adv_data[index++] = local_name_len + 1;
    adv_data[index++] = SLE_ADV_DATA_TYPE_COMPLETE_LOCAL_NAME;
    ret = memcpy_s(&adv_data[index], max_len - index, local_name, local_name_len);
    if (ret != EOK) {
        sample_at_log_print("%s memcpy fail\r\n", SLE_UART_SERVER_LOG);
        return 0;
    }
    return (uint16_t)index + local_name_len;
}

static uint16_t sle_set_adv_data(uint8_t *adv_data)
{
    size_t len = 0;
    uint16_t idx = 0;
    errno_t  ret = 0;

    len = sizeof(struct sle_adv_common_value);
    struct sle_adv_common_value adv_disc_level = {
        .length = len - 1,
        .type = SLE_ADV_DATA_TYPE_DISCOVERY_LEVEL,
        .value = SLE_ANNOUNCE_LEVEL_NORMAL,
    };
    ret = memcpy_s(&adv_data[idx], SLE_ADV_DATA_LEN_MAX - idx, &adv_disc_level, len);
    if (ret != EOK) {
        sample_at_log_print("%s adv_disc_level memcpy fail\r\n", SLE_UART_SERVER_LOG);
        return 0;
    }
    idx += len;

    len = sizeof(struct sle_adv_common_value);
    struct sle_adv_common_value adv_access_mode = {
        .length = len - 1,
        .type = SLE_ADV_DATA_TYPE_ACCESS_MODE,
        .value = 0,
    };
    ret = memcpy_s(&adv_data[idx], SLE_ADV_DATA_LEN_MAX - idx, &adv_access_mode, len);
    if (ret != EOK) {
        sample_at_log_print("%s adv_access_mode memcpy fail\r\n", SLE_UART_SERVER_LOG);
        return 0;
    }
    idx += len;

    return idx;
}

static uint16_t sle_set_scan_response_data(uint8_t *scan_rsp_data)
{
    uint16_t idx = 0;
    errno_t ret;
    size_t scan_rsp_data_len = sizeof(struct sle_adv_common_value);

    struct sle_adv_common_value tx_power_level = {
        .length = scan_rsp_data_len - 1,
        .type = SLE_ADV_DATA_TYPE_TX_POWER_LEVEL,
        .value = SLE_ADV_TX_POWER,
    };
    ret = memcpy_s(scan_rsp_data, SLE_ADV_DATA_LEN_MAX, &tx_power_level, scan_rsp_data_len);
    if (ret != EOK) {
        sample_at_log_print("%s sle scan response data memcpy fail\r\n", SLE_UART_SERVER_LOG);
        return 0;
    }
    idx += scan_rsp_data_len;

    /* set local name */
    idx += sle_set_adv_local_name(&scan_rsp_data[idx], SLE_ADV_DATA_LEN_MAX - idx);
    return idx;
}

static int sle_set_default_announce_param(void)
{
    errno_t ret;
    sle_announce_param_t param = {0};
    uint8_t index;
    unsigned char local_addr[SLE_ADDR_LEN] = { 0x01, 0x02, 0x03, 0x04, 0x05, 0x01 };

    /* 每个节点用芯片 MAC 派生唯一地址，避免所有节点地址相同导致只能连一台 */
    {
        bd_addr_t chip_addr = {0};
        errcode_t mac_ret = gap_ble_get_local_addr(&chip_addr);
        if (mac_ret == ERRCODE_SUCC) {
            local_addr[3] = chip_addr.addr[3];
            local_addr[4] = chip_addr.addr[4];
            local_addr[5] = chip_addr.addr[5];
        }
        /* 同 MAC 模块用编译期偏移区分（每块板烧不同值） */
        local_addr[5] ^= (uint8_t)NODE_ADDR_OFFSET;
        sample_at_log_print("%s node addr: mac_ret:0x%x offset:0x%02x tail:%02x%02x%02x\r\n",
            SLE_UART_SERVER_LOG, mac_ret, (uint8_t)NODE_ADDR_OFFSET,
            local_addr[3], local_addr[4], local_addr[5]);
    }
    param.announce_mode = SLE_ANNOUNCE_MODE_CONNECTABLE_SCANABLE;
    param.announce_handle = SLE_ADV_HANDLE_DEFAULT;
    param.announce_gt_role = SLE_ANNOUNCE_ROLE_T_CAN_NEGO;
    param.announce_level = SLE_ANNOUNCE_LEVEL_NORMAL;
    param.announce_channel_map = SLE_ADV_CHANNEL_MAP_DEFAULT;
    param.announce_interval_min = SLE_ADV_INTERVAL_MIN_DEFAULT;
    param.announce_interval_max = SLE_ADV_INTERVAL_MAX_DEFAULT;
    param.conn_interval_min = SLE_CONN_INTV_MIN_DEFAULT;
    param.conn_interval_max = SLE_CONN_INTV_MAX_DEFAULT;
    param.conn_max_latency = SLE_CONN_MAX_LATENCY;
    param.conn_supervision_timeout = SLE_CONN_SUPERVISION_TIMEOUT_DEFAULT;
    param.announce_tx_power = 18;
    param.own_addr.type = 0;
    ret = memcpy_s(param.own_addr.addr, SLE_ADDR_LEN, local_addr, SLE_ADDR_LEN);
    if (ret != EOK) {
        sample_at_log_print("%s sle_set_default_announce_param data memcpy fail\r\n", SLE_UART_SERVER_LOG);
        return 0;
    }
    sample_at_log_print("%s sle_uart_local addr: ", SLE_UART_SERVER_LOG);
    for (index = 0; index < SLE_ADDR_LEN; index++) {
        sample_at_log_print("0x%02x ", param.own_addr.addr[index]);
    }
    sample_at_log_print("\r\n");
    return sle_set_announce_param(param.announce_handle, &param);
}

static int sle_set_default_announce_data(void)
{
    errcode_t ret;
    uint8_t announce_data_len = 0;
    uint8_t seek_data_len = 0;
    sle_announce_data_t data = {0};
    uint8_t adv_handle = SLE_ADV_HANDLE_DEFAULT;
    uint8_t announce_data[SLE_ADV_DATA_LEN_MAX] = {0};
    uint8_t seek_rsp_data[SLE_ADV_DATA_LEN_MAX] = {0};
    uint8_t data_index = 0;

    announce_data_len = sle_set_adv_data(announce_data);
    data.announce_data = announce_data;
    data.announce_data_len = announce_data_len;

    sample_at_log_print("%s data.announce_data_len = %d\r\n", SLE_UART_SERVER_LOG, data.announce_data_len);
    sample_at_log_print("%s data.announce_data: ", SLE_UART_SERVER_LOG);
    for (data_index = 0; data_index<data.announce_data_len; data_index++) {
        sample_at_log_print("0x%02x ", data.announce_data[data_index]);
    }
    sample_at_log_print("\r\n");

    seek_data_len = sle_set_scan_response_data(seek_rsp_data);
    data.seek_rsp_data = seek_rsp_data;
    data.seek_rsp_data_len = seek_data_len;

    sample_at_log_print("%s data.seek_rsp_data_len = %d\r\n", SLE_UART_SERVER_LOG, data.seek_rsp_data_len);
    sample_at_log_print("%s data.seek_rsp_data: ", SLE_UART_SERVER_LOG);
    for (data_index = 0; data_index<data.seek_rsp_data_len; data_index++) {
        sample_at_log_print("0x%02x ", data.seek_rsp_data[data_index]);
    }
    sample_at_log_print("\r\n");

    ret = sle_set_announce_data(adv_handle, &data);
    if (ret == ERRCODE_SLE_SUCCESS) {
        sample_at_log_print("%s set announce data success.\r\n", SLE_UART_SERVER_LOG);
    } else {
        sample_at_log_print("%s set adv param fail.\r\n", SLE_UART_SERVER_LOG);
    }
    return ERRCODE_SLE_SUCCESS;
}

static void sle_announce_enable_cbk(uint32_t announce_id, errcode_t status)
{
    sample_at_log_print("%s sle announce enable callback id:%02x, state:%x\r\n", SLE_UART_SERVER_LOG, announce_id,
        status);
}

static void sle_announce_disable_cbk(uint32_t announce_id, errcode_t status)
{
    sample_at_log_print("%s sle announce disable callback id:%02x, state:%x\r\n", SLE_UART_SERVER_LOG, announce_id,
        status);
}

static void sle_announce_terminal_cbk(uint32_t announce_id)
{
    sample_at_log_print("%s sle announce terminal callback id:%02x\r\n", SLE_UART_SERVER_LOG, announce_id);
}

/* ================= T1 双角色逻辑 ================= */
#define T1_TARGET_TAIL   0x61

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

void t1_rearm_seek(void)
{
    g_t1_link_up = 0;
    t1_arm_seek();
    sample_at_log_print("[T1] rearm seek\r\n");
}

void t1_on_disconnect(void){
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

errcode_t sle_uart_announce_register_cbks(void){
    errcode_t ret = 0;
    sle_announce_seek_callbacks_t seek_cbks = {0};
    seek_cbks.announce_enable_cb = sle_announce_enable_cbk;
    seek_cbks.announce_disable_cb = sle_announce_disable_cbk;
    seek_cbks.announce_terminal_cb = sle_announce_terminal_cbk;
    seek_cbks.seek_result_cb = t1_seek_result_cbk;
    seek_cbks.seek_enable_cb = t1_seek_enable_cbk;
    ret = sle_announce_seek_register_callbacks(&seek_cbks);
    if (ret != ERRCODE_SLE_SUCCESS) {
        sample_at_log_print("%s sle_uart_announce_register_cbks,register_callbacks fail :%x\r\n",
            SLE_UART_SERVER_LOG, ret);
        return ret;
    }
    return ERRCODE_SLE_SUCCESS;
}

/* ================= GT 一体：client 侧（对 T） ================= */
#define GT_T_ADDR_TAIL   0x61

static uint16_t g_gt_t_conn   = 0xFFFF;   /* 我主动连的 T 的连接号 */
static uint16_t g_gt_t_handle = 0;        /* T 的可写属性句柄 */
static uint16_t g_gt_g_conn   = 0xFFFF;   /* G 连进来的连接号 */

static void gt_buf_flush(void);

/* 发现 T 的属性句柄 */
static void gt_find_property_cbk(uint8_t client_id, uint16_t conn_id,
    ssapc_find_property_result_t *property, errcode_t status)
{
    (void)client_id;
    if ((status != 0) || (property == NULL)) {
        return;
    }
    g_gt_t_handle = property->handle;
    g_gt_t_conn = conn_id;
    sample_at_log_print("[GT] T handle:0x%02x conn:%d\r\n", g_gt_t_handle, g_gt_t_conn);
    /* T 已就绪：现在开始广播，允许 G 接入 */
    (void)sle_uart_server_adv_init();    /* 链路恢复：把断链期间缓存的数据补发出去 */
    gt_buf_flush();
}

/* 交换信息完成后开始发现服务 */
static void gt_exchange_info_cbk(uint8_t client_id, uint16_t conn_id,
    ssap_exchange_info_t *param, errcode_t status)
{
    ssapc_find_structure_param_t find_param = { 0 };
    (void)param;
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
    (void)client_id;
    (void)conn_id;
    if ((status != 0) || (data == NULL) || (data->data_len == 0)) {
        return;
    }
    if (g_gt_g_conn == 0xFFFF) {
        return;
    }
    sample_at_log_print("[GT] T->G %d bytes\r\n", data->data_len);
    (void)sle_uart_server_notify_conn(g_gt_g_conn, data->data, data->data_len);
}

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

/* ===== 看门狗：链路标志卡死时强制重扫 ===== */
static volatile uint8_t g_gt_t_link_alive = 0;

void gt_link_state_changed(uint8_t up)
{
    g_gt_t_link_alive = up;
}

void gt_watchdog(void)
{
    static uint8_t idle_rounds = 0;
    static uint8_t first_call = 1;
    if (first_call != 0) {
        first_call = 0;
        sample_at_log_print("[GT] task loop alive\r\n");
    }
    if (g_gt_t_link_alive != 0) {
        idle_rounds = 0;
        return;
    }
    idle_rounds++;
    sample_at_log_print("[GT] wd tick %d\r\n", idle_rounds);
    if (idle_rounds < 3) {
        return;
    }
    idle_rounds = 0;
    sample_at_log_print("[GT] watchdog: no link, force rescan\r\n");
    t1_rearm_seek();
}
/* 连接建立时区分：T 链路 还是 G 链路（只记录，不做协议栈调用） */
void gt_on_conn_classified(uint16_t conn_id, const sle_addr_t *addr)
{
    if (addr->addr[5] == GT_T_ADDR_TAIL) {
        g_gt_t_conn = conn_id;
        g_gt_need_discover = 1;
        g_gt_t_link_alive = 1;
        sample_at_log_print("[GT] T link conn:%d (discover deferred)\r\n", conn_id);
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
errcode_t sle_uart_server_adv_init(void)
{
    errcode_t ret;
    /* GT_ORDER_GUARD：先连上 T 才广播，防止 G 抢先占用导致连不上 T */
    if (g_gt_t_link_alive == 0) {
        sample_at_log_print("[GT] wait T link, skip announce\r\n");
        return ERRCODE_SLE_SUCCESS;
    }
    sle_set_default_announce_param();    sle_set_default_announce_data();
    ret = sle_start_announce(SLE_ADV_HANDLE_DEFAULT);
    if (ret != ERRCODE_SLE_SUCCESS) {
        sample_at_log_print("%s sle_uart_server_adv_init,sle_start_announce fail :%x\r\n", SLE_UART_SERVER_LOG, ret);
        return ret;
    }
    return ERRCODE_SLE_SUCCESS;
}
