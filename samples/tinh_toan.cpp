#include <stdexcept>

int tinh_tong(int a, int b) { return a + b; }

double chia(double a, double b) {
    if (b == 0) throw std::invalid_argument("b = 0");
    return a / b;
}
