#ifndef TRIANGLE_SERVICE_H
#define TRIANGLE_SERVICE_H
#include "sle_ssap_server.h"
errcode_t triangle_service_init(ssaps_read_request_callback read_cb, ssaps_write_request_callback write_cb);
errcode_t triangle_notify(uint16_t conn, const uint8_t *data, uint16_t len);
#endif
