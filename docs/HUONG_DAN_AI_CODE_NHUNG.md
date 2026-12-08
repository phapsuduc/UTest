# Hướng dẫn: nhờ AI viết code nhúng có thể kiểm thử

Tài liệu này dành cho thành viên câu lạc bộ dùng Arduino, ESP32 hoặc STM32. Mục tiêu là code do AI viết vẫn test được trên máy tính bằng UTest.

## 1. Tách Base SW và Application SW

Base SW là phần nói chuyện với phần cứng và thư viện: `digitalWrite`, `analogRead`, `BluetoothSerial`, `QTR.read`… Application SW là phần logic thuần: tính tốc độ hai bánh, kiểm tra mất tín hiệu, chuyển lệnh thành hành động. Cách chia này giống AUTOSAR. Khi đổi chip, chỉ cần viết lại Base SW; Application giữ nguyên.

Nhờ tách như vậy, Application chạy được trên PC. Khi test, UTest thay Base SW bằng stub do người kiểm thử viết. Không cần mạch, không cần xe, và test lặp lại được.

## 2. Cây thư mục cho Arduino IDE

Arduino IDE biên dịch file trong `src/` và các thư mục con của nó.

```
ten_project/
├── ten_project.ino        (chỉ setup() và loop(): khởi tạo Base, gọi Application)
└── src/
    ├── Base/              (bsw_*.h / bsw_*.cpp: chỉ nơi này được #include Arduino.h hoặc thư viện)
    └── Application/       (app_*.h / app_*.cpp: chỉ logic)
```

Quy ước include:

- Trong file Application: `#include "../Base/bsw_motor.h"`
- Trong file `.ino`: `#include "src/Base/bsw_motor.h"`

Với STM32CubeIDE, giữ nguyên ý tưởng: Base và Application nằm trong hai thư mục riêng, Base là nơi duy nhất gọi HAL. Với PlatformIO, dùng `src/Base` và `src/Application` như trên; PlatformIO biên dịch cả thư mục con của `src/`.

## 3. Luật cho tầng Application

1. Không `#include <Arduino.h>` và không include thư viện phần cứng nào.
2. Chỉ dùng header chuẩn: `<stdint.h>`, `<stdbool.h>`, `<string.h>`…
3. Dùng kiểu có độ rộng cố định: `uint8_t`, `int16_t`, `uint32_t`. Trên Arduino Uno, `int` dài 16 bit; trên PC, `int` dài 32 bit. Nếu dùng `int`, kết quả test trên PC và trên board có thể khác nhau.
4. Hàm logic nhận giá trị qua tham số và trả kết quả bằng `return` hoặc ghi qua con trỏ. Hàm logic không tự đọc cảm biến.
5. Hàm Base chỉ được gọi từ một hàm chu kỳ nhỏ, ví dụ `app_chu_ky()`. Hàm này đọc Base, gọi logic, rồi ghi Base.
6. Header Base bọc khai báo trong `extern "C" { … }` để dùng được cả trong C và C++.
7. Thời gian lấy từ hàm Base như `bsw_thoi_gian_ms()`. Không gọi `millis()` trực tiếp trong Application.

## 4. Prompt mẫu gửi cho AI

Sao chép khối dưới đây, sửa phần trong ngoặc vuông, rồi dán vào AI:

```text
Tôi viết code cho [Arduino Uno / ESP32 / STM32] bằng [Arduino IDE / PlatformIO / STM32CubeIDE].
Hãy tổ chức code theo cây thư mục sau:

ten_project/
├── ten_project.ino   (chỉ setup() và loop(): khởi tạo Base, gọi Application)
└── src/
    ├── Base/         (bsw_*.h, bsw_*.cpp: chỉ đây được include Arduino.h hoặc thư viện phần cứng)
    └── Application/  (app_*.h, app_*.cpp: chỉ logic)

Luật cho Application:
- Không include Arduino.h hay thư viện phần cứng. Chỉ dùng <stdint.h>, <stdbool.h>, <string.h>.
- Dùng uint8_t, int16_t, uint32_t thay cho int.
- Hàm logic nhận giá trị qua tham số, trả kết quả bằng return hoặc qua con trỏ. Không tự đọc cảm biến.
- Hàm Base đặt tên bsw_*, chỉ được gọi từ một hàm chu kỳ app_chu_ky().
- Header Base bọc khai báo trong extern "C" { } .
- Thời gian lấy từ bsw_thoi_gian_ms(), không gọi millis() trực tiếp.
- Application include Base bằng #include "../Base/bsw_xxx.h"; file .ino include bằng #include "src/Base/bsw_xxx.h".

Bước 1: chỉ in ra cây thư mục và mọi file .h với các khai báo hàm (prototype). Chưa viết thân hàm.
Bước 2: đợi tôi xác nhận.
Bước 3: sau khi tôi đồng ý, mới viết toàn bộ code.

Tính năng: [mô tả ngắn, ví dụ: điều khiển xe bằng lệnh Bluetooth, dừng khi mất tín hiệu quá 500 ms]
```

Sau bước 1, kiểm tra kỹ các prototype. Nếu một hàm Application đọc cảm biến hoặc gọi `millis()`, yêu cầu AI sửa trước khi viết thân hàm.

## 5. Nộp lên UTest

Ví dụ đầy đủ nằm trong `samples/xe_bluetooth/`.

**Bước A: chọn file.** File chính (main file) là file `.cpp` của Application cần test, ví dụ `app_dieu_khien.cpp`. Bấm "Chọn thư mục" và chọn thư mục `src/`. UTest giữ nguyên `Base/` và `Application/`, nên `#include "../Base/..."` chạy như trên máy thật; file không phải `.h`/`.cpp` (ví dụ `.ino`) tự bị bỏ qua. Giới hạn: tối đa 50 file, tổng 1 MB, không đặt tên bắt đầu bằng `utest_`. File `.cpp` nằm trong thư mục tên `Base` (cấp nào cũng được) không được biên dịch vì nó gọi Arduino; chỉ header của Base được dùng, còn thân hàm Base lấy từ stub ở bước B.

**Bước B: viết stub cho hàm `bsw_*`.** Người kiểm thử viết stub trong ô "Stub (C/C++)" của hợp đồng. Stub thay Base SW khi chạy test. Ví dụ với `bsw_motor_dat(int16_t trai, int16_t phai)` và `uint32_t bsw_thoi_gian_ms(void)`:

```cpp
#include <stdint.h>
uint32_t g_ms = 0;                       // thời gian giả; muốn đổi theo test case thì xem bước E
extern "C" void bsw_motor_dat(int16_t trai, int16_t phai) { (void)trai; (void)phai; }
extern "C" uint32_t bsw_thoi_gian_ms(void) { return g_ms; }
```

Header có `extern "C"` thì định nghĩa trong stub cũng viết `extern "C"`. Nếu header là C thuần, bỏ `extern "C"`.

**Bước C: khai báo kiểu.**
- Tham số hoặc giá trị trả về là enum (ví dụ `lenh_t`): trong hợp đồng, chọn kiểu nguyên (ví dụ `uint32`), rồi điền ô "kiểu C" là `lenh_t`. Giá trị test vẫn là số.
- Tham số ghi kết quả qua con trỏ (ví dụ `int16_t *trai`): chọn hướng "out (con trỏ)". Test case chỉ nhập tham số "vào". Giá trị mong đợi là một đối tượng có tên từng tham số ra, ví dụ:

```json
{"trai": 127, "phai": 255}
```

Nếu hàm có giá trị trả về, thêm khóa `"return"` vào đối tượng đó. Hàm `void` thì không có khóa `"return"`.

**Bước D: chạy.** Bấm chạy. Nếu một test báo `BLOCKED` với "Invalid test input", kiểm tra lại kiểu và khoảng giá trị của tham số.

**Bước E: hàm `void` có trạng thái (ví dụ `app_chu_ky()`).** Test case không gọi thẳng hàm này, vì nó không nhận gì và không trả gì. Người kiểm thử viết thêm trong stub một hàm kịch bản: hàm này đặt giờ giả và lệnh Bluetooth giả, gọi `app_init()` rồi `app_chu_ky()` n lần, và trả về giá trị motor nhận được qua tham số out. Sau đó khai báo hàm kịch bản trong hợp đồng như một hàm bình thường. Dev không viết hàm này, vì nó đã có sẵn trong stub.

```cpp
#include "bsw_motor.h"
#include "bsw_bt.h"
#include "app_dieu_khien.h"
static const char *g_bt = "";
static uint32_t g_ms = 0;
static int16_t g_trai = 0, g_phai = 0;
void bsw_motor_dat(int16_t trai, int16_t phai) { g_trai = trai; g_phai = phai; }   // ghi lại lần gọi
bool bsw_bt_doc(char *c) { if (!*g_bt) return false; *c = *g_bt++; return true; }
uint32_t bsw_thoi_gian_ms(void) { return g_ms; }

void kb_chu_ky(char muc, char lenh, uint8_t so_chu_ky, int16_t *trai, int16_t *phai)
{
    static char buf[3];
    buf[0] = muc; buf[1] = lenh; buf[2] = 0;
    g_ms = 0; app_init(); g_bt = buf;
    for (uint8_t i = 0; i < so_chu_ky; i++) { app_chu_ky(); g_ms += 10; }
    *trai = g_trai; *phai = g_phai;
}
```

Hợp đồng: `kb_chu_ky(muc: char, lenh: char, so_chu_ky: uint8, trai: int16 out, phai: int16 out)`. Ví dụ test case `["9", "F", 60]` có expected `{"trai": 120, "phai": 120}`: sau 500 ms không có lệnh mới, xe tự giảm tốc mỗi chu kỳ 15.

## 6. Lưu ý

- Test chỉ kiểm tra logic. Việc đúng chân, đúng chân ngắt hay đúng tần số vẫn phải kiểm tra trên phần cứng.
- Một stub tốt chỉ trả giá trị đã định sẵn. Không đưa logic thật vào stub.
- Khi AI đổi tên hàm `bsw_*`, phải cập nhật stub trong UTest.
