/**
 * Copyright (c) HiSilicon (Shanghai) Technologies Co., Ltd. 2023-2026. All rights reserved.
 *
 * @if Eng
 * @brief Declares the public interface of the SLE UART client.
 * @else
 * @brief 声明 SLE UART 客户端的公共接口。
 * @endif
 *
 * History: \n
 * 2024-05-18, Create file. \n
 */

#ifndef SLE_UART_CLIENT_H
#define SLE_UART_CLIENT_H

#include <stdint.h>
#include "sle_ssap_client.h"

#ifdef __cplusplus
#if __cplusplus
extern "C" {
#endif /* __cplusplus */
#endif /* __cplusplus */

/**
 * @if Eng
 * @brief Initializes the feature implemented by \c sle_uart_client_init.
 * @else
 * @brief 初始化 \c sle_uart_client_init 对应的功能。
 * @endif
 */
void sle_uart_client_init(ssapc_notification_callback notification_cb, ssapc_indication_callback indication_cb);
ssapc_write_param_t *get_g_sle_uart_send_param(void);
uint16_t sle_uart_client_get_handle(uint16_t conn_id);
void sle_uart_client_poll_switch(void);
errcode_t sle_uart_start_scan(void);

/**
 * @if Eng
 * @brief Reports whether the SLE link is connected.
 * @else
 * @brief 返回 SLE 链路是否已连接。
 * @endif
 */
uint16_t sle_uart_client_is_connected(void);

/**
 * @if Eng
 * @brief Starts scanning for the target SLE server.
 * @else
 * @brief 开始扫描目标 SLE 服务端。
 * @endif
 */
void sle_uart_client_start_scan(void);

/* target: 0 = both, 1 = T1, 2 = T2. */
uint16_t sle_uart_client_peer_number(uint16_t conn_id);
void sle_uart_client_send(uint16_t target, const uint8_t *data, uint16_t length);
void sle_uart_client_poll(void);

/* M4：双连常备——按对端尾字节取 conn_id，取不到返回 0xFFFF */
uint16_t sle_uart_client_conn_by_tail(uint8_t tail);
/* M4：业务活动连接：首选在则首选，否则备选；都没有返回 0xFFFF */
uint16_t sle_uart_client_active_conn(void);
/* M5：RSSI 快判轮询（每 50ms 调用一次） */
void sle_uart_client_rssi_poll(void);
/* M6：20ms 双向心跳（几十毫秒级判死） */
uint8_t sle_uart_client_hb_on_rx(uint16_t conn_id, uint8_t *data, uint16_t len);
void sle_uart_client_hb_tick(void);
extern unsigned long g_sle_uart_client_msgq_id;

/* M3：上行目标（首选/备选），编固件时按节点改这两个宏 */
#ifndef SLE_UPSTREAM_TAIL
#define SLE_UPSTREAM_TAIL               0x62
#endif
#ifndef SLE_UPSTREAM_TAIL2
#define SLE_UPSTREAM_TAIL2              0x63
#endif

#ifdef __cplusplus
#if __cplusplus
}
#endif /* __cplusplus */
#endif /* __cplusplus */

#endif
