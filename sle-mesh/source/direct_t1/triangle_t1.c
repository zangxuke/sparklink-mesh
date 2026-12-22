/* Experimental ordinary SLE dual-role triangle; not proof of SLB Auxiliary Link. */
#include "common_def.h"
#include "soc_osal.h"
#include "app_init.h"
#include "securec.h"
#include "pinctrl.h"
#include "uart.h"
#include "sle_errcode.h"
#include "sle_device_discovery.h"
#include "sle_connection_manager.h"
#include "sle_ssap_client.h"
#include "sle_uart_server_adv.h"
#include "triangle_service.h"
#include <string.h>

#define CAP 160
#define ADV 1
static const sle_addr_t g_t2_addr = {.type=0, .addr={1,2,3,4,5,7}};
static volatile bool g_enabled, g_up, g_direct, g_ready, g_scanning, g_pending, g_busy;
static uint16_t g_up_conn, g_direct_conn, g_handle, g_mtu;
static unsigned long g_queue;
static uint8_t g_uart_buffer[512];
static uint8_t g_tx[CAP];
static ssapc_write_param_t g_write;
static uint32_t g_direct_rx, g_direct_tx;
typedef struct { uint8_t kind; uint16_t len; uint8_t data[CAP]; } event_t;

static void enqueue(uint8_t kind, const uint8_t *data, uint16_t len)
{
    if (data == NULL || len == 0 || len > CAP) return;
    event_t e = {.kind=kind, .len=len};
    (void)memcpy_s(e.data, sizeof(e.data), data, len);
    if (osal_msg_queue_write_copy(g_queue, &e, sizeof(e), 0) != OSAL_SUCCESS)
        osal_printk("[T1 DIRECT] event dropped: queue full\r\n");
}
static void uart_rx(const void *buf, uint16_t len, bool error)
{
    if (!error) enqueue(0, buf, len);
}
static void server_read(uint8_t id, uint16_t conn, ssaps_req_read_cb_t *p, errcode_t status)
{
    unused(id); unused(conn); unused(p); unused(status);
}
static void server_write(uint8_t id, uint16_t conn, ssaps_req_write_cb_t *p, errcode_t status)
{
    unused(id);
    if (status != ERRCODE_SUCC || p == NULL || p->value == NULL) return;
    osal_printk("[T1 DIRECT] RX from G conn=%u len=%u: %.*s\r\n", conn, p->length, p->length, p->value);
    uapi_uart_write(CONFIG_UART_BUS_ID, p->value, p->length, 0);
}
static void notify_rx(uint8_t id, uint16_t conn, ssapc_handle_value_t *p, errcode_t status)
{
    unused(id);
    if (conn != g_direct_conn || !g_direct || status != ERRCODE_SUCC || p == NULL || p->data == NULL) return;
    g_direct_rx++;
    osal_printk("[T1 DIRECT] RX DIRECT from T2 conn=%u len=%u rx_count=%u: %.*s\r\n",
        conn, p->data_len, g_direct_rx, p->data_len, p->data);
    enqueue(1, p->data, p->data_len);
}
static void write_done(uint8_t id, uint16_t conn, ssapc_write_result_t *p, errcode_t status)
{
    unused(id); unused(p);
    if (conn == g_direct_conn) g_busy = false;
    osal_printk("[T1 DIRECT] write confirm conn=%u status=0x%x\r\n", conn, status);
}
static void setup_fail(errcode_t status)
{
    osal_printk("[T1 DIRECT] setup failed 0x%x; disconnect T2\r\n", status);
    sle_disconnect_remote_device(&g_t2_addr);
}
static void exchange_start(uint16_t conn)
{
    ssap_exchange_info_t info = {.mtu_size=CONFIG_SLE_UART_MTU_SIZE, .version=1};
    errcode_t ret = ssapc_exchange_info_req(0, conn, &info);
    if (ret != ERRCODE_SUCC) setup_fail(ret);
}
static void conn_changed(uint16_t conn, const sle_addr_t *addr, sle_acb_state_t state,
    sle_pair_state_t pair, sle_disc_reason_t reason)
{
    if (addr == NULL) return;
    bool direct = addr->type == g_t2_addr.type && memcmp(addr->addr, g_t2_addr.addr, SLE_ADDR_LEN) == 0;
    osal_printk("[T1 DIRECT] peer=%s conn=%u state=%u reason=0x%x addr=%02x:**:**:**:%02x:%02x\r\n",
        direct ? "T2" : "G", conn, state, reason, addr->addr[0], addr->addr[4], addr->addr[5]);
    if (state == SLE_ACB_STATE_CONNECTED) {
        if (direct) {
            g_direct_conn=conn; g_direct=true; g_ready=false; g_busy=false; g_handle=0;
            if (pair == SLE_PAIR_NONE) {
                errcode_t ret=sle_pair_remote_device(addr);
                if (ret != ERRCODE_SUCC) setup_fail(ret);
            } else exchange_start(conn);
        } else { g_up_conn=conn; g_up=true; }
    } else if (state == SLE_ACB_STATE_DISCONNECTED || state == SLE_ACB_STATE_NONE) {
        if (direct) { g_ready=false; g_direct=false; g_pending=false; g_busy=false; g_handle=0; }
        else { g_up=false; }
    }
}
static void paired(uint16_t conn, const sle_addr_t *addr, errcode_t status)
{
    unused(addr);
    if (g_direct && conn == g_direct_conn) {
        if (status == ERRCODE_SUCC) exchange_start(conn); else setup_fail(status);
    }
}
static void exchange_done(uint8_t id, uint16_t conn, ssap_exchange_info_t *p, errcode_t status)
{
    if (!g_direct || conn != g_direct_conn) return;
    if (status != ERRCODE_SUCC || p == NULL) { setup_fail(status); return; }
    g_mtu=p->mtu_size;
    ssapc_find_structure_param_t find={.type=SSAP_FIND_TYPE_PROPERTY,.start_hdl=1,.end_hdl=0xffff};
    errcode_t ret=ssapc_find_structure(id,conn,&find);
    if (ret != ERRCODE_SUCC) setup_fail(ret);
}
static void property_found(uint8_t id, uint16_t conn, ssapc_find_property_result_t *p, errcode_t status)
{
    unused(id);
    if (g_direct && conn == g_direct_conn && status == ERRCODE_SUCC && p != NULL) g_handle=p->handle;
}
static void discovery_done(uint8_t id, uint16_t conn, ssapc_find_structure_result_t *p, errcode_t status)
{
    unused(id); unused(p);
    if (!g_direct || conn != g_direct_conn) return;
    if (status != ERRCODE_SUCC || g_handle == 0) { setup_fail(status); return; }
    g_ready=true; g_pending=false;
    osal_printk("[T1 DIRECT] T2 DIRECT READY conn=%u handle=%u mtu=%u G_link=%u\r\n",conn,g_handle,g_mtu,g_up);
}
static void enabled(errcode_t status) { g_enabled=(status == ERRCODE_SUCC); }
static void scan_enabled(errcode_t status)
{
    if (status != ERRCODE_SUCC) g_scanning=false;
    osal_printk("[T1 DIRECT] scan enable status=0x%x\r\n",status);
}
static void scan_result(sle_seek_result_info_t *p)
{
    if (p == NULL || g_pending || g_direct || !g_up) return;
    if (p->addr.type != g_t2_addr.type || memcmp(p->addr.addr,g_t2_addr.addr,SLE_ADDR_LEN) != 0) return;
    g_pending=true;
    errcode_t ret=sle_stop_seek();
    if (ret != ERRCODE_SUCC) g_pending=false;
    osal_printk("[T1 DIRECT] found T2; stop scan status=0x%x\r\n",ret);
}
static void scan_stopped(errcode_t status)
{
    g_scanning=false;
    if (!g_pending || g_direct) return;
    if (status != ERRCODE_SUCC) { g_pending=false; return; }
    /* Ordinary SLE connection: this does not configure SLB A-symbol resources. */
    sle_remove_paired_remote_device(&g_t2_addr);
    errcode_t ret=sle_connect_remote_device(&g_t2_addr);
    osal_printk("[T1 DIRECT] connect T2 status=0x%x G_link=%u\r\n",ret,g_up);
    if (ret != ERRCODE_SUCC) g_pending=false;
}
static void adv_enabled(uint32_t id,errcode_t status)
{
    osal_printk("[T1 DIRECT] announce id=%u status=0x%x\r\n",id,status);
}
static void direct_send(const uint8_t *data,uint16_t len)
{
    if (!g_ready || g_busy || len == 0 || len > sizeof(g_tx) || g_mtu <= 8 || len > g_mtu-8) return;
    g_busy=true;
    (void)memcpy_s(g_tx,sizeof(g_tx),data,len);
    g_write.handle=g_handle; g_write.type=SSAP_PROPERTY_TYPE_VALUE; g_write.data=g_tx; g_write.data_len=len;
    errcode_t ret=ssapc_write_req(0,g_direct_conn,&g_write);
    if (ret != ERRCODE_SUCC) g_busy=false; else g_direct_tx++;
    osal_printk("[T1 DIRECT] TX DIRECT T2 conn=%u G_link=%u status=0x%x: %.*s\r\n",
        g_direct_conn,g_up,ret,len,data);
}
static void *triangle_task(const char *arg)
{
    unused(arg);
    if (osal_msg_queue_create("direct_t1",16,&g_queue,0,sizeof(event_t)) != OSAL_SUCCESS) return NULL;
    uart_attr_t attr={.baud_rate=115200,.data_bits=UART_DATA_BIT_8,.stop_bits=UART_STOP_BIT_1,.parity=UART_PARITY_NONE};
    uart_pin_config_t pins={.tx_pin=CONFIG_UART_TXD_PIN,.rx_pin=CONFIG_UART_RXD_PIN,.cts_pin=PIN_NONE,.rts_pin=PIN_NONE};
    uart_buffer_config_t buffer={.rx_buffer=g_uart_buffer,.rx_buffer_size=sizeof(g_uart_buffer)};
    uapi_pin_set_mode(CONFIG_UART_TXD_PIN,CONFIG_UART_TXD_PIN_MODE);
    uapi_pin_set_mode(CONFIG_UART_RXD_PIN,CONFIG_UART_RXD_PIN_MODE);
#if defined(CONFIG_PINCTRL_SUPPORT_IE)
    uapi_pin_set_ie(CONFIG_UART_RXD_PIN,PIN_IE_ENABLE);
#endif
    uapi_uart_deinit(CONFIG_UART_BUS_ID);
    if (uapi_uart_init(CONFIG_UART_BUS_ID,&pins,&attr,NULL,&buffer) != ERRCODE_SUCC) return NULL;
    osal_msleep(5000);
    osal_printk("[T1 DIRECT V1] ordinary SLE dual-role experiment; wait G then connect T2\r\n");
    sle_announce_seek_callbacks_t dd={.sle_enable_cb=enabled,.seek_enable_cb=scan_enabled,
        .seek_disable_cb=scan_stopped,.seek_result_cb=scan_result,.announce_enable_cb=adv_enabled};
    sle_connection_callbacks_t cm={.connect_state_changed_cb=conn_changed,.pair_complete_cb=paired};
    ssapc_callbacks_t sc={.exchange_info_cb=exchange_done,.ssapc_find_property_cbk=property_found,
        .find_structure_cmp_cb=discovery_done,.notification_cb=notify_rx,.write_cfm_cb=write_done};
    sle_announce_seek_register_callbacks(&dd);
    sle_connection_register_callbacks(&cm);
    ssapc_register_callbacks(&sc);
    if (enable_sle() != ERRCODE_SUCC) return NULL;
    for (unsigned wait=0; !g_enabled && wait < 100; wait++) osal_msleep(100);
    if (!g_enabled) { osal_printk("[T1 DIRECT] SLE enable timeout\r\n"); return NULL; }
    sle_addr_t local={.type=0,.addr={1,2,3,4,5,6}};
    sle_set_local_addr(&local);
    if (triangle_service_init(server_read,server_write) != ERRCODE_SUCC) return NULL;
    sle_uart_server_adv_init();
    uapi_uart_register_rx_callback(CONFIG_UART_BUS_ID,UART_RX_CONDITION_FULL_OR_SUFFICIENT_DATA_OR_IDLE,1,uart_rx);
    unsigned tick=0;
    uint8_t line[CAP]; uint16_t used=0; bool overflow=false;
    while (1) {
        if ((tick % 25) == 0) {
            osal_printk("[T1 DIRECT] G_link=%u T2_link=%u direct_ready=%u tx=%u rx=%u\r\n",
                g_up,g_direct,g_ready,g_direct_tx,g_direct_rx);
            if (!g_up) sle_start_announce(ADV);
            if (g_up && !g_direct && !g_pending && !g_scanning) {
                sle_seek_param_t seek={0};seek.seek_phys=1;seek.seek_type[0]=1;seek.seek_interval[0]=100;seek.seek_window[0]=100;
                errcode_t ret=sle_set_seek_param(&seek);
                if (ret == ERRCODE_SUCC) {g_scanning=true;ret=sle_start_seek();if(ret != ERRCODE_SUCC)g_scanning=false;}
                osal_printk("[T1 DIRECT] scan for T2 while G connected status=0x%x\r\n",ret);
            }
            if (g_up && g_ready) {static const uint8_t probe[]="T1_DIRECT_PROBE\n";direct_send(probe,sizeof(probe)-1);}
        }
        event_t e; uint32_t size=sizeof(e);
        while (osal_msg_queue_read_copy(g_queue,&e,&size,0) == OSAL_SUCCESS) {
            if (e.kind == 1 && g_up) {
                static uint8_t evidence[200];
                static const uint8_t prefix[]="T1_DIRECT_RX:";
                memcpy_s(evidence,sizeof(evidence),prefix,sizeof(prefix)-1);
                memcpy_s(evidence+sizeof(prefix)-1,sizeof(evidence)-sizeof(prefix)+1,e.data,e.len);
                errcode_t ret=triangle_notify(g_up_conn,evidence,(uint16_t)(sizeof(prefix)-1+e.len));
                osal_printk("[T1 DIRECT] report to G conn=%u status=0x%x\r\n",g_up_conn,ret);
            } else if (e.kind == 0) {
                for(uint16_t n=0;n<e.len;n++) {
                    if(e.data[n]=='\r')continue;
                    if(e.data[n]!='\n') {if(used < sizeof(line)-1)line[used++]=e.data[n];else overflow=true;continue;}
                    if(!overflow && used) {
                        line[used++]='\n';
                        if(used>3 && line[0]=='T' && line[1]=='2' && line[2]==':')direct_send(line+3,used-3);
                        else if(g_up)triangle_notify(g_up_conn,line,used);
                    }
                    used=0;overflow=false;
                }
            }
            size=sizeof(e);
        }
        tick++;osal_msleep(200);
    }
    return NULL;
}
static void triangle_entry(void)
{
    osal_task *task=osal_kthread_create((osal_kthread_handler)triangle_task,0,"DirectT1",0x1800);
    if(task != NULL)osal_kthread_set_priority(task,28);
}
app_run(triangle_entry);
