#ifndef APP_LENH_H
#define APP_LENH_H

#include "app_types.h"

/* Ký tự từ app điện thoại -> lệnh. F/B/L/R/S, chữ thường cũng nhận. */
lenh_t app_lenh_giai_ma(char c);

/* Ký tự '0'..'9' -> PWM 0..255 (tỉ lệ, làm tròn xuống). Ký tự khác: -1. */
int16_t app_lenh_pwm_tu_muc(char c);

#endif
