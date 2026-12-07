/* Xử lý mảng (bản đúng). Mảng C = con trỏ const + số phần tử.
 * C không có exception: exit khác 0 = báo lỗi. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

static int so_sanh(const void* a, const void* b) {
    const int32_t x = *(const int32_t*)a;
    const int32_t y = *(const int32_t*)b;
    return (x > y) - (x < y);
}

int32_t phan_tu_nho_thu_k(const int32_t* ds, uint32_t ds_len, uint32_t k) {
    int32_t* ban_sao;
    int32_t ket_qua;

    if (k < 1u || k > ds_len) exit(1);

    /* Sắp xếp trên bản sao: không được sửa mảng đầu vào */
    ban_sao = malloc(ds_len * sizeof *ban_sao);
    if (ban_sao == NULL) exit(1);
    memcpy(ban_sao, ds, ds_len * sizeof *ban_sao);
    qsort(ban_sao, ds_len, sizeof *ban_sao, so_sanh);
    ket_qua = ban_sao[k - 1u];
    free(ban_sao);
    return ket_qua;
}

int32_t gia_tri_lon_nhat(const int32_t* ds, uint32_t ds_len) {
    uint32_t i;
    int32_t lon_nhat;

    if (ds_len == 0u) exit(1);
    lon_nhat = ds[0];
    for (i = 1u; i < ds_len; ++i) {
        if (ds[i] > lon_nhat) lon_nhat = ds[i];
    }
    return lon_nhat;
}

double trung_binh(const double* ds, uint32_t ds_len) {
    uint32_t i;
    double tong = 0.0;

    if (ds_len == 0u) exit(1);
    for (i = 0u; i < ds_len; ++i) tong += ds[i];
    return tong / ds_len;
}
