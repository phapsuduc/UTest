"""Xếp loại điểm (bản đúng)."""


def _kiem_tra(diem):
    if not 0 <= diem <= 10:
        raise ValueError(f"Điểm phải từ 0 đến 10, nhận được {diem}")


def xep_loai(diem):
    _kiem_tra(diem)
    if diem >= 8.5:
        return "A"
    if diem >= 7.0:
        return "B"
    if diem >= 5.5:
        return "C"
    if diem >= 4.0:
        return "D"
    return "F"


def diem_tong_ket(chuyen_can, giua_ky, cuoi_ky):
    for diem in (chuyen_can, giua_ky, cuoi_ky):
        _kiem_tra(diem)
    return 0.1 * chuyen_can + 0.3 * giua_ky + 0.6 * cuoi_ky


def cong_diem_thuong(diem, diem_thuong):
    if not 0 <= diem <= 100:
        raise ValueError(f"Điểm phải từ 0 đến 100, nhận được {diem}")
    return min(diem + diem_thuong, 100)
