/**
 * Copyright (c) HiSilicon (Shanghai) Technologies Co., Ltd. 2023-2023. All rights reserved.
 *
 * Description: SLE uart sample of client. \n
 *
 * History: \n
 * 2023-04-03, Create file. \n
 */
#include "common_def.h"
#include "soc_osal.h"
#include "securec.h"
#include "product.h"
#include "bts_le_gap.h"

#include "sle_device_discovery.h"
#include "sle_connection_manager.h"
#include "sle_uart_client.h"
#define SLE_MTU_SIZE_DEFAULT            520
#define SLE_SEEK_INTERVAL_DEFAULT       100
#define SLE_SEEK_WINDOW_DEFAULT         100
#define UUID_16BIT_LEN                  2
#define UUID_128BIT_LEN                 16
#define SLE_UART_TASK_DELAY_MS          1000
#define SLE_UART_WAIT_SLE_CORE_READY_MS 5000
#define SLE_UART_RECV_CNT               1000
#define SLE_UART_LOW_LATENCY_2K         2000
#ifndef SLE_UART_SERVER_NAME
#define SLE_UART_SERVER_NAME            "sle_uart_server"
#endif
#define SLE_UART_CLIENT_LOG             "[sle uart client]"
#define SLE_UART_CLIENT_MAX_CON         8
/* 目标节点数：连满后停止扫描，避免广播报告刷屏 */
#define SLE_UART_TARGET_NODES           3
static ssapc_find_service_result_t g_sle_uart_find_service_result = { 0 };
static sle_announce_seek_callbacks_t g_sle_uart_seek_cbk = { 0 };
static sle_connection_callbacks_t g_sle_uart_connect_cbk = { 0 };
static ssapc_callbacks_t g_sle_uart_ssapc_cbk = { 0 };
static sle_addr_t g_sle_uart_remote_addr = {0};

/* G 的连接顺序：先 T2(...61)，再 T1(...62) */
static const uint8_t g_target_seq[2] = { 0x61, 0x62 };
static uint8_t g_target_pos = 0;
ssapc_write_param_t g_sle_uart_send_param = { 0 };

/* 每个连接的服务句柄（G 同时连多台时必须分开保存） */
static uint16_t g_handle_tbl[SLE_UART_CLIENT_MAX_CON] = {0};

uint8_t sle_uart_client_get_target_pos(void)
{
    return g_target_pos;
}

uint16_t sle_uart_client_get_handle(uint16_t conn_id){
    if (conn_id < SLE_UART_CLIENT_MAX_CON) {
        return g_handle_tbl[conn_id];
    }
    return g_sle_uart_send_param.handle;
}
uint16_t g_sle_uart_conn_id[SLE_UART_CLIENT_MAX_CON] = { 0 };
uint16_t g_sle_uart_conn_num = 0;
/* 轮询：刚断开的节点地址，暂时跳过，避免立刻连回同一台 */
static sle_addr_t g_poll_skip_addr = { 0 };
static uint8_t    g_poll_skip_valid = 0;
uint32_t          g_poll_skip_ticks = 0;
/* 已连接节点地址表：避免对已连接节点重复发起连接 */
static sle_addr_t g_conn_addr[SLE_UART_CLIENT_MAX_CON] = {0};
static uint8_t    g_conn_addr_num = 0;
ssapc_write_param_t *get_g_sle_uart_send_param(void)
{
    return &g_sle_uart_send_param;
}

static uint8_t addr_equal(const sle_addr_t *x, const sle_addr_t *y)
{
    return (uint8_t)((x->addr[0] == y->addr[0]) && (x->addr[4] == y->addr[4]) && (x->addr[5] == y->addr[5]));
}

static uint8_t conn_addr_has(const sle_addr_t *addr)
{
    uint8_t i;
    if (addr == NULL) {
        return 0;
    }
    for (i = 0; i < g_conn_addr_num; i++) {
        if (addr_equal(&g_conn_addr[i], addr)) {
            return 1;
        }
    }
    return 0;
}

static void conn_addr_add(const sle_addr_t *addr)
{
    if ((addr == NULL) || conn_addr_has(addr) || (g_conn_addr_num >= SLE_UART_CLIENT_MAX_CON)) {
        return;
    }
    g_conn_addr[g_conn_addr_num] = *addr;
    g_conn_addr_num++;
    osal_printk("%s [CONN] add addr ...%02x%02x, total:%d\r\n",
        SLE_UART_CLIENT_LOG, addr->addr[4], addr->addr[5], g_conn_addr_num);
}

static void conn_addr_del(const sle_addr_t *addr)
{
    uint8_t i;
    uint8_t j;
    if (addr == NULL) {
        return;
    }
    for (i = 0; i < g_conn_addr_num; i++) {
        if (addr_equal(&g_conn_addr[i], addr)) {
            for (j = i; (uint8_t)(j + 1) < g_conn_addr_num; j++) {
                g_conn_addr[j] = g_conn_addr[j + 1];
            }
            g_conn_addr_num--;
            osal_printk("%s [CONN] del addr ...%02x%02x, total:%d\r\n",
                SLE_UART_CLIENT_LOG, addr->addr[4], addr->addr[5], g_conn_addr_num);
            break;
        }
    }
}

/* 主动断开当前节点，轮询下一台 */
void sle_uart_client_poll_switch(void)
{
    if (g_sle_uart_conn_num == 0) {
        return;
    }
    osal_printk("%s poll: rotate to next node\r\n", SLE_UART_CLIENT_LOG);
    (void)memcpy_s(&g_poll_skip_addr, sizeof(sle_addr_t), &g_sle_uart_remote_addr, sizeof(sle_addr_t));
    g_poll_skip_valid = 1;
    g_poll_skip_ticks = 0;
    (void)sle_disconnect_all_remote_device();
}
errcode_t sle_uart_start_scan(void)
{
    sle_seek_param_t param = { 0 };
    param.own_addr_type = 0;
    param.filter_duplicates = 0;
    param.seek_filter_policy = 0;
    param.seek_phys = 1;
    param.seek_type[0] = 1;
    param.seek_interval[0] = SLE_SEEK_INTERVAL_DEFAULT;
    param.seek_window[0] = SLE_SEEK_WINDOW_DEFAULT;
    sle_set_seek_param(&param);
    return sle_start_seek();
}

static void sle_uart_client_sample_sle_enable_cbk(errcode_t status)
{
    osal_printk("sle enable: %d.\r\n", status);
    sle_uart_client_init(sle_uart_notification_cb, sle_uart_indication_cb);
    sle_uart_start_scan();
}

static void sle_uart_client_sample_seek_enable_cbk(errcode_t status)
{
    osal_printk("%s [DIAG] seek_enable status:%d\r\n", SLE_UART_CLIENT_LOG, status);
}

static void sle_uart_client_sample_seek_result_info_cbk(sle_seek_result_info_t *seek_result_data)
{
	/* 降噪：扫描广播太多，注释掉避免占满串口 */
	/* osal_printk("sle_sample_seek_result_info_cbk  [...]\n", ...); */
    /* osal_printk("sle_sample_seek_result_info_cbk %s\r\n", seek_result_data->data); */
    if (seek_result_data != NULL) {
        if (conn_addr_has(&seek_result_data->addr)) {
            return;
        }
        if (g_poll_skip_valid && (g_poll_skip_ticks < 10) &&
            (g_poll_skip_addr.addr[0] == seek_result_data->addr.addr[0]) &&
            (g_poll_skip_addr.addr[4] == seek_result_data->addr.addr[4]) &&
            (g_poll_skip_addr.addr[5] == seek_result_data->addr.addr[5])) {
            return;
        }
        if (g_sle_uart_conn_num < SLE_UART_CLIENT_MAX_CON) {
            /* ONLY_GT_MODE：只连 GT（0x62），叶子节点由 GT 负责 */
            if (seek_result_data->addr.addr[5] == g_target_seq[1]) {
                osal_printk("%s target hit ...%02x, connecting (links:%d)\r\n",
                    SLE_UART_CLIENT_LOG, seek_result_data->addr.addr[5], g_sle_uart_conn_num);                (void)memcpy_s(&g_sle_uart_remote_addr, sizeof(sle_addr_t), &seek_result_data->addr, sizeof(sle_addr_t));
                { errcode_t st = sle_stop_seek(); osal_printk("%s [DIAG] stop_seek ret:0x%x\r\n", SLE_UART_CLIENT_LOG, st); }
            }
        }
    }
}

static void sle_uart_client_sample_seek_disable_cbk(errcode_t status)
{
    errcode_t cret;
    osal_printk("%s [DIAG] seek_disable status:%d\r\n", SLE_UART_CLIENT_LOG, status);
    if (status == 0) {
        cret = sle_connect_remote_device(&g_sle_uart_remote_addr);
        osal_printk("%s [DIAG] connect_remote_device ret:0x%x (conn_num:%d)\r\n",
            SLE_UART_CLIENT_LOG, cret, g_sle_uart_conn_num);
    }
}

static void sle_uart_client_sample_seek_cbk_register(void)
{
    g_sle_uart_seek_cbk.sle_enable_cb = sle_uart_client_sample_sle_enable_cbk;
    g_sle_uart_seek_cbk.seek_enable_cb = sle_uart_client_sample_seek_enable_cbk;
    g_sle_uart_seek_cbk.seek_result_cb = sle_uart_client_sample_seek_result_info_cbk;
    g_sle_uart_seek_cbk.seek_disable_cb = sle_uart_client_sample_seek_disable_cbk;
    sle_announce_seek_register_callbacks(&g_sle_uart_seek_cbk);
}

static void sle_uart_client_sample_connect_state_changed_cbk(uint16_t conn_id, const sle_addr_t *addr,
                                                             sle_acb_state_t conn_state, sle_pair_state_t pair_state,
                                                             sle_disc_reason_t disc_reason)
{
    unused(pair_state);
    osal_printk("%s conn state changed disc_reason:0x%x\r\n", SLE_UART_CLIENT_LOG, disc_reason);
    if (conn_state == SLE_ACB_STATE_CONNECTED) {
        osal_printk("%s SLE_ACB_STATE_CONNECTED\r\n", SLE_UART_CLIENT_LOG);
        g_sle_uart_conn_id[g_sle_uart_conn_num] = conn_id;
        ssap_exchange_info_t info = {0};
        info.mtu_size = SLE_MTU_SIZE_DEFAULT;
        info.version = 1;
        ssapc_exchange_info_req(1, g_sle_uart_conn_id[g_sle_uart_conn_num], &info);
        g_sle_uart_conn_num++;
        conn_addr_add(addr);
        if (g_target_pos < 2) {
            g_target_pos++;
        }
        /* 连上后继续扫描下一个目标 */
        if ((g_target_pos < 2) && (g_sle_uart_conn_num < SLE_UART_CLIENT_MAX_CON)) {
            /* 不在回调里阻塞：交给任务线程周期重扫 */
            osal_printk("%s next target ...%02x (task will rescan)\r\n",
                SLE_UART_CLIENT_LOG, g_target_seq[g_target_pos]);
        }
        if (g_sle_uart_conn_num >= SLE_UART_TARGET_NODES) {
            (void)sle_stop_seek();
            osal_printk("%s all %d nodes connected, stop seek\r\n", SLE_UART_CLIENT_LOG, SLE_UART_TARGET_NODES);
        }    } else if (conn_state == SLE_ACB_STATE_NONE) {
        osal_printk("%s SLE_ACB_STATE_NONE\r\n", SLE_UART_CLIENT_LOG);
    } else if (conn_state == SLE_ACB_STATE_DISCONNECTED) {
        osal_printk("%s SLE_ACB_STATE_DISCONNECTED\r\n", SLE_UART_CLIENT_LOG);
        if (g_sle_uart_conn_num > 0) {
            g_sle_uart_conn_num--;
        }
        conn_addr_del(addr);
        sle_uart_start_scan();
    } else {
        osal_printk("%s status error\r\n", SLE_UART_CLIENT_LOG);
    }
    {
        errcode_t sret = sle_start_seek();
        osal_printk("%s [DIAG] start_seek ret:0x%x (conn_num:%d)\r\n",
            SLE_UART_CLIENT_LOG, sret, g_sle_uart_conn_num);
    }
}

void  sle_uart_client_sample_pair_complete_cbk(uint16_t conn_id, const sle_addr_t *addr, errcode_t status)
{
    osal_printk("%s pair complete conn_id:%d, addr:%02x***%02x%02x\n", SLE_UART_CLIENT_LOG, conn_id,
                addr->addr[0], addr->addr[4], addr->addr[5]);
    if (status == 0) {
        ssap_exchange_info_t info = {0};
        info.mtu_size = SLE_MTU_SIZE_DEFAULT;
        info.version = 1;
        ssapc_exchange_info_req(0,  g_sle_uart_conn_id[g_sle_uart_conn_num], &info);
    }
}

static void sle_uart_client_sample_connect_cbk_register(void)
{
    g_sle_uart_connect_cbk.connect_state_changed_cb = sle_uart_client_sample_connect_state_changed_cbk;
    g_sle_uart_connect_cbk.pair_complete_cb =  sle_uart_client_sample_pair_complete_cbk;
    sle_connection_register_callbacks(&g_sle_uart_connect_cbk);
}

static void sle_uart_client_sample_exchange_info_cbk(uint8_t client_id, uint16_t conn_id, ssap_exchange_info_t *param,
                                                     errcode_t status)
{
    osal_printk("%s exchange_info_cbk,pair complete client id:%d status:%d\r\n",
                SLE_UART_CLIENT_LOG, client_id, status);
    osal_printk("%s exchange mtu, mtu size: %d, version: %d.\r\n", SLE_UART_CLIENT_LOG,
                param->mtu_size, param->version);
    ssapc_find_structure_param_t find_param = { 0 };
    find_param.type = SSAP_FIND_TYPE_PROPERTY;
    find_param.start_hdl = 1;
    find_param.end_hdl = 0xFFFF;
    ssapc_find_structure(0, conn_id, &find_param);
}

static void sle_uart_client_sample_find_structure_cbk(uint8_t client_id, uint16_t conn_id,
                                                      ssapc_find_service_result_t *service,
                                                      errcode_t status)
{
    osal_printk("%s find structure cbk client: %d conn_id:%d status: %d \r\n", SLE_UART_CLIENT_LOG,
                client_id, conn_id, status);
    osal_printk("%s find structure start_hdl:[0x%02x], end_hdl:[0x%02x], uuid len:%d\r\n", SLE_UART_CLIENT_LOG,
                service->start_hdl, service->end_hdl, service->uuid.len);
    g_sle_uart_find_service_result.start_hdl = service->start_hdl;
    g_sle_uart_find_service_result.end_hdl = service->end_hdl;
    memcpy_s(&g_sle_uart_find_service_result.uuid, sizeof(sle_uuid_t), &service->uuid, sizeof(sle_uuid_t));
}

static void sle_uart_client_sample_find_property_cbk(uint8_t client_id, uint16_t conn_id,
                                                     ssapc_find_property_result_t *property, errcode_t status)
{
    osal_printk("%s sle_uart_client_sample_find_property_cbk, client id: %d, conn id: %d, operate ind: %d, "
                "descriptors count: %d status:%d property->handle %d\r\n", SLE_UART_CLIENT_LOG,
                client_id, conn_id, property->operate_indication,
                property->descriptors_count, status, property->handle);
    g_sle_uart_send_param.handle = property->handle;
    if (conn_id < SLE_UART_CLIENT_MAX_CON) {
        g_handle_tbl[conn_id] = property->handle;
    }    g_sle_uart_send_param.type = SSAP_PROPERTY_TYPE_VALUE;
}

static void sle_uart_client_sample_find_structure_cmp_cbk(uint8_t client_id, uint16_t conn_id,
                                                          ssapc_find_structure_result_t *structure_result,
                                                          errcode_t status)
{
    unused(conn_id);
    osal_printk("%s sle_uart_client_sample_find_structure_cmp_cbk,client id:%d status:%d type:%d uuid len:%d \r\n",
                SLE_UART_CLIENT_LOG, client_id, status, structure_result->type, structure_result->uuid.len);
}

static void sle_uart_client_sample_write_cfm_cb(uint8_t client_id, uint16_t conn_id,
                                                ssapc_write_result_t *write_result, errcode_t status)
{
    osal_printk("%s sle_uart_client_sample_write_cfm_cb, conn_id:%d client id:%d status:%d handle:%02x type:%02x\r\n",
                SLE_UART_CLIENT_LOG, conn_id, client_id, status, write_result->handle, write_result->type);
}

static void sle_uart_client_sample_ssapc_cbk_register(ssapc_notification_callback notification_cb,
                                                      ssapc_notification_callback indication_cb)
{
    g_sle_uart_ssapc_cbk.exchange_info_cb = sle_uart_client_sample_exchange_info_cbk;
    g_sle_uart_ssapc_cbk.find_structure_cb = sle_uart_client_sample_find_structure_cbk;
    g_sle_uart_ssapc_cbk.ssapc_find_property_cbk = sle_uart_client_sample_find_property_cbk;
    g_sle_uart_ssapc_cbk.find_structure_cmp_cb = sle_uart_client_sample_find_structure_cmp_cbk;
    g_sle_uart_ssapc_cbk.write_cfm_cb = sle_uart_client_sample_write_cfm_cb;
    g_sle_uart_ssapc_cbk.notification_cb = notification_cb;
    g_sle_uart_ssapc_cbk.indication_cb = indication_cb;
    ssapc_register_callbacks(&g_sle_uart_ssapc_cbk);
}


void sle_uart_client_init(ssapc_notification_callback notification_cb, ssapc_indication_callback indication_cb)
{
    (void)osal_msleep(1000); /* 延时5s，等待SLE初始化完毕 */
    osal_printk("[SLE Client] try enable.\r\n");
    sle_uart_client_sample_seek_cbk_register();
    sle_uart_client_sample_connect_cbk_register();
    sle_uart_client_sample_ssapc_cbk_register(notification_cb, indication_cb);
    if (enable_sle() != ERRCODE_SUCC) {
        osal_printk("[SLE Client] sle enbale fail !\r\n");
    }
}