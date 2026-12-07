# Hướng dẫn sử dụng UTest

UTest là công cụ unit test (mức Unit trong V-Model, theo ISTQB) cho code **Python, C, C++**.
Tester soạn test case bằng form hoặc Excel, Dev nộp một file code, công cụ tự viết test driver,
chạy và trả báo cáo. **Không ai phải viết code test.**

Mục lục: [1. Bắt đầu nhanh](#1-bắt-đầu-nhanh) · [2. Quy trình 4 bước](#2-quy-trình-4-bước) ·
[3. Viết test case tốt](#3-viết-test-case-tốt-theo-istqb) · [4. Nhập / xuất Excel](#4-nhập--xuất-excel) ·
[5. Kiểu dữ liệu](#5-kiểu-dữ-liệu) · [6. Quy tắc viết code](#6-quy-tắc-viết-code-cho-dev) ·
[7. Trạng thái và thông báo](#7-ý-nghĩa-trạng-thái-và-thông-báo) ·
[8. Độ phủ (coverage)](#8-độ-phủ-mã-nguồn-coverage) · [9. Câu hỏi thường gặp](#9-câu-hỏi-thường-gặp)

---

## 1. Bắt đầu nhanh

### Người dùng (máy khác trong mạng LAN)

Chỉ cần trình duyệt (Edge, Chrome...). Mở địa chỉ người quản trị gửi, ví dụ
`http://192.168.1.10:8000`.

### Cài và chạy trên một máy Windows

1. Cài **Python 3.12+** và **MinGW-w64** (gcc, g++). Chưa biết thiếu gì thì mở PowerShell ở thư
   mục UTest và chạy lệnh kiểm tra; mỗi mục `[THIẾU]` đều kèm cách sửa:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\check_env.ps1
```

2. Bấm đúp **`start.bat`**. Lần đầu cần Internet (cài thư viện, mất vài phút). Cửa sổ đen sẽ hỏi
   để **tạo tài khoản quản trị đầu tiên** (tên đăng nhập, vai thêm, tên hiển thị, mật khẩu gõ hai
   lần, không hiện chữ; xem
   [chi tiết](DEPLOY_LAN.md#quản-trị-viên-đầu-tiên)). Sau đó trình duyệt tự mở
   http://localhost:8000. Giữ cửa sổ đó đang chạy; đóng nó là tắt UTest.

Cho cả nhóm dùng chung: xem [DEPLOY_LAN.md](DEPLOY_LAN.md).

### Dùng thử trong 3 phút

Cần một tài khoản vừa là **Quản trị** (nạp mẫu) vừa là **Dev** (nộp code): khi tạo tài khoản đầu
tiên, trả lời `dev` ở câu hỏi vai thêm (hoặc vào **Người dùng** thêm vai sau).

1. Đăng nhập. Ở **Danh sách contract**, bấm **Nạp dữ liệu mẫu**. Xuất hiện contract `tinh_toan` đã
   chốt, có sẵn 4 test case.
2. Mở tab **Nộp code**, chọn file `samples\tinh_toan.py` (hoặc `.c`, `.cpp`), bấm
   **▶ Nộp & chạy test** → 4 PASS.
3. Mở tab **Báo cáo** để xem ma trận truy vết và xuất file.

Muốn xem ví dụ thực tế hơn (có sẵn code cài lỗi): [bộ dữ liệu demo](../samples/demo/README.md). Bộ
này khác nút **Nạp dữ liệu mẫu** (chỉ nạp `tinh_toan`): nó được nạp bằng một script trên máy chủ
và cần **hai tài khoản đang hoạt động, một vai Tester và một vai Dev** (hai người khác nhau) để
duyệt contract; chưa có thì script tạo giúp khi chạy với `--create-users` và một tài khoản Quản
trị. Cách chạy xem README của bộ demo.

---

## 2. Quy trình 4 bước

| Bước | Ai làm | Màn hình | Kết quả |
|---|---|---|---|
| ① Thống nhất contract rồi chốt | Tester **và** Dev | Danh sách contract → tab **Contract** | Contract "Đã chốt (locked)" |
| ② Soạn test case; lấy khung code | Tester soạn; Dev tải khung code | tab **Test case**; tab **Contract** | Bộ test case; file code cần điền |
| ③ Nộp code và chạy | Dev | tab **Nộp code** | PASS / FAIL / BLOCKED từng test case |
| ④ Xem báo cáo, truy vết | Cả nhóm | tab **Báo cáo** | Ma trận truy vết, file CSV / Excel |

### Đăng nhập và vai trò

Mọi người phải **đăng nhập**. Quản trị viên tạo tài khoản cho bạn (không tự đăng ký được). Góc
trên hiện tên, vai và các nút **Đổi mật khẩu**, **Đăng xuất**; Quản trị có thêm mục **Người dùng**.

| Việc | Quản trị | Tester | Dev |
|---|:-:|:-:|:-:|
| Xem contract, test case, các lần nộp (gồm mã nguồn), báo cáo; tải khung code, CSV, Excel | ✔ | ✔ | ✔ |
| Tạo, sửa contract; tạo phiên bản mới | | ✔ | ✔ |
| **Tester duyệt** | | ✔ | |
| **Dev duyệt** | | | ✔ |
| Thêm, sửa, xóa test case; **Đã xem**; **Gợi ý giá trị biên**; **Nhập từ Excel** | | ✔ | |
| Nộp code và chạy | | | ✔ |
| **Nạp dữ liệu mẫu** | ✔ | | |
| Quản lý người dùng | ✔ | | |

- Một tài khoản có thể có nhiều vai. **Quản trị không tự có quyền** Tester hay Dev.
- **Hai lượt duyệt phải là hai người khác nhau**, kể cả khi một người có cả hai vai.
- Nút không thuộc vai của bạn bị ẩn; màn hình ghi rõ "Chỉ xem" hoặc "Chỉ Dev được nộp code".
- Một lần đăng nhập có hiệu lực **7 ngày**. Hết phiên giữa chừng: hộp thoại **Đăng nhập lại** hiện
  đè lên, nội dung đang gõ vẫn còn; đăng nhập rồi **bấm lại nút vừa rồi**.
- Sai mật khẩu 5 lần thì chờ 60 giây. Quên mật khẩu: nhờ quản trị viên đặt lại
  ([quản trị viên quên](DEPLOY_LAN.md#quên-mật-khẩu) thì đặt lại trên máy chủ).
- Dùng máy chung thì nhớ **Đăng xuất**. Mật khẩu đi qua HTTP không mã hóa: **đừng dùng mật khẩu
  của dịch vụ khác**.

Quản trị viên tạo tài khoản ở **Người dùng → + Thêm người dùng** (tên đăng nhập 3–32 ký tự
`a-z 0-9 . _ -`, tên hiển thị, ít nhất một vai, mật khẩu 8–128 ký tự khác tên đăng nhập). Nút
**Sửa** để đổi vai, **Khóa tài khoản** hoặc **Đặt lại mật khẩu**. Chi tiết:
[DEPLOY_LAN.md](DEPLOY_LAN.md#4-tài-khoản-và-đăng-nhập).

### Màn hình "Danh sách contract"

Mỗi dòng là một phiên bản contract: module, phiên bản, trạng thái (**✎ Bản nháp (draft)** hoặc
**🔒 Đã chốt (locked)**), ai đã duyệt, các hàm, ngôn ngữ và nút đi tới bốn tab **Contract**,
**Test case**, **Nộp code**, **Báo cáo**. Góc trên có **+ Tạo contract** (Tester, Dev) và **Nạp
dữ liệu mẫu** (Quản trị).

### Nhiều người cùng làm

Nếu **người khác (hoặc một tab khác) đã sửa** nội dung sau khi bạn mở trang, UTest không ghi đè
âm thầm:

| Bạn đang làm | UTest phản ứng |
|---|---|
| **Lưu** contract hoặc test case | Hộp thoại liệt kê những gì họ đã đổi: **Ghi đè** (thay bản của họ bằng nội dung trên màn hình bạn; với contract, các lượt duyệt bị xóa) hoặc **Hủy** |
| **Lưu** contract vừa được chốt | Không lưu được. Tải lại trang, tạo phiên bản mới nếu cần |
| **Tester duyệt** / **Dev duyệt** | Không duyệt; trang tải lại và liệt kê thay đổi. Đọc lại rồi mới duyệt |
| **Đã xem** trên test case | Không xác nhận; hiện thay đổi để bạn xem lại rồi bấm lần nữa |

Muốn giữ cả hai phần sửa: chọn **Hủy**, chép lại phần mình vừa gõ, tải lại trang rồi sửa tiếp.
**Nhập từ Excel không kiểm tra việc này** (xem [mục 4](#4-nhập--xuất-excel)).

### Bước ① — Contract (Tester + Dev)

Contract là thỏa thuận: tên module, ngôn ngữ, và với từng hàm: tên, mô tả, tham số (tên, kiểu,
Min, Max, mô tả), kiểu trả về.

1. Bấm **+ Tạo contract**. Nhập **Tên module** (cũng là tên file Dev nộp: `<module>.py / .c / .cpp`),
   chọn **Ngôn ngữ**.
2. Điền từng hàm. Dùng **+ Thêm tham số**, **+ Thêm hàm**. Bấm **Tạo contract** (sau đó là
   **Lưu thay đổi**).
3. Hai bên đọc lại. Người vai Tester bấm **Tester duyệt**, **một người khác** vai Dev bấm **Dev
   duyệt** (mỗi người chỉ thấy nút của vai mình). Khi đủ hai lượt, contract bị khóa. Trang contract
   ghi ai duyệt, lúc nào, và ai sửa lần cuối; "đã duyệt (trước khi có đăng nhập)" là dữ liệu cũ
   hoặc dữ liệu mẫu.

Lưu ý:

- Tên module, hàm, tham số: chữ không dấu, số, `_`; không bắt đầu bằng số; tối đa 64 ký tự;
  không trùng từ khóa của Python, C hay C++ (ví dụ `class`, `from`, `int`) và các tên dành riêng
  (`main`, `std`, bắt đầu bằng `utest_`).
- Mỗi cặp module + phiên bản là duy nhất. Đã có module đó thì dùng **Tạo phiên bản mới**.
- Phải lưu rồi mới duyệt được. **Sửa và lưu một bản nháp sẽ xóa các lượt duyệt đã có.**
- Bạn chỉ duyệt đúng nội dung mình đang xem: nếu người khác vừa sửa contract, tải lại, đọc lại
  rồi mới duyệt (xem [nhiều người cùng làm](#nhiều-người-cùng-làm)).
- **Min / Max** chỉ cho tham số số (không phải mảng), phải nằm trong phạm vi của kiểu (kiểu số
  nguyên thì là số nguyên). Đây là khoảng giá trị hợp lệ theo nghiệp
  vụ, dùng để gợi ý giá trị biên và cảnh báo. Công cụ không tự chặn giá trị ngoài khoảng: code
  của Dev phải xử lý.
- Ghi quy tắc nghiệp vụ và cách xử lý đầu vào sai vào **Mô tả hàm** ("b = 0 thì báo lỗi").
- Contract đã chốt chỉ đọc. Muốn đổi, bấm **Tạo phiên bản mới**: sinh bản nháp mới, test case
  được sao chép sang và đánh dấu **cần xem lại**. Bản cũ vẫn giữ nguyên.

### Bước ② — Test case (Tester) và khung code (Dev)

**Tester**, tab **Test case** (vai khác chỉ xem và tải Excel):

- **+ Thêm test case** mở form. Trường bắt buộc: **Mã test case** (được gợi ý sẵn, ví dụ
  `TC_TINHTONG_003`, không trùng trong contract, không phân biệt hoa thường), **Hàm được test**, **Tiêu đề**, các **Input** và
  **Kết quả mong đợi**. Nên điền **Mã yêu cầu (requirement)**, **Kỹ thuật thiết kế (ISTQB)**,
  **Độ ưu tiên** và phần **Mô tả theo ISTQB** (Điều kiện tiên quyết, Các bước, Hậu điều kiện).
  Phần mô tả chỉ để làm tài liệu, không ảnh hưởng việc chạy.
- **Lưu** hoặc **Lưu & thêm tiếp** (giữ hàm, yêu cầu, kỹ thuật, ưu tiên cho case kế tiếp).
- Trên mỗi dòng: **Sửa**, **Nhân bản** (làm case mới từ case có sẵn), **Xóa** (không hoàn tác được).
- Lọc theo ô tìm kiếm, theo hàm, hoặc **Chỉ mục cần xem lại**.
- Soạn được cả khi contract còn nháp, nhưng chỉ chạy được sau khi chốt.

Nhãn trên dòng:

| Nhãn | Nghĩa | Việc cần làm |
|---|---|---|
| ⚠ Cần xem lại | Contract đã sang phiên bản mới | Kiểm tra input / expected rồi bấm **Đã xem**, hoặc sửa và lưu |
| ✕ Không khớp contract | Hàm không còn, hoặc sai số lượng input | Bấm **Sửa**. Khi chạy, case này bị BLOCKED |
| ⚠ Ngoài khoảng contract | Input nằm ngoài Min / Max | Không phải lỗi nếu bạn cố ý test giá trị không hợp lệ |

**Dev**, tab **Contract**, mục **Tải file khung code (cho dev)**: bấm nút ngôn ngữ để tải
`<module>.py / .c / .cpp` có sẵn đúng chữ ký hàm, rồi điền thân hàm. Nên tải sau khi contract đã
chốt. Xem [quy tắc viết code](#6-quy-tắc-viết-code-cho-dev).

### Bước ③ — Nộp code (Dev)

Tab **Nộp code** (chỉ Dev thấy khung nộp; ai cũng xem được **Các lần nộp trước**, có cột **Người
nộp**):

1. Chọn **File code** (một file duy nhất, UTF-8, tối đa 1 MB). Ô **Ngôn ngữ** tự đổi theo đuôi file.
2. Để nguyên ô **Đo độ phủ** nếu muốn xem [độ phủ](#8-độ-phủ-mã-nguồn-coverage), rồi bấm
   **▶ Nộp & chạy test**. Công cụ kiểm tra code khớp contract, build, rồi chạy **từng test
   case trong một tiến trình riêng**, tối đa **2 giây** mỗi case.
3. Đọc **Kết quả lần nộp #n**: số lượng PASS / FAIL / BLOCKED / NOT_RUN, tỷ lệ PASS, bảng từng
   case (**Lời gọi**, Expected, Actual, Thông báo, Thời gian). Nếu có lỗi, mở mục
   **Thông báo khi kiểm tra / biên dịch code** (hoặc **Chi tiết lỗi khi nạp code**).
4. **Các lần nộp trước** → **Xem** để mở lại kết quả cũ.

Sau mỗi lần chạy phải chọn lại file (để chắc chắn nộp bản mới nhất trên đĩa).

### Bước ④ — Báo cáo (cả nhóm)

Tab **Báo cáo** (phần [độ phủ](#8-độ-phủ-mã-nguồn-coverage) của lần chạy đang chọn nằm dưới bảng
kết quả):

- **Kết quả**: chọn lần chạy; **⬇ Xuất CSV** (chọn dấu phân cách; Excel tiếng Việt thường cần
  dấu **chấm phẩy**) hoặc **Xuất báo cáo Excel** (sheet "Tổng hợp" và "Kết quả"; nút này cũng có
  ở tab Nộp code).
- **Ma trận truy vết** (requirement → test case → trạng thái): **mỗi ngôn ngữ một cột**, lấy
  **lần nộp mới nhất** của ngôn ngữ đó (đầu cột ghi `lần nộp #n` hoặc `chưa nộp`).
  - **Tổng test case**: trạng thái xấu nhất của case đó qua các ngôn ngữ **đã nộp**.
  - **Tổng yêu cầu**: trạng thái xấu nhất của mọi case thuộc yêu cầu. Thứ tự xấu → tốt:
    FAIL, BLOCKED, NOT_RUN, PASS.
  - Test case bị sửa **hàm, input, expected hoặc cách so sánh** sau lần chạy tính là **NOT_RUN**
    (nộp chạy lại). Chỉ sửa tiêu đề hay mô tả thì không.
  - Ngôn ngữ chưa nộp lần nào không kéo cột tổng xuống: hãy xem cột đó trước khi kết luận.

Mỗi kết quả lưu kèm **bản chụp** hàm, input, expected và cách so sánh tại lúc chạy; bảng kết quả,
CSV và Excel dùng bản chụp này, nên sửa test case sau đó không làm đổi kết quả cũ. Tiêu đề và dấu
**⚠ Cần xem lại** vẫn theo test case hiện tại. Lần chạy từ phiên bản UTest cũ không có bản chụp
được đánh dấu (trên web: **⚠ Không có bản chụp**; CSV: cột "Nguồn dữ liệu test"; Excel: cột
"Dữ liệu đã chạy"). Khi code không khớp contract hoặc không biên dịch / nạp được, file CSV kèm
chi tiết lỗi ở cuối.

---

## 3. Viết test case tốt theo ISTQB

Nguyên tắc chung:

- Mỗi test case kiểm **một** điều; tiêu đề nói rõ điều đó ("Tuổi 17 bị từ chối", không phải "test 3").
- Mọi case gắn **Mã yêu cầu**, để ma trận truy vết chỉ ra yêu cầu nào chưa được test hoặc đang lỗi.
- **Expected lấy từ yêu cầu**, không lấy từ kết quả code đang trả về.
- Nhiều đầu vào sai thì tách case: mỗi case chỉ **một** giá trị không hợp lệ, các tham số khác hợp lệ.

Ví dụ dùng bên dưới: `phi_ve(tuoi: uint8) -> uint32`, hợp lệ từ 18 đến 60 (khai Min = 18,
Max = 60); ngoài khoảng phải báo lỗi.

### 3.1. Phân vùng tương đương (EP)

Chia đầu vào thành các vùng mà code được kỳ vọng xử lý giống nhau, lấy một đại diện mỗi vùng.

| Vùng | Đại diện | Expected |
|---|---|---|
| tuổi < 18 (không hợp lệ) | 10 | phải báo lỗi |
| 18 – 60 (hợp lệ) | 35 | giá vé theo yêu cầu |
| tuổi > 60 (không hợp lệ) | 75 | phải báo lỗi |

### 3.2. Phân tích giá trị biên (BVA) và nút "Gợi ý giá trị biên"

Lỗi hay nằm ở mép vùng (`<` viết nhầm thành `<=`).

1. Ở tab **Test case**, bấm **Gợi ý giá trị biên**.
2. Chọn **Hàm**, **Tham số lấy biên**, bấm **Lấy gợi ý**. Với Min = 18, Max = 60 công cụ đề xuất
   `17, 18, 19, 59, 60, 61`.
3. Nhập **Mã yêu cầu (chung)**, **Độ ưu tiên (chung)** và giá trị cố định cho các tham số còn lại.
4. Ở từng dòng, chọn **Loại expected** và **Giá trị expected** (ví dụ 17 và 61: "phải báo lỗi").
   **Công cụ chỉ gợi ý đầu vào; kết quả mong đợi do bạn quyết định.** Bỏ chọn dòng không cần
   (giá trị đã có test case được bỏ chọn sẵn).
5. Bấm **Tạo N test case**.

Phía nào chưa khai Min / Max, kiểu **số nguyên** lấy giới hạn của kiểu (`uint8`: 0, 1 và 254,
255). Giá trị gợi ý không bao giờ vượt phạm vi của kiểu và không lặp lại (Min = 0 của `uint8`
không sinh ra -1). Kiểu số thực không có cả Min lẫn Max thì không có biên để gợi ý.

Bước quanh biên: số nguyên là **1**; số thực là **0.000001** (ví dụ Max = 60: `59.999999, 60,
60.000001`), tự nới rộng khi biên rất lớn để giá trị vẫn khác biên trong kiểu đó.

### 3.3. Bảng quyết định (DT)

Dùng khi kết quả phụ thuộc **tổ hợp** điều kiện. Ví dụ: thành viên được giảm 5%; đơn từ
1.000.000 được giảm 10%; đủ cả hai được giảm 15%.

| | R1 | R2 | R3 | R4 |
|---|---|---|---|---|
| Là thành viên | Không | Không | Có | Có |
| Đơn ≥ 1.000.000 | Không | Có | Không | Có |
| **Giảm giá** | 0% | 10% | 5% | 15% |

Mỗi cột (luật) là ít nhất một test case, kỹ thuật **Bảng quyết định (DT)**, đặt tên theo luật
("R4: thành viên, đơn lớn"). Dùng **Nhân bản** để tạo nhanh. Kết hợp BVA ở ngưỡng 999.999 /
1.000.000.

Trạng thái / chuỗi thao tác: kỹ thuật **Chuyển trạng thái (ST)** có trong danh sách, nhưng mỗi
test case chạy **một lời gọi hàm trong một tiến trình mới**, trạng thái không giữ giữa các case.
Hãy thiết kế hàm nhận trạng thái hiện tại và sự kiện làm tham số, rồi trả về trạng thái mới.

### 3.4. Đoán lỗi (EG)

Thử các giá trị hay làm code sai: `0`, số âm, chia cho 0; chuỗi rỗng `""`, chuỗi rất dài, ký tự
đặc biệt, tiếng Việt có dấu; mảng rỗng `[]`, một phần tử, phần tử trùng, đã sắp xếp / sắp ngược;
giá trị lớn nhất / nhỏ nhất của kiểu và phép cộng gây tràn số.

### 3.5. Expected "phải báo lỗi"

Trong **Kết quả mong đợi (expected)**, chọn **Loại** = **phải báo lỗi**.

- PASS khi hàm ném exception (Python `raise`, C++ `throw`) hoặc tiến trình kết thúc với **mã lỗi
  khác 0** / bị crash (C: `exit(1)`).
- FAIL `Expected error but returned normally` nếu hàm trả về bình thường (kể cả trả `-1`).
  Nếu yêu cầu là "trả về -1" thì chọn **trả về giá trị** và nhập -1.
- Không kiểm tra **loại** exception hay nội dung thông báo; cột Actual (Python) hiện lỗi đã xảy ra
  để bạn xem lại. Vì **crash cũng được tính là có lỗi**, với C/C++ nên có thêm case khác chứng
  minh hàm chạy đúng.
- **Không** tính là báo lỗi (vẫn FAIL): quá thời gian; vượt giới hạn bộ nhớ hoặc output;
  `exit(0)` trong C/C++; khung code chưa viết (`Not implemented`); chương trình crash **trước khi
  hàm được gọi** (`Runtime error: crashed before the call`).

Hàm `void`: chọn **chạy bình thường** hoặc **phải báo lỗi**.

### 3.6. Số thực và sai số

Máy tính không lưu chính xác số thực (`0.1 + 0.2` ra `0.30000000000000004`). Với hàm trả về
`float32` / `float64` (hoặc mảng của chúng), đặt **Cách so sánh** = **Số thực (sai số tuyệt
đối)** (mặc định cho các kiểu này) và nhập ô **Sai số tuyệt đối** (mặc định `0.000001`).

PASS khi **`|actual − expected| ≤ sai số`**. Với mảng: cùng độ dài và từng phần tử đều đạt.

Sai số là **tuyệt đối**, không co giãn theo độ lớn của số, nên hãy chọn theo đơn vị và độ lớn
của kết quả:

| Trường hợp | Gợi ý sai số |
|---|---|
| Giá trị cỡ 1, `float64` | `0.000001` (mặc định) |
| Tiền, làm tròn 2 chữ số | `0.005` |
| `float32` | khoảng 7 chữ số có nghĩa: giá trị cỡ 1000 dùng `0.001`, cỡ 1.000.000 dùng `0.5` |
| Giá trị rất lớn | tăng sai số tương ứng, nếu không sẽ FAIL oan |

- Khi cả actual và expected là số nguyên, phép trừ được tính chính xác (kể cả `int64` /
  `uint64`), không bị làm tròn.
- **Bằng chính xác** dành cho số nguyên, bool, char, chuỗi. Không bao giờ coi `true` bằng `1`,
  hay chuỗi `"5"` bằng số `5`.
- Kết quả đặc biệt của số thực: nhập `NaN`, `Infinity` hoặc `-Infinity` ở ô expected.

### Cách nhập giá trị trên form

| Kiểu | Nhập |
|---|---|
| số nguyên, số thực | `5`, `-3`, `1.5`, `2e-3` (dấu **chấm** thập phân) |
| bool | chọn `true` / `false` |
| char | đúng 1 ký tự, không dấu nháy |
| string | gõ thẳng, không cần dấu nháy; để trống = chuỗi rỗng |
| mảng | JSON: `[1, 2, 3]`, `[1.5, 2]`, `["a", "b"]`, `[]` |

Giá trị ngoài phạm vi **kiểu** (ví dụ 300 cho `uint8`) bị từ chối. Giá trị ngoài **Min / Max**
của contract chỉ bị cảnh báo.

---

## 4. Nhập / xuất Excel

Ở tab **Test case**:

| Nút | Tác dụng |
|---|---|
| **Tải mẫu Excel** | File trống có sẵn cột, danh sách chọn, sheet "Contract" để tra tham số |
| **Xuất Excel** | Tải toàn bộ test case hiện có |
| **Nhập từ Excel** | Chọn `.xlsx` → **xem trước** → mới ghi |

Cột bắt buộc: **Mã TC**, **Tiêu đề**, **Hàm**, **Input (JSON)**, **Kết quả mong đợi**. Ô tiêu đề
không được để trống (kể cả dòng cũ nhập lại). Mã TC không phân biệt hoa thường.

- **Input (JSON)**: một mảng theo đúng thứ tự tham số: `[5, 10]`, `["abc", true]`, `[[1,2,3]]`.
- **Kết quả mong đợi**: giá trị JSON (`15`, `true`, `"abc"` — chuỗi **phải có** nháy kép,
  `[1,2]`), hoặc `ERROR` (hay `Phải báo lỗi`) nghĩa là phải báo lỗi. Hàm void: để trống.
- Dùng dấu nháy thẳng `"`, không dùng `“ ”`.
- **Kiểu so sánh** (`exact` / `float`) để trống: `float` khi hàm trả về số thực hoặc mảng số thực,
  còn lại `exact`. **Sai số tuyệt đối** chỉ dùng với `float`.
- Excel chỉ giữ 15 chữ số: số từ 16 chữ số trở lên (int64 / uint64) phải để ô dạng **Text**; ô
  dạng số vẫn nhập được nhưng bị cảnh báo vì có thể đã bị làm tròn.
- Nội dung dài hơn 32767 ký tự bị cắt khi xuất (ô tô vàng, liệt kê ở sheet "Cảnh báo"). Giữ
  nguyên ô đó khi nhập lại thì giá trị đang lưu được giữ.

Trong hộp thoại xem trước, mỗi dòng là **Thêm mới**, **Cập nhật** (trùng Mã TC: ghi đè),
**Không đổi** hoặc **Lỗi** (kèm lý do). Tick **Chỉ nhập khi mọi dòng hợp lệ** nếu không muốn
nhập một phần. Bấm **Nhập N test case** để ghi. Giới hạn: file 5 MB, 5000 dòng. Sửa file trong
Excel thì lưu và đóng trước khi chọn.

> **Cẩn thận:** nhập Excel **không phát hiện** chỉnh sửa mới hơn trên web. File xuất từ trước sẽ
> ghi đè test case cùng Mã TC (xem trước hiện **Cập nhật**). Hãy **Xuất Excel** lại ngay trước khi
> sửa, và đọc các dòng "Cập nhật" trước khi bấm nhập.

---

## 5. Kiểu dữ liệu

C/C++ dùng kiểu số nguyên **cố định kích thước** (`<stdint.h>` / `<cstdint>`). Trong ô **Kiểu**
của contract, mỗi mục hiện sẵn số byte, phạm vi và kiểu C/C++.

| Kiểu contract | Byte | Phạm vi | C | C++ | Python |
|---|---|---|---|---|---|
| `int8` / `uint8` | 1 | -128..127 / 0..255 | `int8_t` / `uint8_t` | `int8_t` / `uint8_t` | `int` |
| `int16` / `uint16` | 2 | -32768..32767 / 0..65535 | `int16_t` / `uint16_t` | `int16_t` / `uint16_t` | `int` |
| `int32` / `uint32` | 4 | -2^31..2^31-1 / 0..2^32-1 | `int32_t` / `uint32_t` | `int32_t` / `uint32_t` | `int` |
| `int64` / `uint64` | 8 | -2^63..2^63-1 / 0..2^64-1 | `int64_t` / `uint64_t` | `int64_t` / `uint64_t` | `int` |
| `float32` | 4 | IEEE 754 đơn | `float` | `float` | `float` |
| `float64` | 8 | IEEE 754 kép | `double` | `double` | `float` |
| `bool` | 1 | true / false | `bool` (`<stdbool.h>`) | `bool` | `bool` |
| `char` | 1 | một byte, mã 0..255 (xem dưới) | `char` | `char` | `str` dài 1 |
| `string` | | | `const char*` | `std::string` | `str` |
| mảng số `T[]` | | mỗi phần tử theo `T` | **hai tham số**: `const T_t* ten, uint32_t ten_len` | `std::vector<T_t>` | `list` |
| `string[]` | | | không hỗ trợ | `std::vector<std::string>` | `list[str]` |
| `void` (chỉ trả về) | | | `void` | `void` | `None` |

(`T_t` là kiểu C tương ứng: `uint8[]` → `const uint8_t*`, `float64[]` → `const double*`.)

Giới hạn của **C**: không trả về mảng, không dùng `string[]`; với mảng `ten` thì không được có
tham số khác tên `ten_len` (contract không lưu được). Mảng rỗng được truyền là con trỏ khác NULL
với độ dài 0.

`char` trên C/C++ chỉ nhận ký tự mã 0..255 (ví dụ `a`, `é`). Form vẫn cho lưu ký tự khác (ví dụ
`ế`) vì Python chạy được, nhưng khi nộp C/C++ case đó BLOCKED `Invalid test input: ...`.

Tên cũ `int`, `long`, `double`, `int[]`, `double[]` vẫn dùng được ở contract cũ (tương ứng
`int32`, `int64`, `float64`, `int32[]`, `float64[]`), hiện trong nhóm **Kiểu cũ**; contract mới
nên dùng tên mới.

### Số nguyên vượt phạm vi

- **Input** vượt phạm vi kiểu (300 cho `uint8`): form, Excel và API từ chối lưu (ví dụ
  `300 nằm ngoài phạm vi của uint8`). Test case đã lưu trước đó mà không còn hợp với kiểu (ví dụ đổi
  kiểu ở phiên bản contract mới) khi chạy là BLOCKED `Invalid test input: ...`.
- **Python** không giới hạn độ rộng số nguyên, nên giá trị **trả về** được kiểm tra: trả 300
  cho `uint8` là FAIL `Out of range for uint8`.
- **C/C++**: tràn số / quay vòng (wrap-around) là hành vi thật của ngôn ngữ; công cụ so đúng giá
  trị hàm trả về. Ví dụ hàm `uint8_t` tính 255 + 1 trả về `0`: nếu yêu cầu đúng là quay vòng thì
  expected là `0`; nếu yêu cầu là bão hòa thì expected là `255` và case sẽ FAIL, đúng ý đồ. (Tràn
  số **có dấu** trong C/C++ là hành vi không xác định, đừng dựa vào nó.)
- `int64` / `uint64` giữ chính xác cả khi lớn hơn 2^53.

---

## 6. Quy tắc viết code (cho Dev)

### Chung

- Nộp **một file** mã nguồn UTF-8. Bắt đầu từ file khung code.
- Được viết thêm hàm phụ và dùng **thư viện chuẩn**. Code Python **không** import được gói cài
  bằng pip trên máy chủ; C/C++ `#include` file header riêng của bạn sẽ lỗi biên dịch.
- `main` (C/C++) hoặc khối `if __name__ == "__main__":` (Python) có thể giữ lại, công cụ không
  gọi chúng. Code Python ở cấp ngoài cùng vẫn chạy khi nạp file.
- Hàm phải **trả về** kết quả; in ra màn hình không được tính.
- Không đọc bàn phím (`input`, `scanf`), không dựa vào biến môi trường, file có sẵn trên máy hay
  trạng thái từ lần gọi trước.

### Giữ nguyên chữ ký trong khung code (C / C++)

> **Không sửa tên hàm, kiểu trả về, số lượng và kiểu tham số.** Chỉ điền phần thân.

| Khung code | Sửa thành | Kết quả |
|---|---|---|
| `int32_t f(int32_t a)` | `int32_t f(int64_t a)` | Contract mismatch |
| `std::string f(std::string s)` | `std::string f(const std::string& s)` | Contract mismatch |
| `... f(std::vector<int32_t> v)` | `... f(const std::vector<int32_t>& v)` | Contract mismatch |
| `uint8_t f(...)` | `static uint8_t f(...)` | Contract mismatch |

- Tên hàm trùng với thư viện chuẩn (ví dụ `int div(int, int)` trong C++) bị báo xung đột chữ ký:
  đổi tên trong contract.
- Với C, tránh đặt tên hàm contract trùng hàm chuẩn (`strlen`, `atoi`, `printf`...).
- C trả về `const char*`: con trỏ phải còn hợp lệ sau khi hàm kết thúc (chuỗi hằng, bộ đệm
  `static`, hoặc `malloc`), không trả mảng cục bộ.
- C nhận mảng qua `ten` và `ten_len`; luôn dùng `ten_len`, không đọc quá cuối mảng.

Cách **báo lỗi**: C `exit(1)` (mã khác 0) · C++ `throw std::invalid_argument("...")` ·
Python `raise ValueError("...")`.

Build bằng gcc `-std=c11` và g++ `-std=c++17`.

### Python

- Phải định nghĩa **đủ mọi hàm** của contract với **đúng số tham số**. Tên tham số khác chỉ bị
  cảnh báo.

### Khung code chưa điền

Khung code chưa viết **không bao giờ PASS**, kể cả case "phải báo lỗi":

| Ngôn ngữ | Dấu "chưa viết" trong khung | Kết quả |
|---|---|---|
| C / C++ | `UTEST_NOT_IMPLEMENTED();` | FAIL `Not implemented` |
| Python | `raise NotImplementedError` | case "phải báo lỗi": FAIL `Not implemented`; case khác: FAIL `Runtime error: NotImplementedError` |

Khi viết thân hàm, **xóa dòng đánh dấu** (và thay `return` tạm của khung C/C++). Khung C/C++ tải
từ phiên bản UTest cũ (chỉ `return 0`) không có dấu này: hãy tải lại khung.

### Giới hạn khi chạy mỗi test case

| Giới hạn | Giá trị | Vượt thì |
|---|---|---|
| Thời gian | 2 giây | FAIL `Timeout` |
| Bộ nhớ | 256 MB mỗi tiến trình, 512 MB tổng | cấp phát bị từ chối → FAIL `Memory limit exceeded` |
| Output (in ra + giá trị trả về) | 1 MB | FAIL `Output limit exceeded` |
| Số tiến trình đồng thời | 8 | không tạo thêm được tiến trình |

Nếu code tự bắt được lỗi hết bộ nhớ rồi trả về bình thường thì chấm theo kết quả trả về. Mỗi lần
chạy có thư mục tạm riêng và chỉ thấy các biến môi trường tối thiểu.

---

## 7. Ý nghĩa trạng thái và thông báo

| Trạng thái | Nghĩa |
|---|---|
| **PASS** | Kết quả đúng như mong đợi |
| **FAIL** | Code đã chạy nhưng không đáp ứng test case → thường là lỗi code (hoặc expected sai) |
| **BLOCKED** | Không thực hiện được test case → sửa nguyên nhân chặn rồi chạy lại |
| **NOT_RUN** | Chưa từng chạy (thấy ở ma trận truy vết, ví dụ case mới thêm) |

### FAIL

| Thông báo | Nghĩa | Kiểm tra |
|---|---|---|
| `Wrong answer` | Trả về giá trị khác expected | So cột Expected và Actual; số thực thì xem sai số. Python trả sai loại dữ liệu có thêm ghi chú sau dấu `:` |
| `Out of range for <kiểu>` | Python trả số nguyên vượt phạm vi kiểu contract | Giới hạn giá trị trong code, hoặc đổi kiểu trong contract |
| `Timeout` | Chạy quá 2 giây | Vòng lặp vô hạn, đệ quy sai, thuật toán quá chậm, chờ nhập bàn phím |
| `Runtime error: ...` | Exception ngoài mong đợi hoặc crash | Đọc phần sau dấu `:` (ví dụ `access violation`, `integer division by zero`, `stack overflow`, `NotImplementedError`) |
| `Runtime error: crashed before the call: ...` | Chương trình kết thúc (crash, hoặc cả `exit(0)`) trước khi hàm cần test được gọi; không bao giờ tính là "báo lỗi" | Code chạy lúc khởi tạo, ví dụ hàm tạo của biến toàn cục (C/C++) |
| `Not implemented` | Hàm vẫn là khung code chưa viết (xem [khung code chưa điền](#khung-code-chưa-điền)) | Viết thân hàm |
| `Expected error but returned normally` | Phải báo lỗi nhưng hàm trả về bình thường | Thêm kiểm tra đầu vào và `raise` / `throw` / `exit(1)` |
| `Memory limit exceeded` | Vượt giới hạn bộ nhớ (FAIL cả khi case mong đợi lỗi) | Cấp phát quá lớn, rò bộ nhớ trong vòng lặp, đệ quy / danh sách tăng mãi |
| `Output limit exceeded` | In ra hoặc trả về quá 1 MB (FAIL cả khi case mong đợi lỗi) | Bỏ lệnh in gỡ lỗi trong vòng lặp; thu nhỏ dữ liệu trả về |

### BLOCKED

| Thông báo | Nghĩa | Ai sửa, sửa gì |
|---|---|---|
| `Contract mismatch` | Code thiếu hàm hoặc sai chữ ký: **mọi** case bị chặn. Khung đỏ phía trên liệt kê chi tiết (`missing function ...`, `wrong signature for ...; expected: ...`) | **Dev**: tải lại khung code, giữ đúng chữ ký; kiểm tra đúng file, đúng phiên bản contract |
| `Contract mismatch: ...` (một số case) | Test case không còn khớp contract | **Tester**: sửa test case |
| `Compile error` | Code không biên dịch được (C/C++) hoặc sai cú pháp (Python) | **Dev**: mở **Thông báo khi kiểm tra / biên dịch code**. Nếu ghi `Compiler not found`: máy chủ thiếu gcc/g++ |
| `Runtime error at import: ...` | Python: file đúng cú pháp nhưng lỗi khi nạp (exception ở code cấp ngoài cùng, `import` gói không có, hoặc `time limit exceeded` do vòng lặp) | **Dev**: mở **Chi tiết lỗi khi nạp code**; đưa code cấp ngoài cùng vào hàm hoặc khối `if __name__ == "__main__":` |
| `Invalid test input: ...` | Giá trị trong test case không hợp với kiểu (ví dụ ngoài phạm vi sau khi đổi kiểu, ký tự `char` quá 255 với C/C++, chuỗi chứa ký tự NUL trong C); chỉ case đó bị chặn | **Tester**: sửa input |
| `Runtime error: cannot start the test program...` / `runner failure` | Máy chủ không chạy được chương trình test (hay gặp: phần mềm diệt virus chặn `.exe`) | Người quản trị máy chủ |

---

## 8. Độ phủ mã nguồn (coverage)

Độ phủ cho biết bộ test case đã **chạy qua bao nhiêu phần của code**. Đây là phép đo của kỹ thuật
kiểm thử **hộp trắng** (ISTQB), bổ sung cho các kỹ thuật hộp đen ở [mục 3](#3-viết-test-case-tốt-theo-istqb).

| Số đo trên màn hình | Thuật ngữ ISTQB | UTest tính |
|---|---|---|
| **Phủ câu lệnh (theo dòng)** | statement coverage (độ phủ câu lệnh) | số dòng thực thi đã chạy ÷ số dòng thực thi của file nộp |
| **Phủ nhánh** | branch coverage (độ phủ nhánh) | số kết quả nhánh đã đi ÷ tổng số. Điều kiện đơn có hai (đúng / sai), vòng lặp có hai (vào / thoát), mỗi `case` của `switch` là một |

Khác với định nghĩa trong giáo trình, cần biết khi đọc số:

- Câu lệnh được tính **theo dòng**: nhiều câu lệnh trên một dòng tính một lần.
- Mỗi toán hạng của `and` / `or` (`&&` / `||`) là một nhánh riêng, chặt hơn decision coverage.
  **Đây không phải MC/DC.**
- Chỉ đếm nhánh **có điều kiện**, nên 100 % nhánh chưa chắc là 100 % câu lệnh. Code không có điều
  kiện hiện **—** (không có nhánh).
- Python: dòng `def` và code ngoài hàm tính là đã phủ ngay khi nạp module, kể cả hàm không test
  case nào gọi. C/C++: biên dịch không tối ưu; code bị tiền xử lý loại bỏ và template không dùng
  không được tính.
- Số của Python và C/C++ cho "cùng" một thuật toán không so sánh được với nhau.
- **100 % không chứng minh code đúng** hay đã đáp ứng yêu cầu. Ngay cả khung code chưa viết (toàn
  bộ FAIL `Not implemented`) cũng có thể đạt 100 % phủ câu lệnh.

### Bật đo

Tab **Nộp code**, ô **Đo độ phủ (statement + branch) — chạy thêm một lượt** (được tick sẵn; bỏ tick
nếu muốn chạy nhanh). Kết quả nằm dưới bảng kết quả, mục **Độ phủ mã nguồn (coverage)**, ở tab Nộp
code và tab **Báo cáo**; ai đăng nhập cũng xem được. File CSV và báo cáo Excel **không** kèm số độ
phủ. Lần nộp không tick không đo bù được: nộp lại.

### Thời gian chạy thêm

Đo là **một lượt chạy riêng sau khi đã có PASS / FAIL**; nó không làm đổi kết quả test. Mỗi test case
được chạy lại (code đo chạy chậm hơn nên giới hạn thời gian được nới gấp 10). Tham khảo trên máy
thử với khoảng 15 case: C thêm chừng 2 giây, C++ 4–5 giây; Python mỗi case thêm chừng 0,2 giây;
C++ dùng nhiều header nặng lâu hơn. Tổng thời gian đo tối đa **60 giây** mỗi lần nộp; case chưa kịp
đo ghi "hết thời gian đo".

### Đọc kết quả

Nhãn trên cùng:

| Nhãn | Nghĩa |
|---|---|
| **Đã đo** | Mọi test case chạy được đều đo đầy đủ |
| **Đo một phần** | Có case không đo được hoặc đo thiếu. **Số liệu là cận dưới**: độ phủ thật có thể cao hơn. Khung vàng liệt kê case và lý do |
| **Không đo được** | Build bản đo hoặc phân tích thất bại. PASS / FAIL không bị ảnh hưởng |

Code không khớp contract, không biên dịch hoặc không nạp được thì không đo.

**Phần trăm được làm tròn xuống** một chữ số thập phân (11/12 hiện `91,6 %`, không phải `91,7 %`),
nên chỉ thấy `100 %` khi thật sự phủ hết. Dưới mỗi số có phân số, ví dụ `11/12`.

**Mã nguồn được tô** theo từng dòng:

| Cột / ký hiệu | Nghĩa |
|---|---|
| **✓** | Đã phủ |
| **◐** | Đã chạy nhưng thiếu nhánh (ví dụ điều kiện mới chỉ đúng, chưa lần nào sai) |
| **✗** | Chưa phủ |
| không có ký hiệu | Không phải dòng thực thi (dòng trống, chú thích, dấu ngoặc...) |
| **Số TC** | Bao nhiêu test case đã chạy dòng đó (ẩn khi đang xem một case) |
| **Nhánh** | Số kết quả nhánh đã đi / tổng số trên dòng, ví dụ `1/2` |

Chọn trong danh sách **Tất cả test case** để xem riêng dòng mà một case chạy qua. Tick
**Chỉ hiện dòng chưa phủ** để thấy các dòng ✗ và ◐ cùng vài dòng xung quanh.

**Đóng góp của từng test case**: trạng thái đo, số dòng, số nhánh case đó đi qua, và **Dòng chỉ
test case này phủ** (bỏ case đó thì dòng ấy mất độ phủ). Case không có dòng riêng **không** phải là
thừa: nó có thể đang kiểm một giá trị biên hay một yêu cầu khác.

Gặp dòng ✗ hoặc ◐, hãy hỏi: thiếu test case cho một yêu cầu? code thừa? hay yêu cầu chưa được viết
ra? Thêm test case với expected **lấy từ yêu cầu**, không chép từ kết quả code.

### Vì sao có case "không đo được" hoặc "đo một phần"

| Tình huống của test case | C / C++ | Python |
|---|---|---|
| Quá thời gian, vượt giới hạn output | không đo được | đo một phần (đến lúc bị dừng) |
| Crash: truy cập bộ nhớ sai, `abort`... (Python: `os._exit`) | không đo được | thường vẫn đo được |
| Vượt giới hạn bộ nhớ | không đo được nếu chương trình bị crash | đo một phần |
| BLOCKED hoặc chưa chạy | không đo | không đo |
| Hết 60 giây đo | không đo được | không đo được |
| Báo lỗi đúng cách: `exit(1)` (C), `throw` (C++), `raise` (Python) | đo được | đo được |

C/C++ chỉ ghi dữ liệu độ phủ khi chương trình **kết thúc đàng hoàng**; bị dừng hoặc crash thì không
có gì để đọc. Vì vậy một case "phải báo lỗi" có thể **PASS nhờ crash** nhưng không cộng độ phủ nào:
đó thường là dấu hiệu code nên kiểm tra đầu vào và `exit(1)` / `throw`. Python ghi dần trong lúc
chạy nên giữ được phần đã đi qua.

---

## 9. Câu hỏi thường gặp

**Không thấy nút cần dùng, hoặc báo "Không có quyền (403)".** Tài khoản thiếu vai (xem
[bảng quyền](#đăng-nhập-và-vai-trò)). Nhờ quản trị viên thêm vai, rồi tải lại trang.

**"Sai tên đăng nhập hoặc mật khẩu" dù gõ đúng.** Tài khoản có thể đã bị khóa; hỏi quản trị viên.

**Trang đăng nhập báo "Chưa có tài khoản".** Người quản trị máy chủ cần
[tạo quản trị viên đầu tiên](DEPLOY_LAN.md#quản-trị-viên-đầu-tiên).

**Nút "▶ Nộp & chạy test" bị mờ.** Contract chưa chốt (cần Tester và Dev duyệt), hoặc chưa chọn
file.

**Nút "Tester duyệt" / "Dev duyệt" bị mờ.** Còn thay đổi chưa lưu, vai đó đã duyệt, hoặc chính bạn
đã duyệt phía còn lại (cần người khác).

**Contract đã chốt nhưng cần sửa.** **Tạo phiên bản mới**, sửa, duyệt lại, rồi xử lý các case
"cần xem lại".

**Python nộp được nhưng C báo Contract mismatch.** C/C++ yêu cầu kiểu chính xác. Dùng khung code
của đúng ngôn ngữ.

**Actual nhìn giống Expected mà vẫn FAIL.** So số thực đang để "Bằng chính xác", sai số tuyệt
đối quá nhỏ so với độ lớn của số, sai kiểu (`"5"` khác `5`, `1` khác `true`), hoặc chuỗi thừa
khoảng trắng.

**Chạy ở máy tôi đúng, trên UTest lại sai.** UTest gọi hàm trong tiến trình mới, thư mục tạm
riêng, biến môi trường tối thiểu, không có bàn phím. Máy chủ có thể dùng trình biên dịch khác
phiên bản (ví dụ 32-bit).

**Ma trận truy vết tự chuyển về NOT_RUN.** Hàm, input, expected hoặc cách so sánh của test case
đã được sửa sau lần chạy mới nhất. Nộp code chạy lại.

**Độ phủ 100 % mà vẫn có FAIL (hoặc ngược lại).** Hai việc khác nhau: độ phủ chỉ nói dòng nào đã
chạy, không nói kết quả đúng. Xem [mục 8](#8-độ-phủ-mã-nguồn-coverage).

**Không thấy phần độ phủ, hoặc báo "Lần nộp này không đo độ phủ".** Lúc nộp không tick **Đo độ
phủ**. Nộp lại.

**Yêu cầu không PASS dù lần nộp vừa rồi PASS hết.** Một ngôn ngữ khác của contract đang có kết
quả xấu hơn ở lần nộp mới nhất của nó.

**Báo lỗi "(409)".** Người khác vừa sửa nội dung này (xem
[nhiều người cùng làm](#nhiều-người-cùng-làm)), contract đã bị khóa, mã test case đã tồn tại, hoặc
module + phiên bản đã có.

**Mở CSV trong Excel bị dồn vào một cột.** Chọn dấu **Chấm phẩy ( ; )** rồi xuất lại, hoặc dùng
**Xuất báo cáo Excel**.

**Trang đứng ở "Đang tải…" hoặc giao diện lạ sau khi nâng cấp.** Nhấn **Ctrl+F5**.

**"Không kết nối được tới máy chủ".** Cửa sổ UTest trên máy chủ đã đóng, hoặc mạng / tường lửa
chặn. Xem [DEPLOY_LAN.md](DEPLOY_LAN.md#10-sự-cố-thường-gặp).

**start.bat báo thiếu thứ gì đó.** Làm theo dòng "Cách sửa" dưới mỗi mục `[THIẾU]`, đóng cửa sổ,
chạy lại.

**Tên tài khoản Windows có dấu (thư mục tạm có ký tự tiếng Việt).** gcc không làm việc được trong
đường dẫn đó, nên UTest tự build C/C++ ở thư mục khác (`backend\data\tmp`, nếu đường dẫn này cũng
có dấu thì `ProgramData\utest-tmp`). Nếu vẫn thấy gcc / g++ "không dùng được" kèm
`Invalid argument`, cài lại MinGW không giúp: dùng thư mục tạm không dấu rồi chạy UTest trong cùng
cửa sổ PowerShell:

```powershell
New-Item -ItemType Directory -Force C:\utest_tmp
```

```powershell
$env:TEMP = "C:\utest_tmp"; $env:TMP = $env:TEMP; powershell -ExecutionPolicy Bypass -File .\run.ps1
```

**start.bat báo cổng 8000 đang bận.** `start.bat -Port 8010` trong PowerShell / cmd.

**PowerShell không cho chạy `.ps1`.** Dùng `start.bat`, hoặc
`powershell -ExecutionPolicy Bypass -File .\run.ps1`. Máy công ty khóa bằng Group Policy thì nhờ
quản trị viên.

**Dữ liệu nằm ở đâu?** `backend\data\utest.db`. Sao lưu: xem
[DEPLOY_LAN.md](DEPLOY_LAN.md#7-sao-lưu-và-khôi-phục).
