/* Tính phí giao hàng (bản đúng). C không có exception: exit khác 0 = báo lỗi. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

uint32_t tinh_phi_ship(uint16_t khoi_luong_g, uint16_t khoang_cach_km, const char* hang) {
    uint32_t giam;
    uint32_t cuoc_co_ban;
    uint32_t so_nac = 0;
    uint32_t tien_x100;
    int noi_thanh;

    if (khoi_luong_g < 100u || khoi_luong_g > 30000u) exit(1);
    if (khoang_cach_km < 1u || khoang_cach_km > 2000u) exit(1);

    if (strcmp(hang, "thuong") == 0) giam = 0u;
    else if (strcmp(hang, "bac") == 0) giam = 10u;
    else if (strcmp(hang, "vang") == 0) giam = 20u;
    else exit(1);

    noi_thanh = khoang_cach_km <= 50u;
    if (noi_thanh) cuoc_co_ban = 15000u;
    else if (khoang_cach_km <= 300u) cuoc_co_ban = 25000u;
    else cuoc_co_ban = 40000u;
    if (noi_thanh && strcmp(hang, "vang") == 0) cuoc_co_ban = 0u;

    /* Số nấc 1000 g vượt quá 2000 g đầu, phần lẻ tính tròn lên */
    if (khoi_luong_g > 2000u) so_nac = (khoi_luong_g - 2000u + 999u) / 1000u;

    /* Tính bằng số nguyên để làm tròn chính xác: đúng 500 thì làm tròn lên */
    tien_x100 = (cuoc_co_ban + 5000u * so_nac) * (100u - giam);
    return (tien_x100 + 50000u) / 100000u * 1000u;
}
