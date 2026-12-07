"""Xử lý mảng."""


def phan_tu_nho_thu_k(ds, k):
    sap_xep = sorted(set(ds))
    if not 1 <= k <= len(sap_xep):
        raise ValueError(f"k phải từ 1 đến {len(sap_xep)}, nhận được {k}")
    return sap_xep[k - 1]


def gia_tri_lon_nhat(ds):
    if not ds:
        raise ValueError("Danh sách rỗng")
    lon_nhat = ds[0]
    for i in range(1, len(ds) - 1):
        if ds[i] > lon_nhat:
            lon_nhat = ds[i]
    return lon_nhat


def trung_binh(ds):
    if not ds:
        return 0.0
    return sum(ds) / len(ds)
