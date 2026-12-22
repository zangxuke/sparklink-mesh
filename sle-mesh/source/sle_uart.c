/**
 * Copyright (c) HiSilicon (Shanghai) Technologies Co., Ltd. 2023-2023. All rights reserved.
 *
 * Description: SLE UART Sample Source. \n
 *
 * History: \n
 * 2023-07-17, Create file. \n
 */
#include "common_def.h"
#include "soc_osal.h"
#include "app_init.h"
#include "pinctrl.h"
#include "uart.h"
// #include "pm_clock.h"
#include "sle_low_latency.h"
#if defined(CONFIG_SAMPLE_SUPPORT_SLE_UART_SERVER_SAMPLE)
#include "securec.h"
#include "sle_uart_server.h"
#include "sle_uart_server_adv.h"
#include "sle_device_discovery.h"
#include "sle_errcode.h"
#elif defined(CONFIG_SAMPLE_SUPPORT_SLE_UART_CLIENT_SAMPLE)
#define SLE_UART_TASK_STACK_SIZE            0x600
#include "sle_connection_manager.h"
#include "sle_ssap_client.h"
#include "sle_uart_client.h"
#endif  /* CONFIG_SAMPLE_SUPPORT_SLE_UART_CLIENT_SAMPLE */

#define SLE_UART_TASK_PRIO                  28
#define SLE_UART_TASK_DURATION_MS           2000
#define SLE_UART_BAUDRATE                   115200
#define SLE_UART_TRANSFER_SIZE              512

static uint8_t g_app_uart_rx_buff[SLE_UART_TRANSFER_SIZE] = { 0 };

static uart_buffer_config_t g_app_uart_buffer_config = {
    .rx_buffer = g_app_uart_rx_buff,
    .rx_buffer_size = SLE_UART_TRANSFER_SIZE
};

static void uart_init_pin(void)
{
    if (CONFIG_UART_BUS_ID == 0) {
        uapi_pin_set_mode(CONFIG_UART_TXD_PIN, PIN_MODE_1);
        uapi_pin_set_mode(CONFIG_UART_RXD_PIN, PIN_MODE_1);       
    }else if (CONFIG_UART_BUS_ID == 1) {
        uapi_pin_set_mode(CONFIG_UART_TXD_PIN, PIN_MODE_1);
        uapi_pin_set_mode(CONFIG_UART_RXD_PIN, PIN_MODE_1);       
    }
}

static void uart_init_config(void)
{
    uart_attr_t attr = {
        .baud_rate = SLE_UART_BAUDRATE,
        .data_bits = UART_DATA_BIT_8,
        .stop_bits = UART_STOP_BIT_1,
        .parity = UART_PARITY_NONE
    };

    uart_pin_config_t pin_config = {
        .tx_pin = CONFIG_UART_TXD_PIN,
        .rx_pin = CONFIG_UART_RXD_PIN,
        .cts_pin = PIN_NONE,
        .rts_pin = PIN_NONE
    };
    uapi_uart_deinit(CONFIG_UART_BUS_ID);
    uapi_uart_init(CONFIG_UART_BUS_ID, &pin_config, &attr, NULL, &g_app_uart_buffer_config);

}

#if defined(CONFIG_SAMPLE_SUPPORT_SLE_UART_SERVER_SAMPLE)
#define SLE_UART_SERVER_DELAY_COUNT         5

#define SLE_UART_TASK_STACK_SIZE            0x1200
#define SLE_ADV_HANDLE_DEFAULT              1
#define SLE_UART_SERVER_MSG_QUEUE_LEN       5
#define SLE_UART_SERVER_MSG_QUEUE_MAX_SIZE  32
#define SLE_UART_SERVER_QUEUE_DELAY         200    /* 200ms 超时，让任务能周期醒来做健康检查 */
#define SLE_UART_SERVER_BUFF_MAX_SIZE       800

unsigned long g_sle_uart_server_msgqueue_id;
#define SLE_UART_SERVER_LOG                 "[sle uart server]"
static void ssaps_server_read_request_cbk(uint8_t server_id, uint16_t conn_id, ssaps_req_read_cb_t *read_cb_para,
    errcode_t status)
{
    osal_printk("%s ssaps read request cbk callback server_id:%x, conn_id:%x, handle:%x, status:%x\r\n",
        SLE_UART_SERVER_LOG, server_id, conn_id, read_cb_para->handle, status);
}
static void ssaps_server_write_request_cbk(uint8_t server_id, uint16_t conn_id, ssaps_req_write_cb_t *write_cb_para,
    errcode_t status)
{
    osal_printk("%s ssaps write request callback cbk server_id:%x, conn_id:%x, handle:%x, status:%x\r\n",
        SLE_UART_SERVER_LOG, server_id, conn_id, write_cb_para->handle, status);
    if ((write_cb_para->length > 0) && write_cb_para->value) {
        // osal_printk("\n sle uart recived data : %s\r\n", write_cb_para->value);
        uapi_uart_write(CONFIG_UART_BUS_ID, (uint8_t *)write_cb_para->value, write_cb_para->length, 0);
        /* M3：按端口表转发（入端口 → 主/备出口） */
        mesh_forward(MESH_SIDE_SERVER, conn_id, (const uint8_t *)write_cb_para->value,
                     (uint16_t)write_cb_para->length);
    }
}

static void sle_uart_server_read_int_handler(const void *buffer, uint16_t length, bool error)
{
    unused(error);
    /* 测试注入口：本板串口收到 "#Dxx"（xx 为十六进制尾字节）就把该出口按"遮挡"置死 */
    if ((buffer != NULL) && (length >= 4) && (((const uint8_t *)buffer)[0] == '#')) {
        const uint8_t *p = (const uint8_t *)buffer;
        uint8_t tail = 0;
        uint8_t i;
        int8_t ok = 1;
        for (i = 2; i < 4; i++) {
            uint8_t c = p[i];
            uint8_t v;
            if ((c >= '0') && (c <= '9')) {
                v = (uint8_t)(c - '0');
            } else if ((c >= 'a') && (c <= 'f')) {
                v = (uint8_t)(c - 'a' + 10);
            } else if ((c >= 'A') && (c <= 'F')) {
                v = (uint8_t)(c - 'A' + 10);
            } else {
                ok = 0;
                break;
            }
            tail = (uint8_t)((tail << 4) | v);
        }
        if (ok != 0) {
            gt_force_down(tail);
            return;
        }
    }
    if (sle_uart_client_is_connected()) {
    sle_uart_server_send_report_by_handle(buffer, length);
    } else {
        osal_printk("%s sle client is not connected! \r\n", SLE_UART_SERVER_LOG);
    }
}


static void sle_uart_server_create_msgqueue(void)
{
    if (osal_msg_queue_create("sle_uart_server_msgqueue", SLE_UART_SERVER_MSG_QUEUE_LEN, \
        (unsigned long *)&g_sle_uart_server_msgqueue_id, 0, SLE_UART_SERVER_MSG_QUEUE_MAX_SIZE) != OSAL_SUCCESS) {
        osal_printk("^%s sle_uart_server_create_msgqueue message queue create failed!\n", SLE_UART_SERVER_LOG);
    }
}

static void sle_uart_server_delete_msgqueue(void)
{
    osal_msg_queue_delete(g_sle_uart_server_msgqueue_id);
}

static void sle_uart_server_write_msgqueue(uint8_t *buffer_addr, uint16_t buffer_size)
{
    osal_msg_queue_write_copy(g_sle_uart_server_msgqueue_id, (void *)buffer_addr, \
                              (uint32_t)buffer_size, 0);
}

static int32_t sle_uart_server_receive_msgqueue(uint8_t *buffer_addr, uint32_t *buffer_size)
{
    return osal_msg_queue_read_copy(g_sle_uart_server_msgqueue_id, (void *)buffer_addr, \
                                    buffer_size, SLE_UART_SERVER_QUEUE_DELAY);
}
static void sle_uart_server_rx_buf_init(uint8_t *buffer_addr, uint32_t *buffer_size)
{
    *buffer_size = SLE_UART_SERVER_MSG_QUEUE_MAX_SIZE;
    (void)memset_s(buffer_addr, *buffer_size, 0, *buffer_size);
}

/* T1：服务只注册一次 */
static uint8_t g_service_added = 1;

static void *sle_uart_server_task(const char *arg)
{
    unused(arg);
    uint8_t rx_buf[SLE_UART_SERVER_MSG_QUEUE_MAX_SIZE] = {0};
    uint32_t rx_length = SLE_UART_SERVER_MSG_QUEUE_MAX_SIZE;
    uint8_t sle_connect_state[] = "sle_dis_connect";

    sle_uart_server_create_msgqueue();
    sle_uart_server_register_msg(sle_uart_server_write_msgqueue);
    sle_uart_server_init(ssaps_server_read_request_cbk, ssaps_server_write_request_cbk);


    /* UART pinmux. */
    uart_init_pin();

    /* UART init config. */
    uart_init_config();

    uapi_uart_unregister_rx_callback(CONFIG_UART_BUS_ID);
    errcode_t ret = uapi_uart_register_rx_callback(CONFIG_UART_BUS_ID,
                                                   UART_RX_CONDITION_FULL_OR_IDLE,
                                                   64, sle_uart_server_read_int_handler);
    if (ret != ERRCODE_SUCC) {
        osal_printk("%s Register uart callback fail.[%x]\r\n", SLE_UART_SERVER_LOG, ret);
        return NULL;
    }
    /* M3：服务与广播启动即就绪，下游随时可以接入；上行由 mesh_tick 逐端口拉起 */
    (void)sle_uart_announce_register_cbks();
    (void)sle_uart_server_adv_init();
    while (1) {
        sle_uart_server_rx_buf_init(rx_buf, &rx_length);
        sle_uart_server_receive_msgqueue(rx_buf, &rx_length);
        if (strncmp((const char *)rx_buf, (const char *)sle_connect_state, sizeof(sle_connect_state)) == 0) {
            {
                uint8_t try_cnt = 0;
                do {
                    osal_msleep(200);
                    /* M3：上行建链交给 mesh_tick 逐端口处理，这里只负责把广播重新拉起来 */
                    if (!g_service_added) {
                        if (sle_uart_server_add_service() == ERRCODE_SLE_SUCCESS) {
                            g_service_added = 1;
                        } else {
                            osal_printk("%s add service fail, will retry\r\n", SLE_UART_SERVER_LOG);
                        }
                    }
                    ret = sle_uart_server_adv_init();
                    try_cnt++;                    if (ret != ERRCODE_SLE_SUCCESS) {
                        osal_printk("%s restart announce try %d fail :%02x\r\n",
                            SLE_UART_SERVER_LOG, try_cnt, ret);
                    }
                } while ((ret != ERRCODE_SLE_SUCCESS) && (ret != 0x8000600a) && (try_cnt < 8));
                osal_printk("%s restart announce end, ret:0x%02x, try:%d\r\n",
                    SLE_UART_SERVER_LOG, ret, try_cnt);
            }
        }
        /* 服务发现在任务线程执行，避免阻塞协议栈 */
        gt_try_discover();
        /* M3：每 tick 检查各 client 端口，缺链路就扫、建好就保持 */
        mesh_tick();
        osal_msleep(SLE_UART_TASK_DURATION_MS);
    }
    sle_uart_server_delete_msgqueue();
    return NULL;
}
#elif defined(CONFIG_SAMPLE_SUPPORT_SLE_UART_CLIENT_SAMPLE)

void sle_uart_notification_cb(uint8_t client_id, uint16_t conn_id, ssapc_handle_value_t *data,
    errcode_t status)
{
    unused(client_id);
    unused(status);
    if ((data != NULL) && sle_uart_client_hb_on_rx(conn_id, data->data, data->data_len)) {
        return;                 /* M6：心跳帧本地消费，不进 UART */
    }
    // osal_printk("\n sle uart recived data : %s\r\n", data->data);
    uapi_uart_write(CONFIG_UART_BUS_ID, (uint8_t *)(data->data), data->data_len, 0);
}

void sle_uart_indication_cb(uint8_t client_id, uint16_t conn_id, ssapc_handle_value_t *data,
    errcode_t status)
{
    unused(client_id);
    unused(status);
    if ((data != NULL) && sle_uart_client_hb_on_rx(conn_id, data->data, data->data_len)) {
        return;                 /* M6：心跳帧本地消费，不进 UART */
    }
    // osal_printk("\n sle uart recived data : %s\r\n", data->data);
    uapi_uart_write(CONFIG_UART_BUS_ID, (uint8_t *)(data->data), data->data_len, 0);
}

static void sle_uart_client_read_int_handler(const void *buffer, uint16_t length, bool error)
{
    unused(error);

    uint8_t *buff = (uint8_t *)buffer;
    ssapc_write_param_t *send_param = get_g_sle_uart_send_param();
    /* M4：不再按首字节取 conn_id，改为双连常备下的"活动连接"自动选路：
       首选 0x62 在就用首选，首选断了立刻用备选 0x63，无需重扫建链 */
    uint16_t conn = sle_uart_client_active_conn();
    if (conn == 0xFFFF) {
        osal_printk("[G] no uplink, drop len:%d\r\n", length);
        return;
    }
    {
        /* 保留原协议：第一字节是选路字符，不参与业务数据 */
        uint16_t real_handle = sle_uart_client_get_handle(conn);
        if (length <= 1) {
            return;
        }
        send_param->data_len = (uint16_t)(length - 1);
        send_param->data = buff + 1;
        send_param->handle = (real_handle != 0) ? real_handle : 2;
        osal_printk("[G] write handle:%d conn:%d len:%d\r\n", send_param->handle, conn, length - 1);
        ssapc_write_req(0, conn, send_param);
    }
}

extern uint16_t g_sle_uart_conn_num;
extern uint16_t g_sle_uart_conn_id[];
extern uint32_t g_poll_skip_ticks;
extern volatile uint8_t g_client_allow_backup;

static void *sle_uart_client_task(const char *arg)
{
    unused(arg);
    uint32_t rescan_tick = 0;
    uint32_t dwell_tick = 0;
    /* UART pinmux. */
    uart_init_pin();

    /* UART init config. */
    uart_init_config();

    uapi_uart_unregister_rx_callback(CONFIG_UART_BUS_ID);
    errcode_t ret = uapi_uart_register_rx_callback(CONFIG_UART_BUS_ID,
                                                   UART_RX_CONDITION_FULL_OR_IDLE,
                                                   64, sle_uart_client_read_int_handler);
    sle_uart_client_init(sle_uart_notification_cb, sle_uart_indication_cb);

        if (ret != ERRCODE_SUCC) {
        osal_printk("Register uart callback fail.");
        return NULL;
    }

    /* 未连接：周期重扫；已连接：驻留 15 秒后轮询下一台节点 */
    while (1) {
        osal_msleep(1000);
        rescan_tick++;
        g_poll_skip_ticks++;
        if (g_sle_uart_conn_num == 0) {
            dwell_tick = 0;
            /* M3：首选连续 3s 扫不到 → 放行备用目标并重扫（端侧重连，施工单 4.3 允许 3–6s） */
            if ((g_client_allow_backup == 0) && (rescan_tick >= 3) &&
                (SLE_UPSTREAM_TAIL2 != 0xFF)) {
                g_client_allow_backup = 1;
                osal_printk("[SLE Client] primary 0x%02x miss, allow backup 0x%02x\r\n",
                    SLE_UPSTREAM_TAIL, SLE_UPSTREAM_TAIL2);
                sle_uart_start_scan();
            }
            if ((rescan_tick % 5) == 0) {
                osal_printk("[SLE Client] rescans, no connection, tick:%d\r\n", rescan_tick);
                sle_uart_start_scan();
            }
        } else {
            rescan_tick = 0;
            if (get_g_sle_uart_send_param()->handle == 0) {
                ssap_exchange_info_t info = {0};
                info.mtu_size = 520;
                info.version = 1;
                (void)ssapc_exchange_info_req(0, g_sle_uart_conn_id[0], &info);
                osal_printk("[G] retry exchange info conn:%d\r\n", g_sle_uart_conn_id[0]);
            }
            dwell_tick++;
            if (dwell_tick >= 3600) {
                dwell_tick = 0;
                sle_uart_client_poll_switch();
            }
        }
    }

    return NULL;
}
#endif  /* CONFIG_SAMPLE_SUPPORT_SLE_UART_CLIENT_SAMPLE */

#if defined(CONFIG_SAMPLE_SUPPORT_SLE_UART_SERVER_SAMPLE)
static void *mesh_tick_task(const char *arg)
{
    unused(arg);
    while (1) {
        osal_msleep(SLE_UART_TASK_DURATION_MS);
        mesh_tick();
    }
    return NULL;
}
#endif

/* M7：按交接包 fast_link 的做法——每 50ms 查一次本地链路指标（不占空口），
 * 连续 2 次拿不到指标判死（约 100ms），RSSI 连续 3 次低于阈值也判死（约 150ms）。*/
#define MESH_POLL_TASK_MS   50

static void *mesh_rssi_task(const char *arg)
{
    unused(arg);
    while (1) {
        osal_msleep(MESH_POLL_TASK_MS);
#if defined(CONFIG_SAMPLE_SUPPORT_SLE_UART_SERVER_SAMPLE)
        mesh_rssi_poll();
#elif defined(CONFIG_SAMPLE_SUPPORT_SLE_UART_CLIENT_SAMPLE)
        sle_uart_client_rssi_poll();
#endif
    }
    return NULL;
}

static void sle_uart_entry(void)
{
    osal_task *task_handle = NULL;
    osal_kthread_lock();
#if defined(CONFIG_SAMPLE_SUPPORT_SLE_UART_SERVER_SAMPLE)
    task_handle = osal_kthread_create((osal_kthread_handler)sle_uart_server_task, 0, "SLEUartServerTask",
                                      SLE_UART_TASK_STACK_SIZE);
    if (task_handle != NULL) {
        osal_kthread_set_priority(task_handle, SLE_UART_TASK_PRIO);
    }
    /* M3：独立节拍，避免被消息队列阻塞（端口巡检/缺口重扫） */
    task_handle = osal_kthread_create((osal_kthread_handler)mesh_tick_task, 0, "SLEMeshTick",
                                      SLE_UART_TASK_STACK_SIZE);
#elif defined(CONFIG_SAMPLE_SUPPORT_SLE_UART_CLIENT_SAMPLE)
    task_handle = osal_kthread_create((osal_kthread_handler)sle_uart_client_task, 0, "SLEUartDongleTask",
                                      SLE_UART_TASK_STACK_SIZE);
#endif /* CONFIG_SAMPLE_SUPPORT_SLE_UART_CLIENT_SAMPLE */
    if (task_handle != NULL) {
        osal_kthread_set_priority(task_handle, SLE_UART_TASK_PRIO);
    }

    /* M5：RSSI 快判独立节拍（50ms），与转发行程分开，避免被消息队列阻塞 */
    task_handle = osal_kthread_create((osal_kthread_handler)mesh_rssi_task, 0, "SLEMeshRssi",
                                      SLE_UART_TASK_STACK_SIZE);
    if (task_handle != NULL) {
        osal_kthread_set_priority(task_handle, SLE_UART_TASK_PRIO);
    }
    osal_kthread_unlock();
}

/* Run the sle_uart_entry. */
app_run(sle_uart_entry);
