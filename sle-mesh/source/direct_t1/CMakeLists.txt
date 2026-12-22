set(SOURCES ${SOURCES}
    ${CMAKE_CURRENT_SOURCE_DIR}/triangle_t1.c
    ${CMAKE_CURRENT_SOURCE_DIR}/triangle_service.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../sle_uart_server/src/sle_uart_server_adv.c
    PARENT_SCOPE)
set(PUBLIC_HEADER ${PUBLIC_HEADER}
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}/../sle_uart_server/src
    PARENT_SCOPE)
