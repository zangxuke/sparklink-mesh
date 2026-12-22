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
/* M5：监督超时 0x14 = 200ms（16 个 12.5ms 调度周期；100ms 实测会误断） */
#define SLE_CONN_SUPERVISION_TIMEOUT_DEFAULT      0x0F
/* M4：不允许从机跳过调度，否则短超时无法成立 */
#define SLE_CONN_MAX_LATENCY                      0x00
/* M5：断链快判的监督超时（10ms/单位），0x14 = 200ms */
#define MESH_FAST_SUPERVISION_TIMEOUT             0x0F
/* M4：连接调度间隔（0x64 = 25ms，沿用已验证参数，保证 100ms 超时 = 4 个间隔仍合法） */
#define MESH_FAST_CONN_INTERVAL                   0x28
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
        /* 本节点固定地址尾字节：B1=0x62，B2=0x63，B3=0x64（编不同板时改这里） */
#ifndef GT_LOCAL_TAIL
#define GT_LOCAL_TAIL   0x64
#endif
        local_addr[5] = GT_LOCAL_TAIL;
        sample_at_log_print("%s node addr: mac_ret:0x%x fixed tail:%02x%02x%02x\r\n",
            SLE_UART_SERVER_LOG, mac_ret,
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
    /* M3：真正写入协议栈本地地址，保证对端按尾字节能识别本节点 */
    {
        sle_addr_t la = { 0 };
        la.type = 0;
        for (index = 0; index < SLE_ADDR_LEN; index++) {
            la.addr[index] = local_addr[index];
        }
        errcode_t lret = sle_set_local_addr(&la);
        sample_at_log_print("%s set_local_addr tail:%02x ret:0x%x\r\n",
            SLE_UART_SERVER_LOG, la.addr[5], lret);
    }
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

/* ================= M3：端口表 + 静态出口表（按施工单 4.1/4.2/4.3） ================= */
/*
 * 设计要点：
 *   1) 每块板编译期带一张端口表（client 侧 = 我发起，对端是 T；server 侧 = 被连，对端是 G），
 *      运行时只填 conn_id / handle / alive。
 *   2) 转发不再“转给另一个口”，而是“按入端口查静态出口表”，主出口死则查备出口。
 *   3) 断链只把对应端口置死，不再全局清标志；链路预先建好，切换时不重建连接。
 */
#ifndef GT_NODE_ID
#define GT_NODE_ID   3
#endif

#define SIDE_CLIENT   0   /* 我发起，对端是 T（server） */
#define SIDE_SERVER   1   /* 被连，对端是 G（client） */
#define PORT_MAX      3
#define PORT_NONE     0xFF

typedef struct {
    uint8_t  side;
    uint8_t  tail;        /* 对端地址尾字节 */
    uint16_t conn_id;     /* 0xFFFF = 未连接 */
    uint16_t handle;      /* 仅 client 侧有效 */
    uint8_t  alive;
    uint8_t  pending;     /* 已发起连接，等回调 */
    /* M5：RSSI 快判（移植交接包 fast_link 的应用层轮询判决） */
    uint8_t  dead;        /* 1 = 应用层已判死，转发不再用这个出口（链路本身不动） */
    uint8_t  rssi_valid;
    uint8_t  rssi_req;    /* 本拍已发 RSSI 查询，等回调 */
    int16_t  rssi_ema_x10; /* RSSI 指数平均，单位 0.1 dBm */
    uint8_t  miss_cnt;    /* 连续拿不到 RSSI 的次数 */
    uint8_t  low_cnt;     /* 连续低于阈值的次数 */
    uint8_t  good_cnt;    /* 连续正常的次数，用于撤销 dead */
    /* M6：双向心跳（20ms 探测 / 连续 3 次无回应即判死，约 60ms） */
    uint8_t  hb_wait;
    uint8_t  hb_miss;
    uint8_t  pong_seen;
    uint8_t  pong_pending;
} mesh_port_t;

/* M6：心跳快判——SLE 监督超时下限 100ms，拿不到几十毫秒，必须自己探测 */
#define MESH_HB_PING        0xA5
#define MESH_HB_PONG        0xA6
#define MESH_HB_PERIOD_MS   20
#define MESH_HB_MISS_MAX    4
#define MESH_HB_ENABLE      0      /* M7：空口心跳关闭，改用本地指标轮询 */
#define MESH_HB_SKIP_TAIL   0x65   /* Tr 不参与心跳，避免把它误判掉 */

/* M5：判据参数，与交接包 config/topology.json 的 fast_link 段一致
 *   poll 0.05s / alpha 0.45 / low -78dBm / low_consecutive 3 / missing_consecutive 2 */
#define MESH_RSSI_POLL_MS      50
#define MESH_RSSI_LOW_DBM      (-78)
#define MESH_RSSI_LOW_CONSEC   3
#define MESH_RSSI_MISS_CONSEC  2
#define MESH_RSSI_OK_CONSEC    2
#define MESH_RSSI_EMA_ALPHA    45

typedef struct {
    uint8_t in_tail;      /* 入端口对端尾字节 */
    uint8_t out_tail;     /* 主出口对端尾字节 */
    uint8_t backup_tail;  /* 备出口，PORT_NONE = 无 */
} mesh_route_t;

#if (GT_NODE_ID == 1)
/* B1：Tt 进（0x61）→ 主出口 B3(0x64)，备出口 B2(0x63) */
static mesh_port_t g_port[PORT_MAX] = {
    { SIDE_CLIENT, 0x64, 0xFFFF, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 },
    { SIDE_CLIENT, 0x63, 0xFFFF, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 },
    { SIDE_SERVER, 0x61, 0xFFFF, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 },
};
static const mesh_route_t g_route[] = {
    { 0x61, 0x64, 0x63 },   /* Tt 入 → B3；B3 不通 → B2 */
    { 0x64, 0x61, PORT_NONE },  /* B3 入 → Tt（回程） */
    { 0x63, 0x61, PORT_NONE },  /* B2 入 → Tt（备份回程） */
};
#elif (GT_NODE_ID == 2)
/* B2：本机 0x63，被 B1(0x62) 或 Tt(0x61) 连入 → 出到 B3(0x64) */
static mesh_port_t g_port[PORT_MAX] = {
    { SIDE_CLIENT, 0x64, 0xFFFF, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 },
    { SIDE_SERVER, 0x62, 0xFFFF, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 },
    { SIDE_SERVER, 0x61, 0xFFFF, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 },
};
static const mesh_route_t g_route[] = {
    { 0x62, 0x64, PORT_NONE },  /* B1 入 → B3（备份正向） */
    { 0x61, 0x64, PORT_NONE },  /* Tt 入 → B3（B1 失效正向） */
    { 0x64, 0x62, 0x61 },       /* B3 回程 → B1；B1 死 → Tt */
};
#else
/* B3：B1 进（0x62）、B2 进（0x63）→ Tr(0x65)；Tr 回程 → B1，B1 死则投 B2 */
static mesh_port_t g_port[PORT_MAX] = {
    { SIDE_CLIENT, 0x65, 0xFFFF, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 },
    { SIDE_SERVER, 0x62, 0xFFFF, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 },
    { SIDE_SERVER, 0x63, 0xFFFF, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0 },
};
static const mesh_route_t g_route[] = {
    { 0x62, 0x65, PORT_NONE },  /* B1 入 → Tr（主链路正向） */
    { 0x63, 0x65, PORT_NONE },  /* B2 入 → Tr（备份正向） */
    { 0x65, 0x62, 0x63 },       /* Tr 入 → B1；B1 不通 → B2 */
};
#endif

#define ROUTE_COUNT   (sizeof(g_route) / sizeof(g_route[0]))

uint8_t g_t1_link_up = 0;       /* 兼容旧引用：任一 client 端口 alive 即为 1 */

static uint8_t g_seeking = 0;
static uint16_t g_pending_wait = 0;
static volatile uint16_t g_discover_conn = 0xFFFF;

static mesh_port_t *port_by_conn(uint8_t side, uint16_t conn_id)
{
    for (uint8_t i = 0; i < PORT_MAX; i++) {
        if ((g_port[i].side == side) && (g_port[i].conn_id == conn_id) && (g_port[i].alive != 0)) {
            return &g_port[i];
        }
    }
    return NULL;
}

/* M5：出口可用 = 链路在 && 应用层没判死 */
static uint8_t port_usable(const mesh_port_t *p)
{
    return (uint8_t)((p != NULL) && (p->alive != 0) && (p->dead == 0) && (p->conn_id != 0xFFFF));
}

static void mesh_port_mark_dead(mesh_port_t *p, const char *why)
{
    if ((p == NULL) || (p->dead != 0) || (p->alive == 0)) {
        return;
    }
    p->dead = 1;
    p->good_cnt = 0;
    sample_at_log_print("[FAST] port ...%02x dead (%s) ema:%d miss:%d low:%d\r\n",
        p->tail, why, (int)(p->rssi_ema_x10 / 10), p->miss_cnt, p->low_cnt);
}

static void mesh_port_mark_ok(mesh_port_t *p)
{
    if ((p == NULL) || (p->dead == 0)) {
        return;
    }
    p->dead = 0;
    sample_at_log_print("[FAST] port ...%02x recovered ema:%d\r\n",
        p->tail, (int)(p->rssi_ema_x10 / 10));
}

static mesh_port_t *port_by_tail(uint8_t tail)
{
    if (tail == 0x00) {
        return NULL;
    }
    for (uint8_t i = 0; i < PORT_MAX; i++) {
        if ((g_port[i].tail == tail) && (g_port[i].alive != 0)) {
            return &g_port[i];
        }
    }
    /* 没活端口也返回该表项，便于上层打印"出口存在但已死" */
    for (uint8_t i = 0; i < PORT_MAX; i++) {
        if (g_port[i].tail == tail) {
            return &g_port[i];
        }
    }
    return NULL;
}

static const mesh_route_t *route_lookup(uint8_t in_tail)
{
    for (uint8_t i = 0; i < ROUTE_COUNT; i++) {
        if (g_route[i].in_tail == in_tail) {
            return &g_route[i];
        }
    }
    return NULL;
}

/* 在这个端口对应的连接上发一帧（server 侧用 notify，client 侧用 write） */
static void port_send_raw(mesh_port_t *p, const uint8_t *data, uint16_t len)
{
    if ((p == NULL) || (p->conn_id == 0xFFFF)) {
        return;
    }
    if (p->side == SIDE_SERVER) {
        (void)sle_uart_server_notify_conn(p->conn_id, data, len);
    } else if (p->handle != 0) {
        ssapc_write_param_t w = { 0 };
        w.handle = p->handle;
        w.type = SSAP_PROPERTY_TYPE_VALUE;
        w.data = (uint8_t *)data;
        w.data_len = len;
        (void)ssapc_write_req(0, p->conn_id, &w);
    }
}

/* M6：20ms 心跳节拍——每个活端口发探测，连续 MESH_HB_MISS_MAX 次没回音即判死改路 */
void mesh_hb_tick(void)
{
    uint8_t ping = MESH_HB_PING;

    for (uint8_t i = 0; i < PORT_MAX; i++) {
        mesh_port_t *p = &g_port[i];
        if ((p->alive == 0) || (p->conn_id == 0xFFFF) || (p->tail == MESH_HB_SKIP_TAIL)) {
            p->hb_wait = 0;
            p->hb_miss = 0;
            continue;
        }
        if ((p->side == SIDE_CLIENT) && (p->handle == 0)) {
            p->hb_wait = 0;
            continue;              /* 还没发现属性句柄，先不计缺 */
        }
        if (p->hb_wait != 0) {
            if (p->pong_seen != 0) {
                p->hb_miss = 0;
                mesh_port_mark_ok(p);
            } else if (p->hb_miss < 0xFF) {
                p->hb_miss++;
                if (p->hb_miss == MESH_HB_MISS_MAX) {
                    mesh_port_mark_dead(p, "hb_timeout");
                }
            }
        }
        p->pong_seen = 0;
        p->hb_wait = 1;
        /* 先回上一拍的 ping（在任务上下文发，避免协议栈回调重入） */
        if (p->pong_pending != 0) {
            uint8_t pong = MESH_HB_PONG;
            p->pong_pending = 0;
            port_send_raw(p, &pong, 1);
        }
        port_send_raw(p, &ping, 1);
    }
}

/* ---------- 转发器：入端口 → 出口（主 → 备） ---------- */
void mesh_forward(uint8_t in_side, uint16_t conn_id, const uint8_t *data, uint16_t len)
{
    mesh_port_t *in;
    mesh_port_t *out = NULL;
    const mesh_route_t *rt;
    uint8_t out_tail = PORT_NONE;

    if ((data == NULL) || (len == 0)) {
        return;
    }
    in = port_by_conn(in_side, conn_id);
    if (in == NULL) {
        sample_at_log_print("[FWD] drop: no in-port side:%d conn:%d\r\n", in_side, conn_id);
        return;
    }
    /* M6：心跳帧本地消费，不转发；ping 立刻回 pong，pong 记一次成功 */
#if MESH_HB_ENABLE
    if ((data[0] == MESH_HB_PING) || (data[0] == MESH_HB_PONG)) {
        if (in->tail != MESH_HB_SKIP_TAIL) {
            if (data[0] == MESH_HB_PONG) {
                in->pong_seen = 1;
            } else {
                in->pong_pending = 1;   /* 回调上下文里不直接发，交给 20ms 任务回 pong */
            }
        }
        return;
    }
#endif
    rt = route_lookup(in->tail);
    if (rt != NULL) {
        out = port_by_tail(rt->out_tail);
        if (!port_usable(out)) {
            if (rt->backup_tail != PORT_NONE) {
                out = port_by_tail(rt->backup_tail);
                if (port_usable(out)) {
                    sample_at_log_print("[FWD] in=%02x primary down, use backup %02x\r\n",
                        in->tail, rt->backup_tail);
                }
            }
        }
        if (port_usable(out)) {
            out_tail = out->tail;
        }
    }

    if (!port_usable(out)) {
        sample_at_log_print("[FWD] no exit for in=%02x len=%d, drop\r\n", in->tail, len);
        return;
    }

    if (out->side == SIDE_SERVER) {
        (void)sle_uart_server_notify_conn(out->conn_id, data, len);
    } else {
        ssapc_write_param_t p = { 0 };
        p.handle = out->handle;
        p.type = SSAP_PROPERTY_TYPE_VALUE;
        p.data = (uint8_t *)data;
        p.data_len = len;
        (void)ssapc_write_req(0, out->conn_id, &p);
    }
    sample_at_log_print("[FWD] in=%02x out=%02x len=%d\r\n", in->tail, out_tail, len);
}

/* ---------- 连接建立 / 断开：只改对应端口 ---------- */
void gt_on_conn_classified(uint16_t conn_id, const sle_addr_t *addr)
{
    mesh_port_t *p;
    if (addr == NULL) {
        return;
    }
    p = port_by_tail(addr->addr[5]);
    if (p == NULL) {
        sample_at_log_print("[PORT] unknown peer ...%02x conn:%d, ignore\r\n", addr->addr[5], conn_id);
        return;
    }
    p->conn_id = conn_id;
    p->alive = 1;
    p->pending = 0;
    p->dead = 0;
    p->rssi_valid = 0;
    p->miss_cnt = 0;
    p->low_cnt = 0;
    p->good_cnt = 0;
    if (p->side == SIDE_CLIENT) {
        g_discover_conn = conn_id;
        sample_at_log_print("[PORT] client up ...%02x conn:%d (discover deferred)\r\n", p->tail, conn_id);
    } else {
        sample_at_log_print("[PORT] server up ...%02x conn:%d\r\n", p->tail, conn_id);
    }
    /* 有任意端口变化都重启广播，保证下游随时能接入 */
    (void)sle_uart_server_adv_init();
}

void gt_on_conn_lost(uint16_t conn_id)
{
    for (uint8_t i = 0; i < PORT_MAX; i++) {
        if (g_port[i].conn_id == conn_id) {
            sample_at_log_print("[PORT] down ...%02x conn:%d\r\n", g_port[i].tail, conn_id);
            g_port[i].alive = 0;
            g_port[i].conn_id = 0xFFFF;
            g_port[i].handle = 0;
            g_port[i].pending = 0;
            g_port[i].dead = 0;
            g_port[i].rssi_valid = 0;
            g_port[i].miss_cnt = 0;
            g_port[i].low_cnt = 0;
            g_port[i].good_cnt = 0;
            return;
        }
    }
}

/* 测试注入：把人指定的出口按"遮挡"置死（不改协议栈连接，只改出口表） */
void gt_force_down(uint8_t tail)
{
    for (uint8_t i = 0; i < PORT_MAX; i++) {
        if ((g_port[i].tail == tail) && (g_port[i].alive != 0)) {
            g_port[i].alive = 0;
            g_port[i].conn_id = 0xFFFF;
            g_port[i].handle = 0;
            g_port[i].pending = 0;
            sample_at_log_print("[TEST] force down ...%02x (simulate block)\r\n", tail);
            return;
        }
    }
    sample_at_log_print("[TEST] force down ...%02x ignored (not alive)\r\n", tail);
}

/* ---------- M5：RSSI 快判（对应交接包 fast_link 的 apply 轮询路径） ----------
 * 交接包做法：50ms 轮询驱动侧 RSSI/view_users，连续 3 次低 RSSI 或 2 次拿不到指标即判死并改路。
 * WS63 侧没有 view_users，用 SLE 的 read_rssi 作为等价指标；判死只改出口表，不动协议栈链路。
 */
void mesh_rssi_poll(void)
{
    static uint8_t sec_cnt = 0;

    for (uint8_t i = 0; i < PORT_MAX; i++) {
        mesh_port_t *p = &g_port[i];
        if ((p->side != SIDE_CLIENT) || (p->alive == 0) || (p->conn_id == 0xFFFF)) {
            p->rssi_req = 0;
            continue;
        }
        /* 上一拍的请求到这一拍还没回调 → 记一次"拿不到指标" */
        if (p->rssi_req != 0) {
            p->rssi_req = 0;
            if (p->miss_cnt < 0xFF) {
                p->miss_cnt++;
            }
            if (p->miss_cnt >= MESH_RSSI_MISS_CONSEC) {
                mesh_port_mark_dead(p, "metric_missing");
            }
        }
        if (sle_read_remote_device_rssi(p->conn_id) == ERRCODE_SLE_SUCCESS) {
            p->rssi_req = 1;
        } else {
            if (p->miss_cnt < 0xFF) {
                p->miss_cnt++;
            }
            if (p->miss_cnt >= MESH_RSSI_MISS_CONSEC) {
                mesh_port_mark_dead(p, "poll_fail");
            }
        }
    }
    /* 每秒一行，便于确认指标是否真的在更新 */
    if (++sec_cnt >= 20) {
        sec_cnt = 0;
        for (uint8_t i = 0; i < PORT_MAX; i++) {
            if ((g_port[i].side == SIDE_CLIENT) && (g_port[i].alive != 0)) {
                sample_at_log_print("[RSSI] ...%02x ema:%d miss:%d dead:%d\r\n",
                    g_port[i].tail, (int)(g_port[i].rssi_ema_x10 / 10), g_port[i].miss_cnt, g_port[i].dead);
            }
        }
    }
}

void mesh_read_rssi_cbk(uint16_t conn_id, int8_t rssi, errcode_t status)
{
    mesh_port_t *p = port_by_conn(SIDE_CLIENT, conn_id);
    if ((p == NULL) || (p->alive == 0)) {
        return;
    }
    p->rssi_req = 0;
    if (status != 0) {
        if (p->miss_cnt < 0xFF) {
            p->miss_cnt++;
        }
        p->good_cnt = 0;
        if (p->miss_cnt >= MESH_RSSI_MISS_CONSEC) {
            mesh_port_mark_dead(p, "rssi_status_err");
        }
        return;
    }
    p->miss_cnt = 0;
    if (p->rssi_valid == 0) {
        p->rssi_ema_x10 = (int16_t)rssi * 10;
        p->rssi_valid = 1;
    } else {
        p->rssi_ema_x10 = (int16_t)(((int32_t)p->rssi_ema_x10 * (100 - MESH_RSSI_EMA_ALPHA) +
                                     (int32_t)rssi * 10 * MESH_RSSI_EMA_ALPHA) / 100);
    }
    if (p->rssi_ema_x10 <= (MESH_RSSI_LOW_DBM * 10)) {
        if (p->low_cnt < 0xFF) {
            p->low_cnt++;
        }
        p->good_cnt = 0;
        if (p->low_cnt >= MESH_RSSI_LOW_CONSEC) {
            mesh_port_mark_dead(p, "rssi_low");
        }
    } else {
        p->low_cnt = 0;
        if (p->good_cnt < 0xFF) {
            p->good_cnt++;
        }
        if (p->good_cnt >= MESH_RSSI_OK_CONSEC) {
            mesh_port_mark_ok(p);
        }
    }
}

/* ---------- 扫描与建链：把所有 client 端口都拉起来 ---------- */
static void mesh_arm_seek(void)
{
    sle_seek_param_t param = { 0 };
    /* M4：本板发起下游链路时用短的监督超时，链路一断 500ms 内可被判死并改出口 */
    {
        sle_default_connect_param_t cp = { 0 };
        cp.enable_filter_policy = 0;
        cp.initiate_phys = 1;
        cp.gt_negotiate = 0;
        cp.scan_interval = 100;
        cp.scan_window = 100;
        cp.min_interval = MESH_FAST_CONN_INTERVAL;
        cp.max_interval = MESH_FAST_CONN_INTERVAL;
        cp.timeout = MESH_FAST_SUPERVISION_TIMEOUT;
        (void)sle_default_connection_param_set(&cp);
    }
    param.own_addr_type = 0;
    param.filter_duplicates = 0;
    param.seek_filter_policy = 0;
    param.seek_phys = 1;
    param.seek_type[0] = 1;
    param.seek_interval[0] = 100;
    param.seek_window[0] = 100;
    (void)sle_set_seek_param(&param);
    if (sle_start_seek() == ERRCODE_SLE_SUCCESS) {
        g_seeking = 1;
    }
}

static void mesh_seek_result_cbk(sle_seek_result_info_t *data)
{
    mesh_port_t *p;
    errcode_t cret;

    if (data == NULL) {
        return;
    }
    p = port_by_tail(data->addr.addr[5]);
    if ((p == NULL) || (p->side != SIDE_CLIENT) || (p->alive != 0) || (p->pending != 0)) {
        return;
    }
    p->pending = 1;
    g_pending_wait = 0;
    g_seeking = 0;
    (void)sle_stop_seek();
    cret = sle_connect_remote_device(&data->addr);
    sample_at_log_print("[PORT] target hit %02x, connect ret:0x%x\r\n", p->tail, cret);
    if (cret != ERRCODE_SLE_SUCCESS) {
        p->pending = 0;
    }
}

static void mesh_seek_enable_cbk(errcode_t status)
{
    sample_at_log_print("[PORT] seek enable status:%d\r\n", status);
}

/* 每 2s 由任务线程调用 */
void mesh_tick(void)
{
    uint8_t any_alive = 0;
    uint8_t need = 0;

    for (uint8_t i = 0; i < PORT_MAX; i++) {
        if (g_port[i].side != SIDE_CLIENT) {
            continue;
        }
        if (g_port[i].alive != 0) {
            any_alive = 1;
        } else if (g_port[i].pending == 0) {
            need = 1;
        }
    }
    g_t1_link_up = any_alive;

    /* 连接挂起超时（10s 未建立）→ 允许重试 */
    if (g_pending_wait < 10) {
        g_pending_wait++;
    } else {
        for (uint8_t i = 0; i < PORT_MAX; i++) {
            if ((g_port[i].side == SIDE_CLIENT) && (g_port[i].pending != 0) && (g_port[i].alive == 0)) {
                g_port[i].pending = 0;
            }
        }
    }

    if ((need != 0) && (g_seeking == 0)) {
        mesh_arm_seek();
    }
    /* 周期状态：每 10 个 tick（约 20s）打印一次端口表 */
    {
        static uint16_t stat_tick = 0;
        if (++stat_tick >= 10) {
            stat_tick = 0;
            sample_at_log_print("[PORT] stat n%d: %02x/%d/%d %02x/%d/%d %02x/%d/%d seek:%d pend:%d\r\n",
                GT_NODE_ID,
                g_port[0].tail, g_port[0].alive, g_port[0].conn_id,
                g_port[1].tail, g_port[1].alive, g_port[1].conn_id,
                g_port[2].tail, g_port[2].alive, g_port[2].conn_id,
                g_seeking, g_pending_wait);
        }
    }
}

/* 服务发现：对还没拿到 handle 的 client 端口做一次 */
void gt_try_discover(void)
{
    ssap_exchange_info_t info = { 0 };
    uint16_t conn;

    if (g_discover_conn == 0xFFFF) {
        return;
    }
    conn = g_discover_conn;
    g_discover_conn = 0xFFFF;
    info.mtu_size = 520;
    info.version = 1;
    (void)ssapc_exchange_info_req(0, conn, &info);
    sample_at_log_print("[PORT] discover start conn:%d\r\n", conn);
}

/* ---------- 协议栈回调 ---------- */
static void mesh_find_property_cbk(uint8_t client_id, uint16_t conn_id,
    ssapc_find_property_result_t *property, errcode_t status)
{
    mesh_port_t *p;
    (void)client_id;
    if ((status != 0) || (property == NULL)) {
        return;
    }
    p = port_by_conn(SIDE_CLIENT, conn_id);
    if (p == NULL) {
        return;
    }
    p->handle = property->handle;
    sample_at_log_print("[PORT] %02x handle:0x%02x conn:%d\r\n", p->tail, p->handle, conn_id);
}

static void mesh_exchange_info_cbk(uint8_t client_id, uint16_t conn_id,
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

static void mesh_notification_cbk(uint8_t client_id, uint16_t conn_id,
    ssapc_handle_value_t *data, errcode_t status)
{
    (void)client_id;
    if ((status != 0) || (data == NULL) || (data->data_len == 0)) {
        return;
    }
    mesh_forward(SIDE_CLIENT, conn_id, data->data, data->data_len);
}

static void mesh_write_cfm_cbk(uint8_t client_id, uint16_t conn_id,
    ssapc_write_result_t *write_result, errcode_t status)
{
    sample_at_log_print("[FWD] write cfm client:%d conn:%d status:0x%x handle:0x%02x\r\n",
        client_id, conn_id, status, (write_result != NULL) ? write_result->handle : 0);
}

void gt_register_client_cbks(void)
{
    static ssapc_callbacks_t cbk = { 0 };
    cbk.exchange_info_cb = mesh_exchange_info_cbk;
    cbk.ssapc_find_property_cbk = mesh_find_property_cbk;
    cbk.notification_cb = mesh_notification_cbk;
    cbk.indication_cb = mesh_notification_cbk;
    cbk.write_cfm_cb = mesh_write_cfm_cbk;
    (void)ssapc_register_callbacks(&cbk);
    sample_at_log_print("[PORT] client cbks registered, node:%d\r\n", GT_NODE_ID);
}

errcode_t t1_seek_register_only(void)
{
    sle_announce_seek_callbacks_t cbks = { 0 };
    cbks.seek_result_cb = mesh_seek_result_cbk;
    cbks.seek_enable_cb = mesh_seek_enable_cbk;
    return sle_announce_seek_register_callbacks(&cbks);
}

errcode_t sle_uart_announce_register_cbks(void)
{
    errcode_t ret;
    sle_announce_seek_callbacks_t seek_cbks = { 0 };
    seek_cbks.announce_enable_cb = sle_announce_enable_cbk;
    seek_cbks.announce_disable_cb = sle_announce_disable_cbk;
    seek_cbks.announce_terminal_cb = sle_announce_terminal_cbk;
    seek_cbks.seek_result_cb = mesh_seek_result_cbk;
    seek_cbks.seek_enable_cb = mesh_seek_enable_cbk;
    ret = sle_announce_seek_register_callbacks(&seek_cbks);
    if (ret != ERRCODE_SLE_SUCCESS) {
        sample_at_log_print("%s register_callbacks fail :%x\r\n", SLE_UART_SERVER_LOG, ret);
        return ret;
    }
    return ERRCODE_SLE_SUCCESS;
}

/* 旧接口兼容：外部若调用，转成一次重扫 */
void t1_rearm_seek(void)
{
    g_seeking = 0;
    mesh_arm_seek();
}

void t1_on_disconnect(void)
{
    /* M3：断链由 gt_on_conn_lost 逐端口处理，这里不做全局清标志 */
}

void gt_link_state_changed(uint8_t up)
{
    (void)up;
}

void gt_forward_to_t(const uint8_t *data, uint16_t len)
{
    (void)data;
    (void)len;
}

errcode_t sle_uart_server_adv_init(void)
{
    errcode_t ret;
    sle_set_default_announce_param();
    sle_set_default_announce_data();
    ret = sle_start_announce(SLE_ADV_HANDLE_DEFAULT);
    if (ret != ERRCODE_SLE_SUCCESS) {
        sample_at_log_print("%s start_announce ret:%x\r\n", SLE_UART_SERVER_LOG, ret);
        return ret;
    }
    return ERRCODE_SLE_SUCCESS;
}
