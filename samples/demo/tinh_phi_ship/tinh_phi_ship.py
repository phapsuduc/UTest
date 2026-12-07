"""Tính phí giao hàng (bản đúng)."""

# Phần trăm giảm giá theo hạng thành viên
GIAM_GIA = {"thuong": 0, "bac": 10, "vang": 20}


def tinh_phi_ship(khoi_luong_g, khoang_cach_km, hang):
    if not 100 <= khoi_luong_g <= 30000:
        raise ValueError("Khối lượng phải từ 100 đến 30000 g")
    if not 1 <= khoang_cach_km <= 2000:
        raise ValueError("Khoảng cách phải từ 1 đến 2000 km")
    if hang not in GIAM_GIA:
        raise ValueError(f"Hạng thành viên không hợp lệ: {hang}")

    noi_thanh = khoang_cach_km <= 50
    if noi_thanh:
        cuoc_co_ban = 15000
    elif khoang_cach_km <= 300:
        cuoc_co_ban = 25000
    else:
        cuoc_co_ban = 40000
    if hang == "vang" and noi_thanh:
        cuoc_co_ban = 0

    # Số nấc 1000 g vượt quá 2000 g đầu, phần lẻ tính tròn lên
    so_nac = (max(0, khoi_luong_g - 2000) + 999) // 1000
    phu_phi = 5000 * so_nac

    # Tính bằng số nguyên để làm tròn chính xác: đúng 500 thì làm tròn lên
    tien_x100 = (cuoc_co_ban + phu_phi) * (100 - GIAM_GIA[hang])
    return (tien_x100 + 50000) // 100000 * 1000
