# Chạy UTest cho cả nhóm trong mạng LAN

Một máy Windows chạy UTest ("máy chủ"), mọi người khác chỉ cần trình duyệt.
Cách dùng giao diện: [HUONG_DAN.md](HUONG_DAN.md).

## 1. Đọc trước: cảnh báo bảo mật

> **Code được nộp lên chạy thật trên máy chủ. Đăng nhập chặn người lạ và giữ mỗi người đúng vai,
> nhưng không bảo vệ máy chủ trước người có vai Dev.**

Đăng nhập làm được:

- người không có tài khoản không xem, không sửa, không nộp được gì;
- mỗi người chỉ làm được việc của vai mình, contract chỉ chốt khi **hai người khác nhau** duyệt;
- ghi lại ai tạo, sửa, duyệt và nộp.

Đăng nhập **không** làm được:

- **Code của tài khoản vai Dev chạy với đúng quyền của tài khoản Windows đang chạy UTest**: đọc /
  ghi / xóa file, kết nối mạng, **đọc hoặc sửa cả `utest.db`** (tài khoản, báo cáo, kết quả).
  Một Dev cố ý phá có thể làm mọi việc trên máy đó.
- Giới hạn tài nguyên khi chạy test (thời gian, bộ nhớ, output, số tiến trình) chỉ để code lỗi
  không làm treo máy. **Đó không phải sandbox bảo mật.**
- UTest chạy **HTTP không mã hóa**: người nghe lén trong mạng đọc được mật khẩu và phiên đăng
  nhập. Dùng mật khẩu **không dùng ở nơi nào khác**, hoặc [bật HTTPS](#https-tùy-chọn).

Quy tắc bắt buộc:

1. Chỉ chạy trong mạng nội bộ tin cậy. **Không** mở cổng ra Internet (không NAT / port forwarding,
   không đặt lên máy chủ có IP công cộng, không dùng dịch vụ tạo đường hầm).
2. Không chạy ở Wi-Fi công cộng hay Wi-Fi khách.
3. Chỉ cấp vai **Dev** cho người bạn tin tưởng để chạy chương trình trên máy chủ.
4. Nên dùng một máy (hoặc máy ảo) riêng, hoặc ít nhất một **tài khoản Windows thường (không phải
   Administrator)** không chứa dữ liệu quan trọng, mật khẩu đã lưu hay ổ mạng đã kết nối.
5. **Không** chạy UTest bằng "Run as administrator".
6. Người rời nhóm: **khóa** tài khoản ngay.
7. Chỉ dùng một mình thì chạy `-LocalOnly`. Không dùng thì tắt.

## 2. Chuẩn bị máy chủ

- Windows 10/11, Python 3.12+, MinGW-w64 (gcc, g++).
- Chép thư mục UTest vào ổ cục bộ, ví dụ `C:\UTest`. **Tránh OneDrive / Google Drive / ổ mạng**:
  chương trình đồng bộ có thể khóa hoặc ghi đè cơ sở dữ liệu đang dùng.
- Kiểm tra môi trường (chạy ở thư mục UTest). Mỗi mục `[THIẾU]` đều kèm cách sửa:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\check_env.ps1
```

Lần chạy đầu cần Internet để cài thư viện Python.

## 3. Khởi động

Bấm đúp **`start.bat`**, hoặc trong PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\run.ps1
```

Lần đầu (chưa có tài khoản nào), cửa sổ sẽ hỏi để
[tạo quản trị viên đầu tiên](#quản-trị-viên-đầu-tiên) rồi mới khởi động máy chủ.

| Tùy chọn | Ý nghĩa |
|---|---|
| (không có) | Nghe trên mọi card mạng (`0.0.0.0`), cổng 8000. Máy khác trong mạng truy cập được |
| `-Port 8010` | Đổi cổng |
| `-LocalOnly` | Chỉ máy này truy cập được (`127.0.0.1`) |
| `-LanOnly` | Chỉ nghe trên **một** địa chỉ IP LAN của máy (card có gateway). Không nghe trên VPN hay card khác; ngay trên máy chủ cũng mở bằng địa chỉ IP đó |
| `-BehindProxy` | Chỉ khi UTest đứng sau reverse proxy: xem [Sau reverse proxy](#sau-reverse-proxy-tùy-chọn) |

`start.bat` nhận cùng các tùy chọn: `start.bat -Port 8010 -LanOnly`.
`-LanOnly` chọn card mạng, **không** thay thế tường lửa.

Khi khởi động, cửa sổ in các địa chỉ để gửi cho cả nhóm, ví dụ:

```text
  Mở trên máy này:   http://localhost:8000
  Máy khác cùng LAN: http://192.168.1.10:8000   (Wi-Fi)
  Hoặc theo tên máy: http://TEN-MAY:8000
```

Nếu máy có nhiều card mạng (card ảo, VPN...) sẽ có nhiều dòng; chọn dòng của mạng mà cả nhóm đang
dùng. Địa chỉ IP có thể đổi sau khi khởi động lại router: nhờ quản trị mạng đặt IP cố định
(DHCP reservation) hoặc dùng địa chỉ theo tên máy.

## 4. Tài khoản và đăng nhập

Ba vai: **Quản trị** (quản lý tài khoản, nạp dữ liệu mẫu), **Tester**, **Dev**. Một tài khoản có
một hoặc nhiều vai; Quản trị **không** tự có quyền Tester hay Dev. Bảng quyền chi tiết:
[HUONG_DAN.md](HUONG_DAN.md#đăng-nhập-và-vai-trò). Nhóm cần **ít nhất một Tester và một Dev là hai
người khác nhau** thì mới chốt được contract.

Các lệnh dưới đây chạy **trên máy chủ**, trong thư mục `backend` (sửa `C:\UTest` cho đúng). Chạy
được khi UTest đang hoạt động. Nếu bạn dùng `UTEST_DB`, đặt cùng giá trị trước khi chạy lệnh.

```powershell
Set-Location C:\UTest\backend
```

### Quản trị viên đầu tiên

`start.bat` / `run.ps1` tự hỏi khi chưa có tài khoản nào:

| Câu hỏi | Trả lời |
|---|---|
| Tên đăng nhập [admin] | Enter để dùng `admin`, hoặc tên khác: 3–32 ký tự `a-z 0-9 . _ -` |
| Vai làm việc thêm (tester, dev) | Enter = chỉ quản trị; hoặc `tester`, `dev`, `tester,dev` |
| Tên hiển thị | Tên người, ví dụ `Nguyễn Văn A` |
| Mật khẩu (hai lần) | 8–128 ký tự, khác tên đăng nhập. Gõ không hiện chữ |

Mật khẩu quá ngắn, hai lần gõ khác nhau hoặc thông tin khác không hợp lệ: cửa sổ báo lỗi (sau khi
gõ đủ hai lần mật khẩu) rồi **hỏi lại từ câu đầu**. Sai **3 lần**, UTest vẫn khởi động nhưng chưa
ai đăng nhập được: đóng cửa sổ rồi chạy lại, hoặc dùng lệnh dưới. Tạo xong thì cửa sổ báo
`Đã tạo tài khoản ...` và các lần chạy sau không hỏi nữa.

Chạy tay (chỉ hỏi khi chưa có tài khoản nào):

```powershell
.\.venv\Scripts\python.exe -m app.admin_cli ensure-admin
```

Không có tài khoản quản trị thì trang đăng nhập hiện thông báo "Chưa có tài khoản".

### Tạo người dùng

Trên web: đăng nhập tài khoản Quản trị → **Người dùng** → **+ Thêm người dùng**: tên đăng nhập,
tên hiển thị, vai, mật khẩu ban đầu (nhập hai lần). Đưa mật khẩu cho người dùng qua kênh riêng và
nhắc họ **Đổi mật khẩu** sau lần đăng nhập đầu (UTest không tự bắt buộc).

Nút **Sửa**: đổi tên hiển thị, vai, **Khóa tài khoản**, **Đặt lại mật khẩu**. Tài khoản không xóa
được, chỉ khóa (để giữ tên trong lịch sử). Luôn phải còn ít nhất một quản trị đang hoạt động.
Đổi vai hoặc khóa có hiệu lực ngay; khóa hay đặt lại mật khẩu đăng xuất người đó khỏi mọi nơi.
Lượt duyệt đã thực hiện không bị hủy.

Bằng dòng lệnh (hỏi mật khẩu hai lần):

```powershell
.\.venv\Scripts\python.exe -m app.admin_cli create-user lan --roles tester --display "Lan"
```

```powershell
.\.venv\Scripts\python.exe -m app.admin_cli list-users
```

### Quên mật khẩu

- **Người dùng thường**: nhờ quản trị viên **Người dùng → Sửa → Đặt lại mật khẩu**.
- **Quản trị viên** (không còn ai đặt lại được trên web): trên máy chủ chạy lệnh dưới (thay
  `admin` bằng tên đăng nhập; quên cả tên thì dùng `list-users`). Lệnh này cũng **mở khóa** tài
  khoản và hủy các phiên đăng nhập cũ.

```powershell
.\.venv\Scripts\python.exe -m app.admin_cli reset-password admin
```

Ai vào được tài khoản Windows chạy UTest đều làm được việc này: hãy giữ kỹ tài khoản đó.

### Phiên đăng nhập

- Một lần đăng nhập có hiệu lực **7 ngày** trên trình duyệt đó.
- Sai mật khẩu 5 lần (cùng tên đăng nhập, cùng máy) thì phải chờ 60 giây.
- Tự đổi mật khẩu sẽ đăng xuất các trình duyệt khác của chính mình.

### HTTPS (tùy chọn)

`run.ps1` chỉ chạy HTTP. Nếu đã có chứng chỉ (file `.crt` và `.key`) mà trình duyệt của nhóm tin
cậy, khởi động trực tiếp trong thư mục `backend` (cách này chưa được kiểm thử trong dự án):

```powershell
$env:UTEST_COOKIE_SECURE = "1"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers --ssl-certfile C:\certs\utest.crt --ssl-keyfile C:\certs\utest.key
```

Giữ `--no-proxy-headers` khi chạy uvicorn trực tiếp (xem mục dưới).

### Sau reverse proxy (tùy chọn)

Mặc định UTest **không tin** các header `X-Forwarded-For` / `X-Forwarded-Proto`: chương trình chạy
trên máy chủ (kể cả code được nộp) có thể tự đặt chúng, giả làm "máy khác" ở mỗi lần thử để né
giới hạn 5 lần đăng nhập sai.

Chỉ khi thật sự có reverse proxy (nginx, IIS, Caddy...) đứng trước, bật `-BehindProxy` để UTest
thấy đúng địa chỉ người dùng; nếu không, mọi người đều mang địa chỉ của proxy và một người gõ sai
5 lần sẽ khóa tạm tên đăng nhập đó với mọi người.

Proxy chạy **trên cùng máy** (thêm `-LocalOnly` để không ai đi vòng qua proxy):

```powershell
powershell -ExecutionPolicy Bypass -File .\run.ps1 -LocalOnly -BehindProxy
```

Proxy ở **máy khác** (ghi đúng địa chỉ IP của proxy; nhiều giá trị cách nhau dấu phẩy, được ghi
dải `a.b.c.d/n`; không nhận `*`):

```powershell
powershell -ExecutionPolicy Bypass -File .\run.ps1 -BehindProxy -ProxyIp 192.168.1.5
```

Yêu cầu với proxy:

- **Giữ nguyên header `Host`** (tên máy và cổng người dùng gõ), nếu không mọi thao tác ghi bị từ
  chối (403).
- **Tự đặt (ghi đè) `X-Forwarded-For`**, không chuyển tiếp giá trị người dùng gửi lên.
- Nếu proxy làm HTTPS, đặt thêm `$env:UTEST_COOKIE_SECURE = "1"` trước khi chạy.
- Proxy ở cùng máy thì code được nộp vẫn gọi thẳng cổng của UTest từ `127.0.0.1` và giả được
  header. Muốn chặn hẳn, đặt proxy ở máy khác và dùng tường lửa chỉ cho proxy vào cổng UTest.
- Cấu hình với một proxy cụ thể chưa được kiểm thử trong dự án.

## 5. Mở cổng trên Windows Firewall

Mở **PowerShell bằng "Run as administrator"** trên máy chủ (chỉ để cấu hình tường lửa).

Xem mạng hiện tại thuộc loại nào:

```powershell
Get-NetConnectionProfile | Format-Table Name, InterfaceAlias, NetworkCategory
```

Quy tắc dưới đây chỉ áp dụng cho mạng **Private** hoặc **Domain**. Nếu mạng văn phòng đang là
`Public`, đổi sang Private (thay `Wi-Fi` bằng `InterfaceAlias` của bạn; chỉ làm với mạng tin cậy):

```powershell
Set-NetConnectionProfile -InterfaceAlias "Wi-Fi" -NetworkCategory Private
```

Cho phép cổng 8000, chỉ từ các máy cùng mạng con:

```powershell
New-NetFirewallRule -DisplayName "UTest 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private,Domain -RemoteAddress LocalSubnet
```

Đổi cổng thì thay `8000` trong lệnh. Gỡ quy tắc:

```powershell
Remove-NetFirewallRule -DisplayName "UTest 8000"
```

Kiểm tra **từ một máy khác** (`TcpTestSucceeded : True` là được):

```powershell
Test-NetConnection 192.168.1.10 -Port 8000
```

### Hộp thoại "Windows Defender Firewall has blocked..." của Python

Lần đầu chạy, Windows có thể hỏi cho phép Python. Nếu bấm **Allow**, Windows cho phép chương trình
Python trên mọi cổng; chỉ tick **Private networks**. Nếu từng bấm **Cancel**, Windows tạo quy tắc
**chặn**, và quy tắc chặn thắng quy tắc cho phép ở trên. Tìm quy tắc chặn:

```powershell
Get-NetFirewallApplicationFilter | Where-Object Program -like "*python.exe" | Get-NetFirewallRule | Where-Object Action -eq Block | Format-Table Name, DisplayName, Profile
```

Xem danh sách, rồi xóa đúng quy tắc đó theo cột `Name`:

```powershell
Remove-NetFirewallRule -Name "<giá trị cột Name>"
```

## 6. Giữ UTest chạy liên tục

- Giữ cửa sổ UTest mở (thu nhỏ được). Đóng cửa sổ hoặc Ctrl+C là dừng.
- Không để máy ngủ khi đang cắm điện: Settings > System > Power > Sleep = Never.
- Khóa màn hình (Win+L) không dừng UTest; **đăng xuất Windows** thì dừng.

### Tự chạy khi đăng nhập Windows (tùy chọn)

**Tạo quản trị viên đầu tiên trước**: nếu chưa có tài khoản, tác vụ tự chạy sẽ đứng chờ ở câu hỏi
và máy chủ chưa khởi động.

PowerShell "Run as administrator". Sửa `C:\UTest` cho đúng. Tác vụ chạy dưới tài khoản đang đăng
nhập, **không** nâng quyền:

```powershell
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument '-NoProfile -ExecutionPolicy Bypass -File "C:\UTest\run.ps1"' -WorkingDirectory "C:\UTest"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "UTest" -Action $action -Trigger $trigger -Settings $settings
```

Nếu PowerShell quản trị đang dùng tài khoản khác với tài khoản sẽ chạy UTest, thay giá trị `-User`
bằng tài khoản chạy UTest.

Dừng UTest đang chạy (dù khởi động kiểu nào):

```powershell
Get-NetTCPConnection -State Listen -LocalPort 8000 | ForEach-Object { Stop-Process -Id $_.OwningProcess }
```

Bỏ tự chạy:

```powershell
Unregister-ScheduledTask -TaskName "UTest" -Confirm:$false
```

## 7. Sao lưu và khôi phục

Toàn bộ contract, test case, lần nộp (gồm cả mã nguồn đã nộp) và **tài khoản (mật khẩu đã băm)**
nằm trong một file: `backend\data\utest.db`. Coi bản sao lưu là dữ liệu nhạy cảm. Sao lưu (chạy
được cả khi UTest đang hoạt động):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\backup_db.ps1
```

Kết quả là `backups\utest-<ngàygiờ>.db`, đã được kiểm tra toàn vẹn. Nên chép thêm sang máy / ổ
khác. Script không tự xóa bản cũ. Muốn lưu nơi khác: thêm `-OutDir D:\sao_luu`.

**Đừng để cơ sở dữ liệu trong OneDrive / Dropbox.** Chúng có thể khóa hoặc đồng bộ file đúng lúc
đang ghi dở. Nếu thư mục dự án nằm trong OneDrive (UTest sẽ ghi cảnh báo lúc khởi động), đặt
`UTEST_DB` ra ngoài trước khi chạy, ví dụ `$env:UTEST_DB = "C:\UTestData\utest.db"`, và chép file
`backend\data\utest.db` cũ sang đó khi UTest đang tắt.

Giữ 14 bản sao lưu mới nhất, xóa bản cũ hơn:

```powershell
Get-ChildItem backups\utest-*.db | Sort-Object LastWriteTime -Descending | Select-Object -Skip 14 | Remove-Item
```

Sao lưu tự động 18:00 hằng ngày (PowerShell "Run as administrator", sửa `C:\UTest`):

```powershell
Register-ScheduledTask -TaskName "UTest backup" -Trigger (New-ScheduledTaskTrigger -Daily -At 18:00) -Action (New-ScheduledTaskAction -Execute "powershell.exe" -Argument '-NoProfile -ExecutionPolicy Bypass -File "C:\UTest\scripts\backup_db.ps1"')
```

### Khôi phục

1. **Dừng UTest.**
2. Sao lưu bản hiện tại (lệnh ở trên) để còn đường quay lại.
3. Chép bản cần khôi phục đè lên (thay tên file):

```powershell
Copy-Item .\backups\utest-20260101-180000.db .\backend\data\utest.db -Force
```

4. Nếu còn file `backend\data\utest.db-journal` thì đổi tên nó đi, rồi khởi động lại.

Khôi phục cũng đưa tài khoản và mật khẩu về thời điểm sao lưu.

## 8. Nâng cấp

1. Báo cả nhóm, rồi dừng UTest.
2. Sao lưu cơ sở dữ liệu.
3. Chép **cả thư mục UTest cũ** sang chỗ khác để còn quay lại.
4. Chép file của bản mới đè lên thư mục UTest. **Giữ nguyên** `backend\data` và `backups`
   (bản mới không được chứa hai thư mục này).
5. Chạy `start.bat`: thư viện mới (nếu có) được cài tự động.
6. Mọi người tải lại trang bằng **Ctrl+F5**.
7. Mở một contract cũ và nộp thử một lần để chắc dữ liệu cũ vẫn chạy.

Khi khởi động, UTest tự bổ sung cấu trúc cơ sở dữ liệu còn thiếu của bản cũ (nếu có hai contract
trùng module + phiên bản, một bản được đánh số lại). Việc này sửa trực tiếp file `utest.db` và
không có chiều ngược lại, nên bước sao lưu ở trên là bắt buộc. Lỗi sau nâng cấp thì chép lại thư
mục cũ và bản sao lưu.

**Nâng cấp từ bản chưa có đăng nhập:**

- Khi khởi động, [tạo quản trị viên](#quản-trị-viên-đầu-tiên), rồi tạo tài khoản cho cả nhóm.
- **Lượt duyệt trên các contract còn nháp bị xóa**, phải duyệt lại bằng hai người. Contract đã
  chốt giữ nguyên, hiện "đã duyệt (trước khi có đăng nhập)".
- Dữ liệu cũ không có tên người tạo / sửa / nộp.
- Script tự gọi API (không đăng nhập) sẽ bị từ chối (401).

**Chuyển sang máy khác:** chép thư mục UTest (không cần `backend\.venv`; nếu lỡ chép, script tự
phát hiện và tạo lại), giữ `backend\data\utest.db`, rồi làm lại mục 2–5.

## 9. Cơ sở dữ liệu ở nơi khác (tùy chọn)

Đặt biến môi trường `UTEST_DB` trỏ tới file khác trước khi chạy:

```powershell
$env:UTEST_DB = "D:\utest_data\utest.db"
```

Biến này chỉ có hiệu lực trong cửa sổ đó (`start.bat` bấm đúp không thấy nó, trừ khi đặt biến
môi trường trong Windows). `backup_db.ps1` và các lệnh `admin_cli` cũng đọc `UTEST_DB`.

## 10. Sự cố thường gặp

| Hiện tượng | Cách xử lý |
|---|---|
| Máy chủ mở được, máy khác không | Kiểm tra mục 5; hai máy cùng mạng; không chạy `-LocalOnly`; router không bật "cách ly thiết bị" (client isolation) |
| "Cổng 8000 đang được chương trình khác dùng" | `start.bat -Port 8010`, và mở tường lửa cho cổng mới |
| "UTest đang chạy sẵn trên cổng ..." | Dùng luôn địa chỉ được in ra, hoặc đóng cửa sổ cũ rồi chạy lại |
| "Không kết nối được tới máy chủ" trên trang web | Cửa sổ UTest đã đóng, máy chủ ngủ, hoặc đổi IP |
| Trang đăng nhập báo "Chưa có tài khoản" | [Tạo quản trị viên đầu tiên](#quản-trị-viên-đầu-tiên). Nếu đã tạo rồi: kiểm tra `UTEST_DB` có đang trỏ file khác |
| "Sai tên đăng nhập hoặc mật khẩu" dù gõ đúng | Tài khoản có thể đã bị khóa: quản trị viên kiểm tra, hoặc [đặt lại mật khẩu](#quên-mật-khẩu) |
| "Đăng nhập sai quá nhiều lần" | Chờ 60 giây |
| "Không chấp nhận yêu cầu ghi dữ liệu từ trang web khác" (403) | Đang truy cập qua proxy đổi header `Host`: cấu hình proxy [giữ nguyên Host](#sau-reverse-proxy-tùy-chọn), hoặc mở thẳng `http://<IP hoặc tên máy>:<cổng>` |
| Giao diện lạ sau khi nâng cấp | Ctrl+F5 |
| Cài thư viện thất bại | Kiểm tra Internet / proxy (`$env:HTTPS_PROXY`) |
