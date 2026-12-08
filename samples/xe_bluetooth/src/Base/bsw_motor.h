#ifndef BSW_MOTOR_H
#define BSW_MOTOR_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

void bsw_motor_init(void);
/* -255..255 cho mỗi bánh; âm = quay lùi. */
void bsw_motor_dat(int16_t trai, int16_t phai);

#ifdef __cplusplus
}
#endif
#endif
