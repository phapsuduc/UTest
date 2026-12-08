#ifndef APP_DIEU_KHIEN_H
#define APP_DIEU_KHIEN_H

#include "app_types.h"

/* Tốc độ hai bánh (-255..255) cho một lệnh. Rẽ = bánh trong chạy 1/2 tốc độ. */
void app_tinh_banh(lenh_t lenh, uint8_t pwm, int16_t *trai, int16_t *phai);

/* Tiến từ hien_tai về muc_tieu, mỗi lần tối đa `buoc` đơn vị. */
int16_t app_gioi_han_tang_toc(int16_t hien_tai, int16_t muc_tieu, uint8_t buoc);

/* true nếu đã quá THOI_GIAN_MAT_TH_MS kể từ lệnh cuối (đúng cả khi millis() quay vòng). */
bool app_mat_tin_hieu(uint32_t bay_gio_ms, uint32_t lan_cuoi_ms);

void app_init(void);
void app_chu_ky(void);     /* gọi mỗi 10 ms từ loop() */

#endif
