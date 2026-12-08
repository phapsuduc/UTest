#include <Arduino.h>
#include <BluetoothSerial.h>
#include "bsw_bt.h"

static BluetoothSerial s_bt;

extern "C" void bsw_bt_init(const char *ten) { s_bt.begin(ten); }

extern "C" bool bsw_bt_doc(char *c)
{
    if (s_bt.available() <= 0) return false;
    *c = (char)s_bt.read();
    return true;
}

extern "C" uint32_t bsw_thoi_gian_ms(void) { return millis(); }
