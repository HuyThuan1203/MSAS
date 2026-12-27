# Nhận cảnh báo MSAS qua Telegram, Gmail và Zalo (Windows)

Hướng dẫn cho chủ hệ thống, không cần biết lập trình. Mọi kênh đều **tắt** cho đến khi bạn làm xong các bước dưới đây.

**Nên bật ít nhất hai kênh.** Mỗi kênh chạy riêng: một kênh lỗi không làm chậm hay mất tin của kênh khác. Riêng Telegram: ngày 21/05/2025 các nhà mạng
Việt Nam được yêu cầu chặn Telegram; từ tháng 7/2025 phần lớn vào lại được nhưng chưa có thông báo công khai nào gỡ lệnh đó, nên không nên chỉ dựa vào Telegram.

Thứ tự làm: tạo tài khoản (bước 1) → lưu bí mật (bước 2) → sửa cấu hình (bước 3) → gửi thử (bước 4) → liên kết nơi nhận (bước 5).

## 0. Cần có

- MSAS bản máy chủ (chạy bằng `python run.py`). Bản offline một tệp và ứng dụng desktop không gửi cảnh báo.
- Node.js đã cài (lệnh `node --version` phải in ra số phiên bản). Không có Node.js thì máy chủ không tính được tín hiệu.
- Máy chạy MSAS phải bật và có mạng. Không cần mở trình duyệt.

## 1. Tạo tài khoản cho từng kênh

Chỉ làm kênh bạn muốn dùng.

### Telegram
1. Trong Telegram, tìm `@BotFather` (có dấu xác minh), bấm Start.
2. Gửi `/newbot`, đặt tên, rồi đặt username kết thúc bằng `bot`.
3. BotFather trả về một **token**. Giữ kín như mật khẩu.
4. Mở bot vừa tạo và bấm **Start** (bot không nhắn được cho người chưa từng nhắn cho nó).

### Gmail
1. Bật **Xác minh 2 bước** cho tài khoản Google.
2. Mở <https://myaccount.google.com/apppasswords>, tạo một Mật khẩu ứng dụng tên `MSAS`.
3. Google hiện 16 ký tự chia bốn nhóm. Chép lại (có hay không có dấu cách đều được). Đây **không phải** mật khẩu Gmail của bạn.

Không thấy trang này: tài khoản chưa bật xác minh 2 bước, hoặc chỉ dùng khóa bảo mật, hoặc đang bật Bảo vệ nâng cao (Google không cho tạo).
Khi bạn đổi mật khẩu Google, Mật khẩu ứng dụng cũ bị thu hồi và phải tạo lại.

### Zalo
1. Trong ứng dụng Zalo, tìm tài khoản chính thức **Zalo Bot Manager**.
2. Trong menu chọn **Tạo bot**; trang **Zalo Bot Creator** mở ra.
3. Đặt tên bot. Tên phải bắt đầu bằng chữ `Bot`.
4. Zalo nhắn cho bạn **token**. Giữ kín như mật khẩu.
5. Nhắn một tin bất kỳ cho bot vừa tạo.

## 2. Lưu token và mật khẩu vào Windows

Mở **PowerShell** (phím Windows, gõ `powershell`, Enter). Chép từng khối, Enter, dán giá trị khi được hỏi, Enter.
Cách này không để lại bí mật trong lịch sử lệnh. Chỉ làm khối của kênh bạn dùng.

Telegram:
```powershell
$v = Read-Host 'Dan token Telegram'
[Environment]::SetEnvironmentVariable('MSAS_TELEGRAM_BOT_TOKEN', $v, 'User')
```
Gmail:
```powershell
$v = Read-Host 'Dia chi Gmail dung de gui'
[Environment]::SetEnvironmentVariable('MSAS_GMAIL_ADDRESS', $v, 'User')
$v = Read-Host 'Dan Mat khau ung dung 16 ky tu'
[Environment]::SetEnvironmentVariable('MSAS_GMAIL_APP_PASSWORD', $v, 'User')
```
Zalo:
```powershell
$v = Read-Host 'Dan token Zalo'
[Environment]::SetEnvironmentVariable('MSAS_ZALO_BOT_TOKEN', $v, 'User')
```
Sau đó **đóng PowerShell và mở cửa sổ mới**: cửa sổ cũ không thấy giá trị mới. MSAS đang chạy cũng phải khởi động lại.

Không bao giờ ghi token hay mật khẩu vào `msas.config.json`, vào ứng dụng MSAS, email hay ảnh chụp màn hình. MSAS sẽ báo lỗi nếu thấy chúng trong tệp cấu hình.

## 3. Sửa cấu hình

Mở `msas.config.json` trong thư mục MSAS bằng Notepad. Chưa có tệp này thì chạy `python build.py` một lần. Kiểm tra `"realtime"` có `"enabled": true`.
Tìm phần `"notifications"`; nếu chưa có thì thêm vào, cùng cấp với `"realtime"`, và nhớ dấu phẩy giữa các phần:

```json
"notifications": {
  "enabled": true,
  "telegram": {"enabled": true},
  "email": {"enabled": true},
  "zalo": {"enabled": true},
  "rules": [{"kinds": ["mss_reversal"], "language": "vi", "watchlist": []}]
},
```
- Nếu đây là phần **cuối cùng** trong tệp (ngay sau nó là dấu `}` đóng tệp) thì bỏ dấu phẩy sau `}`.
- Kênh nào chưa dùng thì để `false`.
- `rules` là thiết lập ban đầu cho nơi nhận mới. `mss_reversal` là S+. Sau này đổi riêng từng nơi nhận trong ứng dụng.
- `watchlist` rỗng nghĩa là các chuỗi trong `realtime.autostart`, tức các chuỗi MSAS tự khởi động. Muốn chỉ định:
  `[{"provider": "binance", "symbol": "BTCUSDT", "timeframe": "M15"}]`. MSAS tự theo dõi các chuỗi này, không cần mở trình duyệt.

## 4. Gửi thử từng kênh

Mở PowerShell mới tại thư mục MSAS. Các lệnh này gửi **tin thật**, nên phải có `--i-confirm-real-send`.

Gmail:
```powershell
python scripts/notify/channels.py test email --to dia-chi-nhan@gmail.com --i-confirm-real-send
```
Telegram và Zalo cần biết chat id trước. **Tắt MSAS**, chạy lệnh nghe, rồi nhắn một tin bất kỳ cho bot:
```powershell
python scripts/notify/channels.py listen telegram
python scripts/notify/channels.py listen zalo
```
Lệnh in ra `chat id: ...`. Bấm Ctrl+C, rồi gửi thử:
```powershell
python scripts/notify/channels.py test telegram --to CHAT_ID --i-confirm-real-send
python scripts/notify/channels.py test zalo --to CHAT_ID --i-confirm-real-send
```
In ra `sent` và điện thoại hoặc hộp thư nhận được tin là đạt. Với email, xem cả mục Spam.

## 5. Liên kết nơi nhận

Khởi động MSAS: `python run.py`. Trong ứng dụng, mở **Cài đặt → Thông báo (Telegram, Gmail, Zalo)…**

- **Telegram:** bấm *Tạo mã liên kết*, gửi nguyên dòng `/start MÃ` cho bot trong 10 phút.
- **Zalo:** giống Telegram; có thể chỉ gửi mã.
- **Gmail:** nhập địa chỉ nhận, bấm *Gửi mã*, rồi nhập mã trong thư và bấm *Xác nhận*. MSAS không đọc hộp thư của bạn.

Nơi nhận xuất hiện trong danh sách. Ở đó bạn chọn loại cảnh báo, ngôn ngữ, giờ yên lặng, danh sách theo dõi, gửi thử, tạm dừng hoặc hủy liên kết.

Làm bằng lệnh cũng được (MSAS phải đang chạy): `python scripts/notify/channels.py pair telegram`, `... pair zalo`, `... pair email --to ĐỊA_CHỈ`
rồi `... pair email --to ĐỊA_CHỈ --code MÃ`.

Lệnh dùng trong chat Telegram / Zalo: `/status`, `/watchlist`, `/pause`, `/resume`.

## 6. Xem trạng thái và ý nghĩa lỗi

`python scripts/notify/channels.py status`, hoặc mở phần Thông báo trong ứng dụng.

| Thấy gì | Nghĩa là gì | Cần làm |
|---|---|---|
| `missing environment variable` / Máy chủ chưa có token | Bước 2 chưa xong hoặc cửa sổ cũ | Làm lại bước 2, mở PowerShell mới, khởi động lại MSAS |
| Tạm giữ, `auth` (Gmail 534 / 535, Telegram 401, Zalo 401) | Token hoặc Mật khẩu ứng dụng sai hay đã bị thu hồi | Tạo mới, làm lại bước 2, khởi động lại. Tin đang chờ chưa mất, nhưng sẽ hết hạn nếu để lâu |
| Tạm giữ, `quota` (Gmail `5.4.5`, Zalo 429) | Hết hạn mức gửi | Chờ; dùng kênh khác. MSAS tự thử lại (Gmail sau 1 giờ, Zalo sau 6 giờ) |
| Tạm giữ, `unreachable` | Không nối được dịch vụ: mạng, tường lửa, nhà mạng chặn, hoặc phần mềm diệt virus thay chứng chỉ | Kiểm tra mạng. MSAS tự thử lại, chậm nhất 5 phút một lần |
| `blocked` | Bạn đã chặn bot | Bỏ chặn và liên kết lại |
| Zalo 422 | Zalo không cho bot nhắn cho chat này | Nhắn cho bot một tin rồi gửi thử lại |
| Telegram 409, hoặc Zalo báo đang có webhook | Hai chương trình cùng đọc một bot, hoặc bot đã đặt webhook | Tắt chương trình kia (kể cả lệnh `listen`) hoặc gỡ webhook |
| Chưa rõ (`uncertain`) | Dịch vụ không trả lời sau khi nhận tin. MSAS **không tự gửi lại** để tránh trùng | Xem khung chat, rồi chọn *Đã nhận được*, *Gửi lại* hoặc *Bỏ* |
| Không gửi được, `expired` | Kênh hỏng quá lâu, tin đã cũ nên bị bỏ thay vì gửi như tin mới | Sửa kênh. Tin bỏ khi quá 2 lần khung thời gian kể từ lúc nến đóng, ít nhất 15 phút |
| `Too many live subscriptions` | Quá nhiều chuỗi trực tiếp | Tăng `realtime.max_subscriptions` hoặc rút ngắn danh sách |
| `engine is not running` | Không có Node.js, hoặc `engine_worker` là `off` | Cài Node.js rồi khởi động lại |

## 7. Giới hạn cần biết

- **Gmail miễn phí:** 500 người nhận trong 24 giờ; vượt quá bị khóa gửi từ 1 đến 24 giờ (<https://support.google.com/mail/answer/22839>).
- **Telegram:** MSAS gửi tối đa 1 tin mỗi giây cho một chat và 20 tin mỗi phút cho một nhóm.
- **Zalo:** không tìm thấy hạn mức và giá chính thức. Con số 50 người dùng mỗi bot và 3000 tin mỗi tháng cho gói Basic miễn phí là do **bên thứ ba báo, chưa xác minh**.
  Tin dài hơn 2000 ký tự được rút gọn ở cuối, dòng tín hiệu luôn giữ nguyên. Zalo không có chức năng trả lời tin cũ, nên tin đính chính là một tin riêng bắt đầu bằng "CẬP NHẬT" hoặc "THU HỒI".
- "Đã gửi" nghĩa là dịch vụ đã nhận tin, không có nghĩa là bạn đã đọc.
- Cảnh báo mô tả cấu trúc giá trên nến đã đóng, không phải lời khuyên giao dịch. Giờ nến ghi theo New York (EST / EDT) và UTC.

## 8. Thu hồi

- **Ngừng một nơi nhận:** bấm *Hủy liên kết* trong ứng dụng.
- **Lộ token Telegram:** gửi `/revoke` cho `@BotFather`. **Lộ Mật khẩu ứng dụng:** xóa nó tại <https://myaccount.google.com/apppasswords>.
  **Lộ token Zalo:** vào lại Zalo Bot Creator để đổi token hoặc xóa bot (chưa kiểm tra tên nút). Sau đó làm lại bước 2 với giá trị mới.
- **Xóa bí mật khỏi Windows:**
```powershell
[Environment]::SetEnvironmentVariable('MSAS_TELEGRAM_BOT_TOKEN', $null, 'User')
[Environment]::SetEnvironmentVariable('MSAS_GMAIL_ADDRESS', $null, 'User')
[Environment]::SetEnvironmentVariable('MSAS_GMAIL_APP_PASSWORD', $null, 'User')
[Environment]::SetEnvironmentVariable('MSAS_ZALO_BOT_TOKEN', $null, 'User')
```
- **Tắt tất cả:** đặt `"notifications": {"enabled": false}` và khởi động lại.

Chạy bằng Docker (`ops/compose.private.yaml`): ghi các giá trị vào `ops/.env.private` thay cho bước 2, và sửa `ops/msas.config.private.json` thay cho bước 3.
