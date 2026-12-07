// Tính phí giao hàng.
#include <cmath>
#include <cstdint>
#include <stdexcept>
#include <string>

uint32_t tinh_phi_ship(uint16_t khoi_luong_g, uint16_t khoang_cach_km, std::string hang) {
    if (khoi_luong_g < 100u)
        throw std::invalid_argument("Khối lượng phải từ 100 đến 30000 g");
    if (khoang_cach_km < 1u || khoang_cach_km > 2000u)
        throw std::invalid_argument("Khoảng cách phải từ 1 đến 2000 km");

    uint32_t giam;
    if (hang == "thuong") giam = 0u;
    else if (hang == "bac") giam = 10u;
    else if (hang == "vang") giam = 20u;
    else throw std::invalid_argument("Hạng thành viên không hợp lệ: " + hang);

    const bool noi_thanh = khoang_cach_km < 50u;
    uint32_t cuoc_co_ban;
    if (noi_thanh) cuoc_co_ban = 15000u;
    else if (khoang_cach_km <= 300u) cuoc_co_ban = 25000u;
    else cuoc_co_ban = 40000u;
    if (noi_thanh && hang == "vang") cuoc_co_ban = 0u;

    const uint32_t so_nac =
        khoi_luong_g > 2000u ? (khoi_luong_g - 2000u + 999u) / 1000u : 0u;

    const uint32_t tien_x100 = (cuoc_co_ban + 5000u * so_nac) * (100u - giam);
    return static_cast<uint32_t>(std::nearbyint(tien_x100 / 100000.0)) * 1000u;
}
