#include "app_dieu_khien.h"
#include "app_lenh.h"
#include "../Base/bsw_motor.h"
#include "../Base/bsw_bt.h"

static lenh_t   s_lenh = LENH_DUNG;
static uint8_t  s_pwm = 0;
static uint32_t s_lan_cuoi_ms = 0;
static int16_t  s_trai = 0, s_phai = 0;

void app_tinh_banh(lenh_t lenh, uint8_t pwm, int16_t *trai, int16_t *phai)
{
    int16_t v = (int16_t)pwm;
    switch (lenh) {
    case LENH_TIEN: *trai = v;      *phai = v;      break;
    case LENH_LUI:  *trai = -v;     *phai = -v;     break;
    case LENH_TRAI: *trai = v / 2;  *phai = v;      break;
    case LENH_PHAI: *trai = v;      *phai = v / 2;  break;
    default:        *trai = 0;      *phai = 0;      break;
    }
}

int16_t app_gioi_han_tang_toc(int16_t hien_tai, int16_t muc_tieu, uint8_t buoc)
{
    int16_t chenh = muc_tieu - hien_tai;
    if (chenh > buoc)  return hien_tai + buoc;
    if (chenh < -buoc) return hien_tai - buoc;
    return muc_tieu;
}

bool app_mat_tin_hieu(uint32_t bay_gio_ms, uint32_t lan_cuoi_ms)
{
    return (uint32_t)(bay_gio_ms - lan_cuoi_ms) > THOI_GIAN_MAT_TH_MS;
}

void app_init(void)
{
    s_lenh = LENH_DUNG;
    s_pwm = 0;
    s_lan_cuoi_ms = bsw_thoi_gian_ms();
}

void app_chu_ky(void)
{
    char c;
    int16_t muc_tieu_trai, muc_tieu_phai;
    uint32_t bay_gio = bsw_thoi_gian_ms();

    while (bsw_bt_doc(&c)) {
        lenh_t lenh = app_lenh_giai_ma(c);
        int16_t pwm = app_lenh_pwm_tu_muc(c);
        if (lenh != LENH_KHONG_HOP_LE) { s_lenh = lenh; s_lan_cuoi_ms = bay_gio; }
        else if (pwm >= 0)             { s_pwm = (uint8_t)pwm; s_lan_cuoi_ms = bay_gio; }
    }
    if (app_mat_tin_hieu(bay_gio, s_lan_cuoi_ms)) s_lenh = LENH_DUNG;

    app_tinh_banh(s_lenh, s_pwm, &muc_tieu_trai, &muc_tieu_phai);
    s_trai = app_gioi_han_tang_toc(s_trai, muc_tieu_trai, BUOC_TANG_TOC);
    s_phai = app_gioi_han_tang_toc(s_phai, muc_tieu_phai, BUOC_TANG_TOC);
    bsw_motor_dat(s_trai, s_phai);
}
