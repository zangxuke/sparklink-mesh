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
#include "sle_errcode.h"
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
/* 目标节点数：M4 双连常备——同时保持到 B1(首选) 与 B2(备选) 两条链路，主链断了直接改 conn，不再重扫建链 */
#define SLE_UART_TARGET_NODES           2
static ssapc_find_service_result_t g_sle_uart_find_service_result = { 0 };
static sle_announce_seek_callbacks_t g_sle_uart_seek_cbk = { 0 };
static sle_connection_callbacks_t g_sle_uart_connect_cbk = { 0 };
static ssapc_callbacks_t g_sle_uart_ssapc_cbk = { 0 };
static sle_addr_t g_sle_uart_remote_addr = {0};

/* 上游节点尾地址宏见 sle_uart_client.h（SLE_UPSTREAM_TAIL / SLE_UPSTREAM_TAIL2） */
/* 首选长时间扫不到才允许连备选 */
volatile uint8_t g_client_allow_backup = 0;
/* Tr：只连 B3 的 T 侧（0x64），无备用目标 */
static uint8_t g_target_pos = 0;
ssapc_write_param_t g_sle_uart_send_param = { 0 };

/* M4：conn_id → 对端尾字节映射，用于按"首选/备选"选路 */
#define CLIENT_CONN_TBL   16
static uint8_t g_conn_tail_tbl[CLIENT_CONN_TBL] = { 0 };

/* M5：RSSI 快判（交接包 fast_link 移植）——50ms 轮询对端 RSSI，连续异常即改走备连 */
#define CLIENT_RSSI_LOW_DBM      (-78)
#define CLIENT_RSSI_LOW_CONSEC   3
#define CLIENT_RSSI_MISS_CONSEC  2
#define CLIENT_RSSI_OK_CONSEC    2
#define CLIENT_RSSI_EMA_ALPHA    45
static uint8_t g_conn_dead[CLIENT_CONN_TBL] = { 0 };
static uint8_t g_conn_rssi_valid[CLIENT_CONN_TBL] = { 0 };
static int16_t g_conn_rssi_ema[CLIENT_CONN_TBL] = { 0 };
static uint8_t g_conn_miss[CLIENT_CONN_TBL] = { 0 };
static uint8_t g_conn_low[CLIENT_CONN_TBL] = { 0 };
static uint8_t g_conn_good[CLIENT_CONN_TBL] = { 0 };
static uint8_t g_conn_rssi_req[CLIENT_CONN_TBL] = { 0 };
#define CLIENT_RSSI_SKIP_TAIL  0x65

/* M6：双向心跳——20ms 一次探测，连续 3 次没回音即判死（约 60ms，突破监督超时下限） */
#define CLIENT_HB_PING       0xA5
#define CLIENT_HB_PONG       0xA6
#define CLIENT_HB_MISS_MAX   4
#define CLIENT_HB_ENABLE     0     /* M7：空口心跳关闭，改用本地指标轮询 */
#define CLIENT_HB_SKIP_TAIL  0x65
static uint8_t g_conn_hb_wait[CLIENT_CONN_TBL] = { 0 };
static uint8_t g_conn_hb_miss[CLIENT_CONN_TBL] = { 0 };
static uint8_t g_conn_pong[CLIENT_CONN_TBL] = { 0 };
static uint8_t g_conn_pong_pending[CLIENT_CONN_TBL] = { 0 };

static void client_conn_mark_dead(uint16_t conn_id, const char *why);

static void client_send_on_conn(uint16_t conn_id, uint8_t byte)
{
    ssapc_write_param_t w = { 0 };
    uint16_t h = sle_uart_client_get_handle(conn_id);
    if (h == 0) {
        return;
    }
    w.handle = h;
    w.type = SSAP_PROPERTY_TYPE_VALUE;
    w.data = &byte;
    w.data_len = 1;
    (void)ssapc_write_req(0, conn_id, &w);
}

/* 返回 1 表示这帧是心跳、已消费 */
uint8_t sle_uart_client_hb_on_rx(uint16_t conn_id, uint8_t *data, uint16_t len)
{
#if CLIENT_HB_ENABLE
    if ((len != 1) || (data == NULL)) {
        return 0;
    }
    if ((data[0] != CLIENT_HB_PING) && (data[0] != CLIENT_HB_PONG)) {
        return 0;
    }
    if (conn_id < CLIENT_CONN_TBL) {
        if (data[0] == CLIENT_HB_PONG) {
            g_conn_pong[conn_id] = 1;
        } else {
            g_conn_pong_pending[conn_id] = 1;   /* 回调上下文只做标记，由 20ms 任务回 pong */
        }
    }
    return 1;
#else
    (void)conn_id;
    (void)data;
    (void)len;
    return 0;
#endif
}

void sle_uart_client_hb_tick(void)
{
    uint8_t ping = CLIENT_HB_PING;

    for (uint16_t i = 0; i < CLIENT_CONN_TBL; i++) {
        if ((g_conn_tail_tbl[i] == 0) || (g_conn_tail_tbl[i] == CLIENT_HB_SKIP_TAIL) ||
            (sle_uart_client_get_handle(i) == 0)) {
            g_conn_hb_wait[i] = 0;
            g_conn_hb_miss[i] = 0;
            continue;
        }
        if (g_conn_hb_wait[i] != 0) {
            if (g_conn_pong[i] != 0) {
                g_conn_hb_miss[i] = 0;
                if (g_conn_dead[i] != 0) {
                    g_conn_dead[i] = 0;
                    osal_printk("[FAST] conn:%d (...%02x) recovered by heartbeat\r\n",
                        i, g_conn_tail_tbl[i]);
                }
            } else if (g_conn_hb_miss[i] < 0xFF) {
                g_conn_hb_miss[i]++;
                if (g_conn_hb_miss[i] == CLIENT_HB_MISS_MAX) {
                    client_conn_mark_dead(i, "hb_timeout");
                }
            }
        }
        g_conn_pong[i] = 0;
        g_conn_hb_wait[i] = 1;
        if (g_conn_pong_pending[i] != 0) {
            uint8_t pong = CLIENT_HB_PONG;
            g_conn_pong_pending[i] = 0;
            client_send_on_conn(i, pong);
        }
        client_send_on_conn(i, ping);
    }
}

uint16_t sle_uart_client_conn_by_tail(uint8_t tail)
{
    uint16_t i;
    if (tail == 0) {
        return 0xFFFF;
    }
    for (i = 0; i < CLIENT_CONN_TBL; i++) {
        if ((g_conn_tail_tbl[i] == tail) && (g_conn_dead[i] == 0)) {
            return i;
        }
    }
    return 0xFFFF;
}

static void client_conn_mark_dead(uint16_t conn_id, const char *why)
{
    if ((conn_id >= CLIENT_CONN_TBL) || (g_conn_dead[conn_id] != 0) || (g_conn_tail_tbl[conn_id] == 0)) {
        return;
    }
    g_conn_dead[conn_id] = 1;
    g_conn_good[conn_id] = 0;
    osal_printk("[FAST] conn:%d (...%02x) dead (%s) ema:%d miss:%d low:%d\r\n",
        conn_id, g_conn_tail_tbl[conn_id], why, (int)(g_conn_rssi_ema[conn_id] / 10),
        g_conn_miss[conn_id], g_conn_low[conn_id]);
}

/* 每 50ms 由独立任务调用：查一次本地链路指标，等同交接包的 iwpriv get_rssi 轮询 */
void sle_uart_client_rssi_poll(void)
{
    static uint8_t sec_cnt = 0;

    for (uint16_t i = 0; i < CLIENT_CONN_TBL; i++) {
        if ((g_conn_tail_tbl[i] == 0) || (g_conn_tail_tbl[i] == CLIENT_RSSI_SKIP_TAIL)) {
            g_conn_rssi_req[i] = 0;
            continue;
        }
        /* 上一拍发了请求、这一拍回调还没到 → 拿不到指标 */
        if (g_conn_rssi_req[i] != 0) {
            g_conn_rssi_req[i] = 0;
            if (g_conn_miss[i] < 0xFF) {
                g_conn_miss[i]++;
            }
            if (g_conn_miss[i] >= CLIENT_RSSI_MISS_CONSEC) {
                client_conn_mark_dead(i, "metric_missing");
            }
        }
        if (sle_read_remote_device_rssi(i) == ERRCODE_SLE_SUCCESS) {
            g_conn_rssi_req[i] = 1;
        } else {
            if (g_conn_miss[i] < 0xFF) {
                g_conn_miss[i]++;
            }
            if (g_conn_miss[i] >= CLIENT_RSSI_MISS_CONSEC) {
                client_conn_mark_dead(i, "poll_fail");
            }
        }
    }
    if (++sec_cnt >= 20) {          /* 每秒一行 */
        sec_cnt = 0;
        for (uint16_t i = 0; i < CLIENT_CONN_TBL; i++) {
            if (g_conn_tail_tbl[i] != 0) {
                osal_printk("[RSSI] conn:%d ...%02x ema:%d miss:%d dead:%d\r\n",
                    i, g_conn_tail_tbl[i], (int)(g_conn_rssi_ema[i] / 10), g_conn_miss[i], g_conn_dead[i]);
            }
        }
    }
}

static void sle_uart_client_read_rssi_cbk(uint16_t conn_id, int8_t rssi, errcode_t status)
{
    if ((conn_id >= CLIENT_CONN_TBL) || (g_conn_tail_tbl[conn_id] == 0)) {
        return;
    }
    if (status != 0) {
        if (g_conn_miss[conn_id] < 0xFF) {
            g_conn_miss[conn_id]++;
        }
        g_conn_good[conn_id] = 0;
        if (g_conn_miss[conn_id] >= CLIENT_RSSI_MISS_CONSEC) {
            client_conn_mark_dead(conn_id, "rssi_unavailable");
        }
        return;
    }
    g_conn_miss[conn_id] = 0;
    if (g_conn_rssi_valid[conn_id] == 0) {
        g_conn_rssi_ema[conn_id] = (int16_t)rssi * 10;
        g_conn_rssi_valid[conn_id] = 1;
    } else {
        g_conn_rssi_ema[conn_id] = (int16_t)(((int32_t)g_conn_rssi_ema[conn_id] * (100 - CLIENT_RSSI_EMA_ALPHA) +
                                              (int32_t)rssi * 10 * CLIENT_RSSI_EMA_ALPHA) / 100);
    }
    if (g_conn_rssi_ema[conn_id] <= (CLIENT_RSSI_LOW_DBM * 10)) {
        if (g_conn_low[conn_id] < 0xFF) {
            g_conn_low[conn_id]++;
        }
        g_conn_good[conn_id] = 0;
        if (g_conn_low[conn_id] >= CLIENT_RSSI_LOW_CONSEC) {
            client_conn_mark_dead(conn_id, "rssi_low");
        }
    } else {
        g_conn_low[conn_id] = 0;
        if (g_conn_good[conn_id] < 0xFF) {
            g_conn_good[conn_id]++;
        }
        if ((g_conn_good[conn_id] >= CLIENT_RSSI_OK_CONSEC) && (g_conn_dead[conn_id] != 0)) {
            g_conn_dead[conn_id] = 0;
            osal_printk("[FAST] conn:%d (...%02x) recovered ema:%d\r\n",
                conn_id, g_conn_tail_tbl[conn_id], (int)(g_conn_rssi_ema[conn_id] / 10));
        }
    }
}

/* 业务活动连接：首选在则用首选，否则用备选；都没有返回 0xFFFF */
uint16_t sle_uart_client_active_conn(void)
{
    uint16_t c = sle_uart_client_conn_by_tail(SLE_UPSTREAM_TAIL);
    if (c != 0xFFFF) {
        return c;
    }
    if (SLE_UPSTREAM_TAIL2 != 0xFF) {
        c = sle_uart_client_conn_by_tail(SLE_UPSTREAM_TAIL2);
    }
    return c;
}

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
    /* init done by task */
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
            uint8_t tail = seek_result_data->addr.addr[5];
            uint8_t is_pref  = (uint8_t)(tail == SLE_UPSTREAM_TAIL);
            uint8_t is_back  = (uint8_t)((SLE_UPSTREAM_TAIL2 != 0xFF) && (tail == SLE_UPSTREAM_TAIL2));
            if (is_pref || is_back) {
                osal_printk("%s target hit ...%02x (%s), connecting (links:%d)\r\n",
                    SLE_UART_CLIENT_LOG, tail, is_pref ? "primary" : "BACKUP", g_sle_uart_conn_num);                (void)memcpy_s(&g_sle_uart_remote_addr, sizeof(sle_addr_t), &seek_result_data->addr, sizeof(sle_addr_t));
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
        g_client_allow_backup = 1;      /* M4：双连常备，备选目标始终可连 */
        if (conn_id < CLIENT_CONN_TBL) {
            g_conn_tail_tbl[conn_id] = addr->addr[5];
            g_conn_dead[conn_id] = 0;
            g_conn_rssi_valid[conn_id] = 0;
            g_conn_miss[conn_id] = 0;
            g_conn_low[conn_id] = 0;
            g_conn_good[conn_id] = 0;
            g_conn_pong_pending[conn_id] = 0;
            g_conn_pong[conn_id] = 0;
            g_conn_hb_miss[conn_id] = 0;
            g_conn_hb_wait[conn_id] = 0;
            osal_printk("%s [CONN] conn:%d -> tail:%02x\r\n", SLE_UART_CLIENT_LOG, conn_id, addr->addr[5]);
        }
        g_sle_uart_conn_id[g_sle_uart_conn_num] = conn_id;
        ssap_exchange_info_t info = {0};
        info.mtu_size = SLE_MTU_SIZE_DEFAULT;
        info.version = 1;
        ssapc_exchange_info_req(0, g_sle_uart_conn_id[g_sle_uart_conn_num], &info);
        g_sle_uart_conn_num++;
        conn_addr_add(addr);
        if (g_target_pos < 2) {
            g_target_pos++;
        }
        /* M4：还没连满就立刻重新起扫，把第二条链路也建起来（双连常备） */
        if (g_sle_uart_conn_num < SLE_UART_TARGET_NODES) {
            osal_printk("%s next target, rearm seek (conn_num:%d)\r\n",
                SLE_UART_CLIENT_LOG, g_sle_uart_conn_num);
            sle_uart_start_scan();
        }
        if (g_sle_uart_conn_num >= SLE_UART_TARGET_NODES) {
            (void)sle_stop_seek();
            osal_printk("%s all %d nodes connected, stop seek\r\n", SLE_UART_CLIENT_LOG, SLE_UART_TARGET_NODES);
        }    } else if (conn_state == SLE_ACB_STATE_NONE) {
        osal_printk("%s SLE_ACB_STATE_NONE\r\n", SLE_UART_CLIENT_LOG);
    } else if (conn_state == SLE_ACB_STATE_DISCONNECTED) {
        osal_printk("%s SLE_ACB_STATE_DISCONNECTED\r\n", SLE_UART_CLIENT_LOG);
        if (conn_id < CLIENT_CONN_TBL) {
            g_conn_tail_tbl[conn_id] = 0;   /* M4：该连接已失效，业务立刻回落到另一条 */
            g_conn_dead[conn_id] = 0;
            g_conn_rssi_valid[conn_id] = 0;
            g_conn_miss[conn_id] = 0;
            g_conn_low[conn_id] = 0;
            g_conn_good[conn_id] = 0;
            g_conn_pong_pending[conn_id] = 0;
            g_conn_pong[conn_id] = 0;
            g_conn_hb_miss[conn_id] = 0;
            g_conn_hb_wait[conn_id] = 0;
        }
        if (g_sle_uart_conn_num > 0) {
            g_sle_uart_conn_num--;
        }
        conn_addr_del(addr);
        sle_uart_start_scan();
    } else {
        osal_printk("%s status error\r\n", SLE_UART_CLIENT_LOG);
    }
    if (g_sle_uart_conn_num < SLE_UART_TARGET_NODES) {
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
    g_sle_uart_connect_cbk.read_rssi_cb = sle_uart_client_read_rssi_cbk;   /* M5：RSSI 快判 */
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
    /* M4：本端发起连接时用协议下限的监督超时，B1 消失能在 ~100ms 内被判死并切到备连 */
    {
        sle_default_connect_param_t cp = { 0 };
        cp.enable_filter_policy = 0;
        cp.initiate_phys = 1;
        cp.gt_negotiate = 0;
        cp.scan_interval = 100;
        cp.scan_window = 100;
        cp.min_interval = 0x28;
        cp.max_interval = 0x28;
        cp.timeout = 0x0F;        /* M10：150 ms，100ms 会频繁自断 */
        osal_printk("[SLE Client] default conn param interval:%d timeout:%d ret:0x%x\r\n",
            cp.min_interval, cp.timeout, sle_default_connection_param_set(&cp));
    }
    /* M3：固定本端地址尾字节（Tt=0x61），上游 GT 才能按对端尾字节识别 T 侧端口 */
    {
        sle_addr_t la = { 0 };
        bd_addr_t chip = { 0 };
        la.type = 0;
        la.addr[0] = 0x01;
        la.addr[1] = 0x02;
        la.addr[2] = 0x03;
        la.addr[3] = 0x04;
        la.addr[4] = 0x05;
        if (gap_ble_get_local_addr(&chip) == ERRCODE_SUCC) {
            la.addr[3] = chip.addr[3];
            la.addr[4] = chip.addr[4];
        }
        la.addr[5] = 0x61;
        osal_printk("[SLE Client] set_local_addr tail:0x%02x ret:0x%x\r\n",
            la.addr[5], sle_set_local_addr(&la));
    }
}