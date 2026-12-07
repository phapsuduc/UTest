# UTest — tool Unit Test theo V-Model / ISTQB

Tester soạn test case (input + expected) theo chuẩn ISTQB, dev nộp code C / C++ / Python,
tool tự sinh test driver, chạy và báo PASS / FAIL / BLOCKED. Không ai phải viết code test.

## Tài liệu
- [Hướng dẫn sử dụng](docs/HUONG_DAN.md) — bắt đầu nhanh, quy trình Tester / Dev, cách viết test
  case, bảng kiểu dữ liệu, ý nghĩa từng trạng thái, FAQ.
- [Chạy cho cả nhóm trong LAN](docs/DEPLOY_LAN.md) — tường lửa, chạy liên tục, sao lưu, nâng cấp.
- [Bộ dữ liệu demo](samples/demo/README.md) — module mẫu và kịch bản demo.

## Luồng
1. **Contract** — tester + dev thống nhất tên hàm, tham số, kiểu, khoảng giá trị → chốt.
2. **Tester** soạn test case theo contract. **Dev** tải file khung code và điền thân hàm.
3. **Dev nộp code** → kiểm tra đúng contract → chạy từng test case.
4. **Báo cáo** theo ISTQB, ma trận truy vết.

## Điểm chính
- Kiểu dữ liệu cố định kích thước cho C/C++: `int8`..`uint64`, `float32`, `float64`, mảng (C nhận
  mảng qua con trỏ `const` + `<tên>_len`).
- Số thực so theo **sai số tuyệt đối**; khung code chưa viết không bao giờ PASS.
- Mỗi test case chạy trong tiến trình riêng, có giới hạn thời gian, bộ nhớ và output.
- Nhập / xuất test case và báo cáo bằng Excel; ma trận truy vết theo từng ngôn ngữ.
- Đo độ phủ câu lệnh và nhánh (statement / branch coverage) cho Python, C, C++: mã nguồn tô theo
  dòng và đóng góp của từng test case ([cách đọc](docs/HUONG_DAN.md#8-độ-phủ-mã-nguồn-coverage)).

## Cài và chạy (Windows)
Cần Python 3.12+ và MinGW-w64 (gcc, g++) trên PATH. Kiểm tra máy và xem cách cài phần còn thiếu:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\check_env.ps1
```

Chạy: bấm đúp **`start.bat`** (hoặc `.\run.ps1`). Lần đầu cần Internet để cài thư viện Python.
Mở http://localhost:8000; máy khác cùng LAN dùng địa chỉ in ra lúc khởi động.

| Lệnh | Tác dụng |
|---|---|
| `.\run.ps1 -LocalOnly` | Chỉ máy này truy cập được |
| `.\run.ps1 -LanOnly` | Chỉ nghe trên địa chỉ IP LAN của máy |
| `.\run.ps1 -Port 8010` | Đổi cổng |
| `.\run.ps1 -Reload` | Tự nạp lại khi sửa code (phát triển UTest) |
| `.\scripts\backup_db.ps1` | Sao lưu cơ sở dữ liệu vào `backups\` |

Lần chạy đầu, cửa sổ hỏi để tạo tài khoản quản trị. Vai: Quản trị, Tester, Dev; hai lượt duyệt
contract phải là hai người khác nhau.

> **Cảnh báo:** code do vai Dev nộp chạy trên máy chạy UTest (đăng nhập không thay cho sandbox) và
> mật khẩu đi qua HTTP. Chỉ dùng trong mạng tin cậy. Xem [docs/DEPLOY_LAN.md](docs/DEPLOY_LAN.md).

## Cấu trúc
- `backend/core` — schema dùng chung, so sánh kết quả
- `backend/runner` — chạy code Python / C / C++, sinh test driver, giới hạn tài nguyên
- `backend/app` — API FastAPI + SQLite (dữ liệu ở `backend/data/utest.db`)
- `frontend` — giao diện web
- `scripts` — kiểm tra môi trường, sao lưu
- `samples` — contract, test case, code mẫu
- `docs/CONTRACTS.md` — giao kèo giữa các module
