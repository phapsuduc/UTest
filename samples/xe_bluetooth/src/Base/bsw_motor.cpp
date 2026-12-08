/* Driver L298N trên ESP32 (Arduino core 2.x, API ledc cũ). */
#include <Arduino.h>
#include "bsw_motor.h"

static const int ENA = 25, IN1 = 26, IN2 = 27;   /* bánh trái */
static const int ENB = 14, IN3 = 12, IN4 = 13;   /* bánh phải */
static const int KENH_A = 0, KENH_B = 1;

static void dat_mot_banh(int en_kenh, int in_a, int in_b, int16_t v)
{
    digitalWrite(in_a, v > 0 ? HIGH : LOW);
    digitalWrite(in_b, v < 0 ? HIGH : LOW);
    ledcWrite(en_kenh, (uint32_t)abs(v));
}

extern "C" void bsw_motor_init(void)
{
    const int chan[] = {IN1, IN2, IN3, IN4};
    for (int p : chan) pinMode(p, OUTPUT);
    ledcSetup(KENH_A, 1000, 8); ledcAttachPin(ENA, KENH_A);
    ledcSetup(KENH_B, 1000, 8); ledcAttachPin(ENB, KENH_B);
    bsw_motor_dat(0, 0);
}

extern "C" void bsw_motor_dat(int16_t trai, int16_t phai)
{
    dat_mot_banh(KENH_A, IN1, IN2, trai);
    dat_mot_banh(KENH_B, IN3, IN4, phai);
}
