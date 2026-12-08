# Thử UTest với code nhúng thật: xe điều khiển Bluetooth (ESP32)

Ngày 08/12/2026. Code mẫu nằm ở `samples/xe_bluetooth/`, chia 2 lớp như CLB đề xuất:

- `src/Base/`: `bsw_motor` (L298N, PWM ledc) và `bsw_bt` (BluetoothSerial, millis). Có dùng Arduino.
- `src/Application/`: `app_lenh` (ký tự thành lệnh và PWM), `app_dieu_khien` (tốc độ 2 bánh, giới hạn tăng tốc,
  dừng khi mất tín hiệu quá 500 ms, vòng `app_chu_ky()` mỗi 10 ms). Chỉ C thuần + `<stdint.h>`.
- `xe_bluetooth.ino`: chỉ gọi `bsw_*_init`, `app_init`, `app_chu_ky`.

Tầng app đã chạy đúng trên PC với stub BSW (gcc, có assert). Tầng BSW chưa biên dịch được ở đây vì
máy không có bộ ESP32; cần nạp board thật để thử.

## Kết quả nộp vào UTest (C runner)

| # | Nộp gì | Kết quả |
|---|---|---|
| 1 | `app_lenh.c` nguyên bản | Compile error: `app_lenh.h: No such file or directory` |
| 2 | `app_lenh.c` dán header vào, contract khai trả `uint8` | Contract mismatch (hàm trả `lenh_t`) |
| 3 | như 2, contract khai `uint32` | 8/8 PASS |
| 4 | `app_dieu_khien.c` nguyên bản | Compile error: thiếu `app_dieu_khien.h` |
| 5 | dán hết header | Link error: `undefined reference to bsw_thoi_gian_ms`, `bsw_bt_doc`… |
| 6 | dán header + chép `app_lenh.c` + tự viết stub BSW | 8/8 PASS |

Logic tầng app đúng. Mọi vướng mắc đều nằm ở chỗ UTest chỉ nhận đúng 1 file.

## Danh sách issues

| ID | Mức | Vấn đề | Đề xuất sửa |
|---|---|---|---|
| X-01 | Cao | Chỉ nộp được 1 file. File C thật luôn `#include "x.h"` nên luôn Compile error. | Cho nộp kèm nhiều `.h` (và `.c` phụ), đặt cùng thư mục khi biên dịch. |
| X-02 | Cao | Tầng app gọi hàm BSW thì link lỗi; dev phải tự viết stub và dán vào file nộp. | Contract có ô "stub" do tester viết, UTest tự ghép khi build. |
| X-03 | Cao | App module này gọi module app khác (`app_dieu_khien` gọi `app_lenh`) cũng link lỗi. | Giải quyết cùng X-01 (nộp kèm `.c` phụ). |
| X-04 | Trung bình | Contract không có kiểu `enum`. Khai `uint8`/`int32` bị báo sai chữ ký; chỉ `uint32` lọt, nhờ gcc chọn `unsigned int` cho enum không có giá trị âm. Tester không thể đoán. | Thêm kiểu `enum` (tên kiểu + danh sách giá trị), hoặc ít nhất ghi rõ trong hướng dẫn. |
| X-05 | Trung bình | Hàm trả kết quả qua con trỏ (`app_tinh_banh(lenh, pwm, int16_t *trai, int16_t *phai)`) không mô tả được trong contract. Kiểu viết này rất phổ biến trong C nhúng. | Thêm tham số "out" (con trỏ) vào contract, expected kiểm tra cả giá trị out. |
| X-06 | Trung bình | Hàm có trạng thái (`static`) và `void` như `app_chu_ky()` không test được: không đặt được giá trị stub theo từng test case, không đọc được kết quả `bsw_motor_dat` nhận. | Sau X-02: stub có biến điều khiển được từ test case và ghi lại lần gọi cuối. Việc lớn, làm sau. |
| X-07 | Thấp | Thông báo lỗi khi thiếu header chỉ là "Compile error", không nói cách xử lý. | Bắt lỗi `No such file or directory` của file `.h`, gợi ý nộp kèm header (sau X-01) hoặc bỏ include. |
| X-08 | Thấp | Thông báo "xung đột với một khai báo trong code hoặc thư viện chuẩn" khi kiểu enum khác kiểu contract, khó hiểu. | Nêu rõ kiểu trong code và kiểu trong contract. |

Ghi chú cho CLB (không phải lỗi tool): Arduino IDE chỉ biên dịch file ở thư mục sketch và trong `src/`,
nên `Base/` và `Application/` phải để trong `src/`.

## Thứ tự sửa đề xuất

1. X-01 + X-03 (nộp nhiều file): mở khoá gần như mọi project thật.
2. X-02 (stub trong contract).
3. X-04, X-05 (enum, tham số out) để contract mô tả được hàm C nhúng thông dụng.
4. X-07, X-08 (thông báo).
5. X-06 khi cần test hàm có trạng thái.

## Đã sửa (08/12/2026): X-01 đến X-05

- X-01, X-03: trang Nộp code có ô "File nộp kèm" (nhiều file .h, .c/.cpp).
  Thêm "Chọn thư mục": giữ nguyên thư mục con, nên `#include "../Base/bsw_motor.h"` chạy như trong
  Arduino IDE / STM32. Code mẫu chia `src/Base` và `src/Application` (C++). Mã `.cpp/.c` trong thư mục
  `Base` không biên dịch trên PC (dùng Arduino), stub của contract thay thế.
- X-02: contract có ô "Stub (C/C++)", tester viết một lần, UTest tự biên dịch và liên kết.
- X-04: mỗi tham số / giá trị trả về có ô "kiểu C" (ví dụ `lenh_t`); test case vẫn nhập số.
- X-05: tham số chọn "out (con trỏ)"; test case không nhập nó mà ghi trong expected, ví dụ
  `{"trai": 127, "phai": 255}`.
- Thử lại xe Bluetooth: nộp `app_dieu_khien.cpp` + thư mục `src/`, có stub 3 hàm `bsw_*`: PASS, đo được
  độ phủ. Test tự động: `backend/tests/test_embedded.py` và các test `extra_files` trong `test_api.py`.

## Đã sửa (08/12/2026): X-06 đến X-08

- X-06: không cần sửa tool. Tester viết hàm kịch bản trong stub (đặt giờ giả, lệnh BT giả, chạy
  `app_chu_ky()` n lần, trả về PWM motor nhận qua tham số out) rồi khai báo nó trong contract.
  Hướng dẫn: `docs/HUONG_DAN_AI_CODE_NHUNG.md` bước E. Test: `test_a_stateful_void_function_...`.
- X-07: thiếu header thì kết quả ghi "Compile error: thiếu file types.h"; đầu log có gợi ý nộp
  kèm hoặc bỏ `#include`.
- X-08: lệch kiểu thì báo cả hai: "trong code là lenh_t f(char c), contract cần uint32_t f(char c)",
  kèm gợi ý điền ô "Kiểu C".
