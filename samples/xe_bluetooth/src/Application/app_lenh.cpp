#include "app_lenh.h"

lenh_t app_lenh_giai_ma(char c)
{
    switch (c) {
    case 'F': case 'f': return LENH_TIEN;
    case 'B': case 'b': return LENH_LUI;
    case 'L': case 'l': return LENH_TRAI;
    case 'R': case 'r': return LENH_PHAI;
    case 'S': case 's': return LENH_DUNG;
    default:            return LENH_KHONG_HOP_LE;
    }
}

int16_t app_lenh_pwm_tu_muc(char c)
{
    if (c < '0' || c > '9') return -1;
    return (int16_t)((c - '0') * PWM_MAX / 9);
}
