def tinh_tong(a, b):
    return a + b


def chia(a, b):
    if b == 0:
        raise ZeroDivisionError("b = 0")
    return a / b
