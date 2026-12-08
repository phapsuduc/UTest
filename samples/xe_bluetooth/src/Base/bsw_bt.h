#ifndef BSW_BT_H
#define BSW_BT_H

#include <stdint.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

void bsw_bt_init(const char *ten);
/* Lấy 1 ký tự nếu có; false khi bộ đệm rỗng. */
bool bsw_bt_doc(char *c);
uint32_t bsw_thoi_gian_ms(void);

#ifdef __cplusplus
}
#endif
#endif
