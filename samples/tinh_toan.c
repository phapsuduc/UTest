#include <stdlib.h>

int tinh_tong(int a, int b) { return a + b; }

double chia(double a, double b) {
    if (b == 0) exit(1); /* C has no exceptions: non-zero exit = error */
    return a / b;
}
