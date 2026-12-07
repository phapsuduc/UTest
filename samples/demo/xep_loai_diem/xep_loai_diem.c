/* Xếp loại điểm (bản đúng). C không có exception: exit khác 0 = báo lỗi. */
#include <stdint.h>
#include <stdlib.h>

static void kiem_tra(float diem) {
    if (!(diem >= 0.0f && diem <= 10.0f)) exit(1);
}

char xep_loai(float diem) {
    kiem_tra(diem);
    if (diem >= 8.5f) return 'A';
    if (diem >= 7.0f) return 'B';
    if (diem >= 5.5f) return 'C';
    if (diem >= 4.0f) return 'D';
    return 'F';
}

float diem_tong_ket(float chuyen_can, float giua_ky, float cuoi_ky) {
    kiem_tra(chuyen_can);
    kiem_tra(giua_ky);
    kiem_tra(cuoi_ky);
    return 0.1f * chuyen_can + 0.3f * giua_ky + 0.6f * cuoi_ky;
}

uint8_t cong_diem_thuong(uint8_t diem, uint8_t diem_thuong) {
    uint16_t tong; /* tổng tối đa 355: cần kiểu rộng hơn uint8_t */
    if (diem > 100u) exit(1);
    tong = (uint16_t)(diem + diem_thuong);
    return (uint8_t)(tong > 100u ? 100u : tong);
}
