// Xếp loại điểm (bản đúng).
#include <cstdint>
#include <stdexcept>

static void kiem_tra(float diem) {
    if (!(diem >= 0.0f && diem <= 10.0f))
        throw std::out_of_range("Điểm phải từ 0 đến 10");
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
    if (diem > 100u) throw std::out_of_range("Điểm phải từ 0 đến 100");
    // Tổng tối đa 355: cần kiểu rộng hơn uint8_t
    const uint16_t tong = static_cast<uint16_t>(diem + diem_thuong);
    return static_cast<uint8_t>(tong > 100u ? 100u : tong);
}
