/* Xe điều khiển Bluetooth – ESP32. Chỉ nối 2 tầng, không có logic. */
#include "src/Base/bsw_motor.h"
#include "src/Base/bsw_bt.h"
#include "src/Application/app_dieu_khien.h"

void setup()
{
    bsw_motor_init();
    bsw_bt_init("XE_CLB");
    app_init();
}

void loop()
{
    app_chu_ky();
    delay(10);
}
