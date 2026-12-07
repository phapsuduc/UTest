// Xử lý mảng.
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <vector>

int32_t phan_tu_nho_thu_k(std::vector<int32_t> ds, uint32_t k) {
    std::sort(ds.begin(), ds.end());
    ds.erase(std::unique(ds.begin(), ds.end()), ds.end());
    if (k < 1u || k > ds.size()) throw std::out_of_range("k không hợp lệ");
    return ds[k - 1u];
}

int32_t gia_tri_lon_nhat(std::vector<int32_t> ds) {
    if (ds.empty()) throw std::invalid_argument("Danh sách rỗng");
    int32_t lon_nhat = ds[0];
    for (std::size_t i = 1; i + 1 < ds.size(); ++i) {
        if (ds[i] > lon_nhat) lon_nhat = ds[i];
    }
    return lon_nhat;
}

double trung_binh(std::vector<double> ds) {
    if (ds.empty()) return 0.0;
    double tong = 0;
    for (double x : ds) tong += x;
    return tong / ds.size();
}
