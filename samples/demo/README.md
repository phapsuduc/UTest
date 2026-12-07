# Bộ dữ liệu demo UTest

Ba module gần với thực tế, dùng **kiểu có độ rộng cố định** (`uint8`, `uint16`, `int32`, `float32`...; trong C/C++ là `<stdint.h>`). Mỗi module có contract, test case theo ISTQB, code đúng và code có lỗi cài sẵn.

| Module | Kiểu dùng | Số test case | Cho thấy điều gì |
|---|---|---|---|
| `tinh_phi_ship` | `uint16`, `string` → `uint32` | 15 | Bảng quyết định (hạng thành viên × quãng đường), giá trị biên, lỗi làm tròn, thiếu kiểm tra đầu vào |
| `xep_loai_diem` | `float32` → `char`, `float32`; `uint8` | 15 | Ngưỡng điểm, so sánh số thực theo sai số tuyệt đối, **biên kiểu `uint8` và tràn số** |
| `xu_ly_mang` | `int32[]`, `float64[]`, `uint32` | 14 | Tham số mảng (C nhận con trỏ + `_len`), danh sách rỗng, đoán lỗi (phần tử trùng) |

Cả ba module chạy được Python, C và C++.

Mỗi thư mục module gồm:

- `contract.json`: tên hàm, tham số, kiểu, khoảng giá trị. Quy tắc nghiệp vụ (REQ-xx) ghi trong phần mô tả hàm.
- `testcases.json`: test case có mã, tiêu đề, mã yêu cầu, kỹ thuật, độ ưu tiên, tiền điều kiện, bước, hậu điều kiện.
- `<module>.py`, `<module>.c`, `<module>.cpp`: code đúng, kỳ vọng **PASS toàn bộ**.
- `<module>_buggy.py`, `<module>_buggy.cpp`: mỗi file 3 lỗi, kỳ vọng **FAIL đúng 3 test case** (bảng bên dưới).

## Chuẩn bị tài khoản và dữ liệu (làm trước buổi demo)

UTest bắt đăng nhập. Contract chỉ được chốt khi **hai người khác nhau** duyệt (một Tester, một Dev), nên demo cần ba tài khoản:

| Tài khoản | Vai | Dùng để |
|---|---|---|
| `admin` | Quản trị | Tạo hai tài khoản dưới (không cần khi demo) |
| `tester` | Tester | Soạn test case, duyệt phía Tester |
| `dev` | Dev | Nộp code, duyệt phía Dev |

Mỗi mật khẩu dài 8–128 ký tự và không trùng tên đăng nhập. Server dùng HTTP không mã hóa: đặt mật khẩu chỉ dùng cho demo.

### Bước 1. Chạy server

Mở PowerShell tại thư mục gốc của dự án. Muốn bắt đầu bằng cơ sở dữ liệu trống (không lẫn lần chạy cũ), đặt biến này trước, mỗi buổi dùng một tên file mới:

```powershell
$env:UTEST_DB = "$env:TEMP\utest_demo.db"
```

Chạy server (giữ nguyên cửa sổ này):

```powershell
.\run.ps1
```

Cũng có thể bấm đúp `start.bat`, nhưng khi đó biến `UTEST_DB` đặt ở trên không có tác dụng (dùng cơ sở dữ liệu mặc định).

### Bước 2. Tạo tài khoản quản trị

Cơ sở dữ liệu chưa có tài khoản nào thì lần chạy ở bước 1 sẽ hỏi ngay trong cửa sổ đó:

1. **Tên đăng nhập**: bấm Enter để lấy `admin`.
2. **Vai làm việc thêm**: bấm Enter (chỉ quản trị).
3. **Tên hiển thị**: bấm Enter.
4. **Mật khẩu**: gõ hai lần (màn hình không hiện ký tự).

Không được hỏi nghĩa là đã có tài khoản: dùng tài khoản quản trị sẵn có. Quên mật khẩu thì chạy trong thư mục `backend` (cùng giá trị `UTEST_DB` nếu đã đặt): `.venv\Scripts\python.exe -m app.admin_cli reset-password admin`.

### Bước 3. Tạo tài khoản tester, dev và nạp dữ liệu

Mở cửa sổ PowerShell thứ hai tại thư mục gốc:

```powershell
.\backend\.venv\Scripts\python.exe samples\demo\load_demo.py --create-users --admin admin --tester tester --dev dev
```

Script hỏi lần lượt: mật khẩu của `admin`, mật khẩu mới cho `tester` (hai lần), mật khẩu mới cho `dev` (hai lần). Sau đó nó đăng nhập bằng `tester` để tạo contract và test case, rồi duyệt bằng `tester` và `dev` để chốt. Kết thúc đúng sẽ thấy ba dòng "đã chốt" và chữ `Xong`.

- Server ở địa chỉ khác thì thêm ngay sau tên file, ví dụ `http://192.168.1.10:8000`.
- Đã có sẵn hai tài khoản (tạo ở trang **Người dùng**): bỏ `--create-users --admin admin`.
- Tài khoản đã có thì script không đổi mật khẩu và không đổi vai.
- Chạy tự động: đặt `UTEST_TESTER`, `UTEST_DEV`, `UTEST_ADMIN` và `UTEST_TESTER_PASSWORD`, `UTEST_DEV_PASSWORD`, `UTEST_ADMIN_PASSWORD`; xong thì đóng cửa sổ để biến mật khẩu không còn. Script không nhận mật khẩu qua tham số dòng lệnh.
- Chạy lại không tạo bản trùng và không ghi đè test case đã sửa trên giao diện.
- Nếu server đã có module cùng tên nhưng khác nội dung (ví dụ bộ demo cũ), script tạo phiên bản mới; khi demo hãy mở phiên bản cao nhất.

### Bước 4. Mở hai cửa sổ trình duyệt

Địa chỉ http://localhost:8000.

- **Cửa sổ Tester**: cửa sổ thường, đăng nhập `tester`.
- **Cửa sổ Dev**: cửa sổ ẩn danh (InPrivate / Incognito), đăng nhập `dev`.

Hai cửa sổ thường của cùng một trình duyệt dùng chung phiên đăng nhập, nên một cửa sổ phải là ẩn danh. Nút nào tài khoản không có quyền sẽ không hiện.

## Kịch bản demo 5 phút

Dùng `tinh_phi_ship` làm ví dụ chính, thêm một đoạn ngắn với `xep_loai_diem`. Chuẩn bị xong bốn bước ở trên, hai cửa sổ đã đăng nhập.

### 0:00 – 0:50 · Contract (thống nhất trước khi viết code)

1. Cửa sổ Tester, **Danh sách contract**: chỉ vào ba module, trạng thái đã chốt, hai dấu duyệt Tester và Dev.
2. Mở `tinh_phi_ship`, tab **Contract**: 3 tham số có kiểu rõ số byte (`uint16`, `uint16`, `string`), khoảng `100–30000 g`, `1–2000 km`, trả về `uint32`, quy tắc REQ-01 đến REQ-05.
3. Chỉ phần **Tải file khung code (cho dev)**: bản C/C++ đã khai đúng `uint16_t`, `uint32_t`; dev chỉ điền thân hàm.

Câu chốt: *"Contract đã khóa, do hai người khác nhau duyệt. Muốn đổi phải tạo phiên bản mới, hai bên duyệt lại."*

### 0:50 – 1:40 · Test case (việc của tester)

1. Cửa sổ Tester, tab **Test case**: 15 case, có mã yêu cầu và kỹ thuật ISTQB.
2. Mở vài case tiêu biểu:
   - `TC_SHIP_002` / `TC_SHIP_003`: giá trị biên 50 km và 51 km.
   - `TC_SHIP_007` đến `TC_SHIP_010`: bảng quyết định.
   - `TC_SHIP_011`: 30001 g, kỳ vọng **báo lỗi**.
   - `TC_SHIP_006`: phí 180000 lớn hơn 65535, nên kiểu trả về phải là `uint32` chứ không phải `uint16`.
3. Bấm **Gợi ý giá trị biên**: tool đề xuất giá trị quanh min/max (đóng hộp thoại, không cần lưu).
4. (Nếu còn giờ) Thêm thử test case với khối lượng `70000`: tool từ chối lưu vì nằm ngoài phạm vi `uint16`.

`TC_SHIP_011` đến `013` có cảnh báo "⚠ Ngoài khoảng contract". Đây là cố ý: test giá trị không hợp lệ.

Bảng quyết định của `tinh_phi_ship`:

| Điều kiện / Hành động | R1 | R2 | R3 | R4 |
|---|---|---|---|---|
| Hạng | thuong | bac | vang | vang |
| Khoảng cách đến 50 km | – | – | Có | Không |
| Cước cơ bản theo quãng đường | Tính | Tính | Miễn | Tính |
| Giảm giá (cả phụ phí) | 0% | 10% | 20% | 20% |
| Test case | 001–006 | 007, 008 | 009 | 010 |

### 1:40 – 2:30 · Nộp code đúng

1. Chuyển sang **cửa sổ Dev**, tab **Nộp code**, chọn `samples\demo\tinh_phi_ship\tinh_phi_ship.c`, bấm **▶ Nộp & chạy test**.
2. Kết quả: **15/15 PASS**. Ô **Đo độ phủ** được chọn sẵn nên bên dưới có thêm độ phủ mã nguồn.
3. Nộp tiếp `tinh_phi_ship.py`: cùng bộ test case, cũng 15/15 PASS.

Câu chốt: *"Không ai viết code test. Cùng một bộ test case chạy cho cả Python, C và C++."*

### 2:30 – 3:30 · Nộp code có lỗi

Vẫn ở cửa sổ Dev, nộp `tinh_phi_ship_buggy.py` (hoặc `tinh_phi_ship_buggy.cpp`). Kết quả: **12 PASS, 3 FAIL**.

| Test case FAIL | Expected | Actual | Nguyên nhân trong code |
|---|---|---|---|
| `TC_SHIP_002` (50 km) | 15000 | 25000 | Lệch 1 ở biên: viết `khoang_cach_km < 50` thay vì `<= 50` |
| `TC_SHIP_008` (bạc, 100 km) | 23000 | 22000 | Làm tròn sai: Python `round()` và C++ `std::nearbyint` đưa 22.5 về số chẵn 22, không làm tròn lên |
| `TC_SHIP_011` (30001 g) | báo lỗi | 170000 | Thiếu kiểm tra: chỉ chặn dưới 100 g, không chặn trên 30000 g |

Nhấn mạnh: `TC_SHIP_007` (13500 → 14000) vẫn PASS dù code làm tròn sai, vì 13.5 tình cờ về số chẵn 14. Một test case cho quy tắc làm tròn là chưa đủ.

### 3:30 – 4:30 · Kiểu độ rộng cố định: một lỗi, hai triệu chứng

1. Cửa sổ Tester, mở `xep_loai_diem`, tab **Test case**, chỉ `TC_CT_002`: `cong_diem_thuong(100, 255)` phải trả về 100. `255` là giá trị lớn nhất của `uint8`; tổng 355 không chứa nổi trong `uint8`.
2. Cửa sổ Dev, nộp `xep_loai_diem_buggy.py` ở `xep_loai_diem`: `TC_CT_002` FAIL **"Out of range for uint8"**, actual `355`.
3. Nộp `xep_loai_diem_buggy.cpp`: cùng case đó FAIL **"Wrong answer"**, actual `99` (355 − 256, bị tràn số âm thầm).

Cả hai file viết cùng một lỗi (`return diem + diem_thuong`, quên chặn tối đa 100).

Câu chốt: *"Python không có độ rộng cố định nên tool kiểm tra giúp. C/C++ tràn số thật, và test biên bắt được."*

### 4:30 – 5:00 · Báo cáo

Quay lại `tinh_phi_ship`, tab **Báo cáo** (cửa sổ nào cũng được): xem **Ma trận truy vết**. Mỗi ngôn ngữ một cột, lấy lần nộp mới nhất của ngôn ngữ đó. Nếu làm đúng thứ tự trên (C đúng, Python đúng, rồi Python lỗi): cột Python FAIL ở REQ-01, REQ-02, REQ-05; cột C PASS toàn bộ; cột C++ ghi "chưa nộp". Sau đó bấm **⬇ Xuất CSV** hoặc **Xuất báo cáo Excel**.

## Lỗi cài sẵn ở hai module còn lại

### `xep_loai_diem`: 12 PASS, 3 FAIL

| Test case FAIL | Expected | Actual Python / C++ | Nguyên nhân |
|---|---|---|---|
| `TC_XL_006` (điểm 8.5) | A | B / B | Lệch 1 ở biên: `diem > 8.5` thay vì `>= 8.5` |
| `TC_XL_011` (điểm 10.1) | báo lỗi | A / A | Thiếu kiểm tra: chỉ chặn điểm âm, không chặn trên 10 |
| `TC_CT_002` (100 + 255) | 100 | 355 (Out of range) / 99 (Wrong answer) | Quên chặn tối đa 100; kết quả vượt `uint8` |

`TC_CT_001` (60 + 15) vẫn PASS: chỉ test giá trị "bình thường" thì không thấy lỗi.

### `xu_ly_mang`: 11 PASS, 3 FAIL (Python và C++ giống nhau)

| Test case FAIL | Expected | Actual | Nguyên nhân |
|---|---|---|---|
| `TC_K_002` (`[2,2,1,3]`, k = 3) | 2 | 3 | Làm mất phần tử trùng trước khi lấy phần tử thứ k (`set` / `std::unique`) |
| `TC_MAX_002` (`[1,2,7]`) | 7 | 2 | Vòng lặp bỏ sót phần tử cuối |
| `TC_TB_004` (danh sách rỗng) | báo lỗi | 0 | Nuốt lỗi: trả về 0 thay vì báo lỗi |

## Ghi chú

- Cách "báo lỗi": Python `raise`, C++ `throw`, C `exit(1)`.
- Mảng trong C là hai tham số: `const int32_t* ds, uint32_t ds_len`. C không trả về được mảng, nên `xu_ly_mang` chỉ có hàm trả về một giá trị.
- So sánh số thực dùng **sai số tuyệt đối**: PASS khi |actual − expected| ≤ sai số khai trong test case. Kết quả `float32` chỉ chính xác khoảng 7 chữ số, nên `TC_TK_001`, `TC_TK_002` dùng sai số 0.00001.
- Đầu vào nằm ngoài phạm vi của kiểu (ví dụ 256 cho `uint8`) bị từ chối ngay khi lưu test case. Đầu vào đúng kiểu nhưng ngoài khoảng min/max của contract thì lưu được, kèm cảnh báo.
- Bộ demo không có bản C lỗi.
