"""Xử lý mảng (bản đúng)."""


def phan_tu_nho_thu_k(ds, k):
    if not 1 <= k <= len(ds):
        raise ValueError(f"k phải từ 1 đến {len(ds)}, nhận được {k}")
    return sorted(ds)[k - 1]


def gia_tri_lon_nhat(ds):
    if not ds:
        raise ValueError("Danh sách rỗng")
    lon_nhat = ds[0]
    for i in range(1, len(ds)):
        if ds[i] > lon_nhat:
            lon_nhat = ds[i]
    return lon_nhat


def trung_binh(ds):
    if not ds:
        raise ValueError("Danh sách rỗng")
    return sum(ds) / len(ds)
