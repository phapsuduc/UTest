/* Kiểu dữ liệu chung của tầng Application. */
#ifndef APP_TYPES_H
#define APP_TYPES_H

#include <stdint.h>
#include <stdbool.h>

typedef enum {
    LENH_DUNG = 0,
    LENH_TIEN,
    LENH_LUI,
    LENH_TRAI,
    LENH_PHAI,
    LENH_KHONG_HOP_LE
} lenh_t;

#define PWM_MAX            255
#define THOI_GIAN_MAT_TH_MS 500u   /* quá 500 ms không nhận lệnh thì dừng xe */
#define BUOC_TANG_TOC       15      /* mỗi chu kỳ 10 ms đổi tối đa 15 đơn vị PWM */

#endif
