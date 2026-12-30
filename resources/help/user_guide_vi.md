# Hướng dẫn sử dụng

CAN Toolbox mở ra với **Log Viewer**: **Graphics** cùng danh sách signal ở cửa sổ chính, còn **Trace** của log nằm trong
một cửa sổ riêng.

![Danh sách signal và đồ thị, với Trace gắn ở bên trái](images/vi/main_window.png)

| Ở đâu | Làm gì |
|---|---|
| **File**, **Hiển thị**, **Measurement** | Mọi thao tác với log; **Hiển thị** còn mở các panel khác |
| **Công cụ → Export…** | Ghi kết quả ra file |
| **Công cụ → So sánh DBC…** | So sánh DBC trong cửa sổ riêng |
| **Cài đặt → Cài đặt…** | Ngôn ngữ, chủ đề (theo Windows, Sáng hoặc Tối), cách trace ghi ID, dữ liệu, giá trị và thời gian, độ dày đường và cursor, giới hạn đồ thị, số thập phân của Mean, Std, đường dẫn MATLAB |
| Ô tìm kiếm trên thanh menu | Mọi lệnh, log gần đây hoặc signal (Ctrl+K) |

## Bắt đầu nhanh

1. **File → Mở log…** (Ctrl+O), hoặc kéo thả file `.blf`, `.asc`, `.mf4`, `.trc`
   (PEAK), `.log` (candump) hoặc `.csv` (Export, CANedge/CANsub (mdf2csv)) vào cửa sổ.
2. **File → Thêm DBC…** để decode signal.
3. Mở rộng một frame trong trace và nhấp đúp một signal để vẽ, hoặc chọn signal bằng
   **Hiển thị → Danh sách signal**.
4. **Công cụ → Export…** (Ctrl+E) ghi phần log cần dùng ra file.

Khi đồ thị còn trống, giữa đồ thị cho biết còn thiếu gì, và nút ở đó dẫn bạn tới bước tiếp theo.

Chưa có log? **Xem thử dữ liệu mẫu** trên cửa sổ mới, còn trống, mở một log và DBC có sẵn với VehSpeed và EngSpeed đã
được vẽ. **Dữ liệu mẫu — Đóng** trên thanh trạng thái làm trống lại cửa sổ; mở log của bạn cũng vậy.

Thanh trạng thái hiện số log đang bật, các channel và số frame; bấm vào để mở **Danh sách log**. **Cảnh báo: N**
xuất hiện ở đó khi có phần bị bỏ qua hoặc bị lỗi; bấm để đọc cảnh báo trong **Thông tin log**.

### Tìm mọi lệnh

Nhấp ô tìm kiếm ở giữa thanh menu, hoặc nhấn **Ctrl+K**, rồi gõ vài từ của một lệnh, một log gần đây hoặc một
signal. Danh sách mở ngay dưới ô. Enter để chạy, mở hoặc vẽ mục đã chọn; Esc để đóng.

![Danh sách lệnh dưới ô tìm kiếm](images/vi/command_search.png)

## Các panel

Cửa sổ chính hiện Graphics, còn Trace nổi bên cạnh. **Hiển thị** mở các panel còn lại, mỗi panel là một cửa sổ riêng:

- **Danh sách log**, **File DBC**, **Marker**, **Thống kê**, **Thông tin log** và **Danh sách signal**.
- Để xem Graphics và Trace trên hai màn hình, kéo thanh tiêu đề Windows của cửa sổ Trace sang màn hình thứ hai.
  Bấm nút phóng to để dùng hết màn hình đó.
- Nút hai cửa sổ ở góc trên bên phải của một panel đã gắn tách nó thành cửa sổ riêng, và **Gắn lại** trong cửa sổ
  đó đưa nó về; **Ctrl+Shift+D** làm cả hai cho panel đang làm việc. Khi nhiều panel chung một chỗ dưới dạng tab,
  nút này tách panel đang hiện.
- Cũng có thể kéo tiêu đề panel vào cửa sổ chính để gắn vào cạnh trái hoặc phải, kéo ra ngoài để tách, hoặc nhấp
  đúp tiêu đề. Chỗ bạn để **Trace** được ghi nhớ; sau khi đóng, đưa về bằng **Hiển thị → Trace**.
- **Hiển thị → Bố cục → Tập trung đồ thị** (Ctrl+Shift+F, hoặc nút phía trên đồ thị) ẩn danh sách signal của mọi tab
  để nhường chỗ cho plot; chọn lần nữa, hoặc **Bố cục → Bình thường**, đưa nó về đúng độ rộng cũ.
- Cửa sổ hẹp tự thu các panel đã gắn (trừ Trace) và mở lại khi rộng ra.
- **Hiển thị → Đặt lại bố cục panel** đưa các panel và danh sách signal về như ở cửa sổ mới. Log, file DBC, tab, signal
  và marker vẫn giữ nguyên.

## Mở log và file DBC

- Có thể mở hoặc kéo thả nhiều file một lần. Các file được đọc lần lượt ở luồng nền; **Hủy** dừng
  file đang đọc và cả hàng đợi, giữ lại các log đã đọc xong. **File → Log gần đây** mở lại tám log gần nhất, **Tải lại** (F5) đọc lại log đang hiện.
- Log mới mở hoặc mới thả vào trở thành log duy nhất đang bật; các log trước vẫn nằm trong **Danh sách log**
  (xem *Nhiều log cùng lúc*). Log nạp mọi channel nó có; muốn thu hẹp, dùng bộ lọc **Channel** của trace.
- Khi đang kéo file, signal hoặc message, chỗ dưới con trỏ ghi rõ thả ra sẽ làm gì và phần nào bị bỏ qua. Nhấn
  Esc để hủy.
- Mỗi log đang mở giữ toàn bộ frame trong RAM, nên hãy đóng bớt log không dùng.

### File DBC

**File → File DBC…** (hoặc **Hiển thị → File DBC**) hiện **Channel → CAN** với **Mọi channel** và từng channel
của các log đang mở, cùng database dưới channel mà mỗi file decode.

![Panel File DBC](images/vi/dbc_files.png)

| Việc | Cách làm |
|---|---|
| Thêm | Chuột phải một channel → **Thêm database…**, hoặc thả file `.dbc` lên nó |
| Chuyển | Kéo file sang channel khác, hoặc chuột phải → **Gán vào channel** |
| Bỏ | **Xóa** (hoặc Delete) |
| File không tìm thấy | Hiện màu xám: nhấp đúp hoặc **Chỉ đến file…** |
| File không đọc được | Hiện màu đỏ: rê chuột vào để xem lý do. Thanh trạng thái đếm ở **File DBC không đọc được** |

Database gán cho một channel được ưu tiên hơn database ở **Mọi channel**. Kéo thả file `.dbc` vào cửa sổ sẽ thêm
cho mọi channel.

### Tra cứu DBC

**Công cụ → Tra cứu DBC…** mở cửa sổ toàn màn hình để tìm mọi message và signal của các file trong danh sách này, không cần mở log. **Tìm trong**
chọn tất cả file hoặc một file; **Thêm DBC…**, hoặc thả file `.dbc` vào cửa sổ, thêm file vào danh sách.

Thanh tìm kiếm giống của trình soạn thảo code: **Aa** phân biệt hoa thường, **ab** khớp cả từ, **.\*** coi văn bản là
biểu thức chính quy (mẫu sai thì thanh tìm viền đỏ và giữ kết quả cũ). Văn bản được tìm trong tên, ID (hex hoặc
thập phân), ghi chú, đơn vị, value table (`2 = Drive`), node gửi và nhận, và attribute. Phần khớp được tô sáng, còn
**Tìm thấy ở** cho biết chỗ khớp mà cột khác không hiện. Chọn một dòng để xem start bit, factor, khoảng giá trị
và ghi chú; value table có khung riêng. **Thêm vào đồ thị** (hoặc nhấp đúp) vẽ signal khi log đang mở có message của nó.

## Trace

Trace liệt kê từng frame: thời gian, channel, ID (ID extended kết thúc bằng `x` như CANoe), tên message, hướng,
loại, DLC và dữ liệu. Error frame màu đỏ. **Hiển thị → Trace** hiện hoặc ẩn nó.

- **Chế độ:** **Vị trí cố định** (mặc định) có một dòng cho mỗi channel và ID, hiện frame mới nhất tại hoặc trước
  cursor, giống trace vị trí cố định của CANoe; message chưa xuất hiện hiện màu xám. **Theo thời gian** liệt kê
  mọi frame theo thứ tự thời gian, và cursor đi theo frame đang chọn. Dòng chữ phía trên các dòng trace cho biết
  đang ở chế độ nào; **Xem từng frame** ở đó chuyển sang Theo thời gian.
- **Thời gian:** tương đối, **Tuyệt đối** (khi log ghi mốc bắt đầu) hoặc **Δt so với tham chiếu**.
- **Mở rộng một frame** (mũi tên, nhấp đúp hoặc →) để xem signal đã decode. **Hiển thị → Mở hết** và **Thu hết**
  áp dụng cho mọi frame.
- **Sắp xếp** bằng cách nhấp tiêu đề cột; nhấp lần nữa để đảo chiều, nhấp **Time** để về thứ tự thời gian.
- Khi Trace hẹp, các điều khiển không còn chỗ trên hàng lọc nằm trong menu ở cuối hàng.
- Nhấp chuột phải vào trace → **Hiển thị** đổi ID và dữ liệu giữa hex và thập phân, giá trị signal giữa ký hiệu và
  số; **Cài đặt → Cài đặt…** (nhóm **Trace**) có cùng các lựa chọn đó và chọn 3, 6 hoặc 9 chữ số thập phân cho thời
  gian (mặc định 3).
- **Nguồn** (chuột phải tiêu đề) hiện mỗi frame đến từ log nào.
- Nút **Chi tiết** ở cuối hàng lọc mở panel dưới trace với mọi thông tin của frame đang chọn: thời gian, channel,
  ID, tên và ghi chú message, cờ, log chứa frame, các byte dữ liệu và bảng signal gồm giá trị, giá trị raw, đơn vị
  và ghi chú DBC.

### Lọc và tìm

Một ô phía trên trace làm cả hai việc. Gõ ID, khoảng ID và một phần tên, ví dụ
`100, 200-2FF, 18FF00x, Engine`, hoặc một **điều kiện signal**; nhãn bên trái ô cho biết nó hiểu là
loại nào (**ID** hay **ƒ**). Nhấn Enter để áp dụng. **Hiện** thu hẹp thêm theo **Channel**,
**Hướng** và **Hiện error frame**.

Các bộ lọc đang áp dụng được liệt kê phía trên các dòng trace: bấm một mục (**✕**) để bỏ nó, hoặc **Bỏ mọi bộ lọc**
(cũng có ở **Hiển thị → Tìm → Bỏ mọi bộ lọc của trace**). Chỗ đó cũng báo khi không frame nào qua lọc, khi nội dung ô
không dùng được (bộ lọc hợp lệ gần nhất vẫn giữ) và khi một log bị tắt hoặc không đọc được.

Một phần tên khớp với tên message **hoặc tên một signal của nó**: `EngSpeed` tìm các frame của message chứa signal
đó. Ba nút trong ô hoạt động như thanh tìm của trình soạn thảo code: **Aa** phân biệt hoa thường, **ab** chỉ khớp cả
từ (`Eng` không tìm ra `Engine`), **.\*** đọc nội dung ô như regular expression, cũng tìm trong tên signal. Đổi một
nút là áp dụng ngay; dấu ✕ xóa ô.

- `!` trước một mục ẩn những gì nó khớp: `!100`, `!100-1FF`, `!Engine`.
- Tên được gợi ý khi gõ; nhấn ↓ ở ô trống để xem mười lần tìm gần nhất.
- Chuột phải một frame → **Chỉ hiện message này** hoặc **Ẩn message này**.
- **N ID không có DBC** ở thanh trạng thái lọc trace theo các ID đó.

Điều kiện signal chỉ giữ các frame có signal đã decode thỏa một phép thử:

```text
EngSpeed > 3000
GearLock == "LOCKED"
CAN2::Brake.Pressure >= 10 and not Gear == 0
```

Dùng `==`, `!=`, `<`, `<=`, `>`, `>=` với một số (cả `0x1F`) hoặc tên trong value table, ghép bằng `and`, `or`,
`not` và dấu ngoặc. Thêm tiền tố `CAN2::` hoặc `Message.` để chọn đúng một signal. Frame không chứa signal thì
không bao giờ thỏa phép thử, nên `and` giữa hai message không khớp frame nào; hãy dùng `or`. Lỗi được đánh dấu tại
ô và điều kiện trước đó vẫn được giữ.

Chọn **Tìm** thay cho **Lọc** để giữ nguyên mọi frame và nhảy qua các kết quả: Enter hoặc **▶** (F3) tới frame
khớp kế tiếp, **◀** (Shift+F3) tới frame khớp trước đó. Ctrl+F đưa con trỏ vào ô.

### Ghim, tham chiếu và sao chép

- **Ghim** (chuột phải một frame) giữ frame trong dải phía trên trace; chọn nó sẽ đưa cursor và đồ thị tới đó.
  **Bỏ ghim** và **Bỏ ghim tất cả** nằm trong menu của dải.
- **Đặt làm tham chiếu** chọn một frame để so sánh: **Thời gian → Δt so với tham chiếu** hiện thời gian có dấu
  tính từ frame đó, và các frame khác của cùng message tô sáng byte dữ liệu khác. **Esc** bỏ tham chiếu.
- **Sao chép** (Ctrl+C) chép các dòng đã chọn; **Xuất phần đã chọn…** chỉ export các frame đó.

## Vẽ signal

Mở **Hiển thị → Danh sách signal**, có ô tìm kiếm và bộ lọc **Channel**, **Message**.

![Danh sách signal](images/vi/signal_browser.png)

| Để vẽ | Cách làm |
|---|---|
| Một signal | Bấm nút vẽ trên dòng của nó (bàn phím: **Enter**), nhấp đúp, hoặc kéo vào đồ thị |
| Mọi signal của một message | Chọn dòng message rồi bấm **Thêm vào đồ thị** |
| Từ trace | Nhấp đúp một dòng signal, hoặc chuột phải → **Vẽ signal này** |
| Cả message từ trace | Kéo dòng message vào đồ thị hoặc danh sách signal: một nhóm mang tên message |

Trong Danh sách signal, chấm tròn đánh dấu signal mà tab đồ thị đang mở đang vẽ, vòng tròn rỗng là signal có trong
danh sách nhưng chưa được vẽ: tick nó trong danh sách cạnh đồ thị.

Ctrl+C (hoặc chuột phải → **Sao chép tên**) chép tên các dòng đang chọn; **Sao chép** chép cả dòng. Mỗi signal có
một lane riêng trên cùng trục thời gian và giữ giá trị cho tới frame kế tiếp. Khi các lane không đủ chỗ, cuộn bằng thanh
ở bên phải đồ thị hoặc **Shift+lăn chuột**; chọn một signal trong danh sách sẽ đưa lane của nó ra màn hình. Khi đang đo
trực tiếp, một tab vẽ tối đa 20 signal.

Signal đã vẽ thuộc về message của nó, không gắn với một channel: mở log mà bus đó được ghi trên channel khác thì
signal được vẽ từ channel đó. Khi message có trên nhiều channel, channel số nhỏ nhất được vẽ và thanh trạng thái
báo lại; gán DBC vào channel bạn muốn.

### Danh sách signal bên cạnh đồ thị

Bảng bên cạnh đồ thị hiện ra cùng signal đầu tiên (muốn mở khi còn trống, kéo cạnh trái của đồ thị). Đó là những
gì đang vẽ: màu của từng đường vẽ, giá trị tại cursor 1 (**C1**, text theo value table nếu có) và tại cursor 2 (**C2**),
chênh lệch giữa hai giá trị (**Δ**) và **Đơn vị**. **—** nghĩa là không có giá trị, ví dụ trước sample đầu tiên. Bỏ tick
một dòng để giữ signal mà không vẽ. Signal không có trong log hiện tại hiện màu xám. Chuột phải tiêu đề để hiện thêm
cột: **Min**, **Max**, **Trung bình** và **Độ lệch chuẩn** (giữa hai cursor, còn lại tính trên khoảng thời gian đang
hiển thị) và **y** (số thô).

Ô tìm kiếm phía trên danh sách chỉ hiện các signal có tên, hoặc tên nhóm, chứa chữ bạn gõ; Esc để xóa. Mỗi tab có ô
tìm riêng.

Chuột phải danh sách để dùng **Sao chép tên**, **Sao chép**, **Thêm signal…**, **Nhóm mới**, **Đổi tên**, **Xóa**,
**Chuyển sang nhóm**, **Chép sang tab**, **Chuyển sang tab**, **Hiện các signal khớp** / **Ẩn các signal khớp** (khi đang
tìm), **Mở/Thu hết** và **Chế độ vẽ theo lựa chọn** (các dòng đang chọn chính là những gì đồ thị vẽ). Kéo dòng để sắp
xếp lại hoặc chuyển giữa các nhóm, hoặc thả lên tab khác để chép hay chuyển sang đó.

**Hiển thị → Hoàn tác xóa** (Ctrl+Z) đưa signal, nhóm và marker đã xóa về đúng chỗ cũ, lần xóa mới nhất trước, tối đa
20 lần xóa. Workspace mới hoặc vừa mở không có gì để hoàn tác, và đóng một tab thì bỏ lịch sử xóa của tab đó. Trong ô
nhập chữ, Ctrl+Z hoàn tác phần bạn gõ.

### Bố cục và trục Y

- Một nhóm cho mỗi signal một lane riêng. **Bố cục → Một lane chung** (menu của nhóm) vẽ các signal đang tick chồng
  lên nhau trên một trục Y chung (tối đa 16 signal mỗi lane).
- Trục Y đọc như CANoe: tên và đơn vị chạy dọc mép trục theo màu signal; signal có value table hiện text.
- **Dải Y** (chuột phải signal hoặc lane): **Tự động**, hoặc **Cố định…** với min và max bạn nhập. **Lưu tỷ lệ
  hiện tại** và **Khôi phục** đưa dải đã lưu trở lại sau khi zoom; **Hiển thị → Đồ thị → Y tự động cho tất cả** đặt
  mọi lane về Tự động.
- **Độ dày đường** trong **Cài đặt → Cài đặt…** (nhóm **Đồ thị**) chọn độ dày đường vẽ cho mọi tab (1 đến 4 px).
- Nút **+** sau tab Graphics cuối (Ctrl+T) thêm một tab với signal, nhóm và bố cục riêng. Nhấp đúp vào tab để đổi tên;
  chuột phải → **Nhân đôi** để tạo bản sao; **×** hoặc nhấp chuột giữa để đóng.
- Mọi tab hiện cùng khoảng thời gian và cursor. Bỏ tick **Hiển thị → Đồng bộ thời gian và cursor giữa các tab** để mỗi
  tab giữ riêng của mình; marker vẫn dùng chung.
- **Bus load** của một channel cũng vẽ được như một signal: **Thống kê → Channels →** chuột phải → **Vẽ bus load**
  (cần bitrate của channel, xem *Bitrate*).

### Thanh công cụ đồ thị và cursor

![Thanh công cụ đồ thị khi bật 2 Cursor](images/vi/graph_toolbar_two_cursors.png)

| Nút | Tác dụng |
|---|---|
| **Vừa khung** / **Vừa trục X** / **Vừa trục Y** | Vừa cả hai trục, chỉ trục thời gian, hoặc chỉ các plot (hai nút sau cũng có ở **Hiển thị → Đồ thị**) |
| **Phóng to / Thu nhỏ** | Co giãn trục thời gian quanh cursor |
| **Cursor** (Ctrl+.) | Hiện một cursor, t1 |
| **2 Cursor** (Ctrl+,) | Hiện t1, t2 và Δt |
| **◀ / ▶** | Đưa t1 tới lần đổi giá trị trước hoặc sau của signal đang chọn |
| **Hiện điểm sample** | Đánh dấu từng sample bằng một chấm khi mức zoom đủ chỗ |
| **Tập trung đồ thị** | Ẩn hoặc hiện danh sách signal |
| **Xóa plot** | Bỏ plot đang chọn; chuột phải một plot → **Xóa đồ thị** bỏ tất cả |
| **Ảnh ▾** | Lưu các plot thành PNG hoặc chép vào clipboard |

- **Cursor** và **2 Cursor** loại trừ nhau; tắt nút đang sáng thì không còn cursor nào.
- Kéo cursor thì nó bám vào sample gần nhất; giữ **Shift** để đặt tự do. ← / → đưa t1 từng sample của signal đang
  chọn.
- **Hiển thị → Tìm → Đi tới thời điểm…** (Ctrl+G) đưa t1 tới thời điểm bạn gõ: giây tính từ frame đầu (`12.5`), giờ trong
  ngày (`12:34:56.789`) hoặc ngày giờ (`2024-05-01 12:34:56.789`); hai dạng sau cần log có mốc bắt đầu.
- Để chuột yên trên một đường cursor để đọc signal của lane và giá trị của nó tại đó.
- **Ảnh ▾** thêm thời gian của cursor (t1, hoặc t1, t2 và Δt) phía trên các plot; không có cursor thì ảnh chỉ gồm
  các plot.
- Log mở ra ở 50 s cuối với t1 tại frame cuối; thanh cuộn dưới đồ thị di chuyển dọc log, và thu nhỏ dừng ở 1000 s
  (**Cài đặt → Đồ thị** đổi cả hai, và số thập phân mà **Mean**, **Std** hiện).
- Đoạn đường nét đứt nghĩa là mất sample: giá trị bị giữ quá 1,5 chu kỳ gửi. Signal gửi theo sự kiện không bao giờ
  bị nét đứt.

### Marker

Marker đánh dấu một thời điểm. Nhấp đúp dải phía trên các plot, hoặc nhấn **M** khi đồ thị đang focus, để thêm
marker tại t1. Kéo cờ để di chuyển; chuột phải để sửa, khóa, ẩn hoặc xóa.

![Panel Marker](images/vi/markers.png)

- Rê chuột lên một cờ để đọc giá trị của mọi signal đang vẽ tại thời điểm của nó; để chuột yên trên đường của nó
  trong một lane để đọc giá trị của lane đó kèm tên marker.
- **Hiển thị → Marker** liệt kê tất cả: sửa tên, màu, nhóm và ghi chú, hoặc chọn hai marker rồi **Đo Δt**.
- **Alt+←** / **Alt+→** nhảy tới marker trước hoặc sau.
- Marker lưu trong log (global marker của CANoe) bị khóa: ẩn được nhưng không di chuyển hay xóa được. Ở trace
  theo thời gian, marker là các dòng.

## Thống kê, thông tin log và bitrate

**Hiển thị → Thống kê** có hai tab. **Số message** liệt kê số lượng và chu kỳ theo message,
tính trên các frame mà bộ lọc trace giữ lại (khi đó tab ghi **đã lọc**). **Channels** liệt kê số
frame, frame mỗi giây (trung bình và giây bận nhất), error, remote, CAN FD, BRS và bus load ước tính của từng
channel.

**Hiển thị → Thông tin log** hiện file, thời điểm bắt đầu, DBC, log của lần export gần nhất và những gì reader bỏ
qua, ví dụ đối tượng LIN.

![Thông tin log](images/vi/log_info.png)

### Bitrate

Bus load là ước tính từ số bit của từng frame, có tính stuff bit; log không chứa frame gửi lại hay error frame. Nó
tính trên mọi frame của log, bất kể bộ lọc trace, và cần bitrate của channel. **Measurement → Bitrate…** liệt kê
các channel với bitrate **Nominal** và **Data** (CAN FD) theo kbit/s. DBC có thuộc tính `Baudrate` và
`BaudrateCANFD` sẽ cấp giá trị này; giá trị bạn gõ được ưu tiên. Channel chưa có bitrate thì không hiện load, lý do
nằm trong tooltip.

## Nhiều log cùng lúc

Mỗi log đang mở là một nguồn của một **measurement**, như Offline Mode của CANoe. Các nguồn được tick **Bật**
trong panel **Danh sách log** được gộp thành một trace, đồ thị, bảng thống kê và export. Với một nguồn được tick
thì không khác gì mở riêng log đó.

- **File → Thêm log…** mở log và tick chúng cạnh các log khác. **Thêm thư mục…** (hoặc kéo thả thư mục) thêm
  mọi log trong thư mục, tùy chọn gồm thư mục con, xếp theo thời điểm bắt đầu, và cảnh báo trước khi đọc nhiều dữ
  liệu (hơn 20 file hoặc 1 GB).
- Nhấp đúp một dòng, hoặc **Chỉ bật log này**, để xem riêng một log. Menu của dòng còn có **Bật tất cả**, **Tắt**,
  **Export…**, **Tải lại** và **Đóng**; log không tìm thấy thì ghi **Xóa** thay cho Đóng.
- **Gộp theo ngày giờ** (mặc định) đặt mỗi log tại thời điểm bắt đầu riêng, nên khoảng trống giữa các file vẫn là
  khoảng trống. **Gộp chỉ theo time stamp** cho mọi log bắt đầu từ 0 và chồng các lần chạy lên nhau. Log không có
  mốc bắt đầu tuyệt đối bị loại khỏi phép gộp theo ngày giờ và được đánh dấu; hãy dùng *chỉ theo time stamp* hoặc
  đặt **Offset**.
- **Offset:** nhấp đúp ô rồi gõ số giây (`1.5`, `-0.25`) để dịch một log.
- **Chồng lấn:** hai log đang bật có frame cùng channel trong cùng khoảng thời gian sẽ được đánh dấu ở panel Danh
  sách log và thanh trạng thái. Không có gì bị chặn.

## Thiết lập channel của CAN interface

**Measurement → Cấu hình phần cứng…** chọn channel nào của CAN interface (Vector hoặc PEAK PCAN) được hiển thị
thành **CAN n** nào. Ứng dụng chỉ nghe khi ô **Chỉ nghe** được tick (mặc định); nếu bỏ tick, interface acknowledge
frame như mọi node khác.

- **Quét** hỏi các driver đã cài về channel của chúng; nhấp đúp một channel để thêm thành một dòng. Driver còn
  thiếu được nêu tên dưới danh sách (cài Vector Driver Setup hoặc driver PEAK PCAN).
- **Thêm** và **Xóa** sửa các dòng bằng tay: số **CAN**, **Interface**, **Channel** (Vector: số channel, kèm
  **Serial** khi nối nhiều thiết bị; PCAN: tên như `PCAN_USBBUS1`), **Bitrate** tính bằng kbit/s, **CAN FD** cùng
  bitrate **Data**, **Chỉ nghe**. Bitrate phải khớp với bus.
- Mọi dòng phải cùng một loại interface. Lỗi trong bảng được liệt kê ở cuối và **OK** bị khóa cho đến khi hết lỗi.

## Đo trực tiếp

Sau khi thiết lập phần cứng, **Measurement → Bắt đầu measurement** (F9) mở các interface; trace, graph và
statistics được điền dần khi frame đến. **Measurement → Dừng measurement** (Esc hay Shift+F9) kết thúc và mở capture
đã hoàn tất như một log bình thường. File là BLF tên `capture_<ngày>_<giờ>.blf` trong **Thư mục capture** của hộp thoại phần cứng (mặc định
`Documents\CAN Toolbox\Captures`); đóng cửa sổ khi đang đo cũng kết thúc capture.

- **Theo dõi** giữ frame mới nhất trong khung nhìn; cuộn lên thì thoát chế độ này, cuộn xuống cuối thì bật lại.
- Thanh trạng thái hiển thị thời gian đã đo, số frame và tải của từng channel.
- Vẽ signal như khi mở log; graph hiển thị hai phút gần nhất.
- Mở, thêm hoặc đóng log, Export và workspace phải chờ **Dừng**.

## Workspace

Workspace là một file `.cantoolbox.json` ghi nhớ phiên làm việc: log, phần gán DBC, file định nghĩa signal, thiết lập trace, signal đã vẽ,
marker, frame ghim, bitrate và cursor.

- **File → Lưu workspace…** (Ctrl+S) ghi file; **Mở workspace…**, **Workspace gần đây**, hoặc kéo thả file vào cửa
  sổ, nạp lại; **Workspace mới** (Ctrl+N) bắt đầu lại từ đầu.
- Đường dẫn lưu tương đối so với file workspace, nên thư mục dự án có thể di chuyển hoặc chia sẻ.
- Khi workspace nhắc tới file DBC, log hoặc file định nghĩa không còn ở chỗ cũ, cửa sổ **Không tìm thấy file** liệt kê chúng trước
  khi nạp gì: **Chỉ đến file…** cho từng file, hoặc để **Tìm trong thư mục…** lấy các file cùng tên từ một thư mục.
  **Bỏ qua** (thành **Mở** khi đã chỉ đủ file) xóa khỏi workspace các log bạn không chọn file; DBC không chọn vẫn
  nằm ở **Thiếu file** trên thanh trạng thái (bấm để chọn lại). Lưu workspace để giữ thay đổi.

## Export

**Công cụ → Export…** (Ctrl+E) ghi các log đang bật, đã gộp, từ một lần cắt ra mọi định dạng bạn tick.
**Export…** ở một dòng của panel Danh sách log chỉ export log đó; **Xuất phần đã chọn…** trong menu trace chỉ export
các frame đang chọn.

![Hộp thoại Export](images/vi/export_dialog.png)

1. **Phạm vi:** toàn bộ log, khoảng giữa hai cursor, hoặc từ/đến theo giây. Tick **Chỉ các frame đang hiện trong
   trace** để áp dụng bộ lọc hiện tại.
2. **Mốc thời gian** giữ thời gian gốc hoặc bắt đầu từ 0.
3. **Định dạng đầu ra:** BLF, ASC, MF4, CSV, **MAT frames**, **MAT signals**, **Simulink Dataset**. Hai định dạng
   signal decode phần đã cắt nên cần một file DBC đã gán trong viewer.
4. **Đầu ra:** một thư mục và một tên file. Mỗi định dạng thêm đuôi riêng; khi tick từ hai trong số MAT frames, MAT
   signals và Simulink Dataset, mỗi loại thêm `_frames`, `_signals` hoặc `_dataset` vào tên. Export hỏi trước khi
   ghi đè file. Dòng phía trên các nút cho biết sẽ ghi gì: khoảng thời gian, số frame, channel nào và định dạng nào.
5. Export xong, **Mở thư mục** ở thanh trạng thái mở nơi chứa các file. Khi **Hủy** hoặc gặp lỗi, chỉ các file đã
   ghi đầy đủ được giữ lại; thanh trạng thái và Log Info ghi tên chúng. Vài bước, như ghi file MAT, phải xong rồi
   export mới dừng.

| Định nghĩa signal | File của **MAT signals** / **Simulink Dataset** |
|---|---|
| Không có, hoặc bỏ tick **Dùng file định nghĩa** | `<tên>.mat`: mỗi message của DBC một nhóm, signal nằm bên trong |
| Có file định nghĩa | `<tên>.mat`, hoặc `<tên>_input.mat` và `<tên>_output.mat` khi file khai báo cả hai phía |

File BLF giữ frame CAN và CAN FD, error frame, channel, hướng và thời gian nanosecond; marker, ghi chú và đối tượng
không phải CAN không được chép, **Thông tin log** nêu tên chúng. ASC giữ mốc bắt đầu đến mili giây và không lưu ID
hay dữ liệu của error frame. Signal giữ timestamp CAN; không có gì bị resample. Message có trên nhiều channel được
export từ channel mà đồ thị vẽ, tức channel số nhỏ nhất; **Thông tin log** nêu tên nó. Simulink Dataset cần MATLAB; các
định dạng khác thì không. Nội dung của nó và cách đưa vào model nằm trong
[hướng dẫn Simulink Dataset](https://github.com/longvo92/can-toolbox/blob/main/docs/simulink-dataset.md) (tiếng Anh).

### Định nghĩa signal

File định nghĩa chọn nội dung của **MAT signals** và **Simulink Dataset**: các interface, element của chúng và giá
trị lấy từ đâu. Chỉ một file: Excel (`.xlsx`), CSV, YAML, JSON hoặc TXT.

1. Gán các file DBC, mở **Export…** và bấm **Xuất file mẫu…**. Chọn định dạng; file liệt kê mọi message và signal
   của các DBC đó.
2. Xóa phần không cần, đổi tên interface và element, điền các trường còn trống. Để thêm output, dùng sheet
   **Outputs**, ghi `output` ở cột `Side`, hoặc điền mục output trống trong file YAML, JSON, TXT.
3. Chọn file ở **File định nghĩa** rồi export. Workspace ghi nhớ file này.

| Cột (Excel, CSV) | Key (YAML, JSON, TXT) | Ý nghĩa |
|---|---|---|
| `Interface`, `Data Element` | `name`, `element` | Tên trong file MATLAB |
| `CAN Signal` | `can_signal` | Tên signal trong DBC. Để trống: element không đọc từ CAN và giữ giá trị 0 |
| `Message` | `message` | Tùy chọn. Để trống: lấy message có nhiều mẫu nhất của signal đó trong đoạn cắt |
| `Datatype` | `dtype` | `double` (mặc định), `single`, `boolean`, `int8` … `uint64` |
| `Value Map` | `value_map` | Các cặp `CAN=model`, ví dụ `0=1, 4=2`; giá trị không liệt kê được giữ nguyên. Áp dụng trước |
| `Formula` | `formula` | Áp dụng sau Value Map, `x` là giá trị: `/10`, `x*2+1`. Trong Excel hãy viết `x*-1`, đừng viết `-x` |
| `Constant` | `constant` | Giá trị cố định thay cho signal CAN |
| `Enabled` | `enabled` | `FALSE` bỏ qua dòng |

`Constant` không dùng chung với `CAN Signal`, `Message`, `Value Map` hoặc `Formula`: file bị từ chối, không bên nào
ghi đè bên nào. File mẫu Excel giải thích ở sheet **Help**, YAML và TXT giải thích trong comment.

Excel có hai sheet **Inputs** và **Outputs**. File CSV là một bảng có thêm cột `Side` (`input` hoặc `output`); nếu
Excel trên máy tách cột bằng `;`, mở CSV dấu `,` qua **Data → From Text/CSV**. Trong YAML, JSON và TXT, phía nằm ở
interface:

```yaml
interfaces:
  - name: VehicleInputs
    side: input
    elements:
      - {element: VehicleSpeed, dtype: single, can_signal: VehicleSpeedCAN, formula: "/10"}
      - {element: Enable, dtype: boolean, constant: true}
```

Nếu file dùng CAN Signal hoặc Message không có trong DBC đã gán, **Export** liệt kê chúng trước: **Tiếp tục** ghi
các element đó bằng 0, **Hủy** không export gì.

## So sánh DBC

![Cửa sổ So sánh DBC](images/vi/compare.png)

1. **Công cụ → So sánh DBC…**, rồi chọn **File** hoặc **Folder** và chọn đầu vào OLD và NEW cùng loại.
2. Trong **Cài đặt → Cài đặt…** chọn **Ngôn ngữ GUI** và **Ngôn ngữ report**. Để trống **Report Path** thì report
   `compared_<old>_vs_<new>.xlsx` lưu cạnh NEW, hoặc chọn một đường dẫn.
3. Ở chế độ folder, **Ghép cặp DBC thủ công…** ép cặp DBC hoặc đánh dấu file OLD là **Đã xóa**. Cặp đã lưu thắng
   ghép tự động; file OLD không liệt kê coi như bị xóa, file NEW không được tham chiếu coi như thêm mới.
4. **Ghép cặp ECU…** đổi tên node ECU cho lần so sánh; report giữ tên gốc.
5. **ECU focus** quét cả hai đầu vào; tick các node cần gồm bằng **Chọn ECU…**. Transmitter được chọn gồm mọi
   signal đổi của nó; receiver được chọn chỉ gồm signal của riêng nó. Đổi đầu vào hoặc ghép cặp ECU sẽ xóa phần đã
   chọn.
6. **Gồm mục không đổi** liệt kê cả message và signal không đổi.
7. Ở chế độ folder, **Bỏ qua message routing** ẩn bản routing của gateway (xem bên dưới).
8. Bấm **Chạy so sánh**; report được ghi tự động. Bấm **Mở report**.

Trạng thái kết thúc cho biết lỗi file và các cặp cần xem lại. **Report chưa đầy đủ** nghĩa là một số đầu vào không
so sánh được, và report như vậy không có thay đổi nào không có nghĩa là bằng nhau.

### Message routing

ECU gateway nhận một message trên một mạng rồi gửi lại trên mạng khác. Mỗi mạng là một DBC trong folder, nên cùng
một thay đổi hiện hai lần. **Bỏ qua message routing** ẩn bản routing và giữ bản gốc. Message là bản routing khi một
DBC khác của cùng baseline có message **cùng tên** mà một node của ECU **nhận**, và chính ECU đó **gửi** bản này.

ECU có thể mang tên node khác nhau trên mỗi mạng. Trong **Cặp node routing…**, ghép các tên đó, ví dụ `IVC_P`
(PCAN) với `IVC_D` (DiagCAN). Node cùng tên trên hai mạng được ghép sẵn. Một dòng chỉ bị ẩn khi message của nó là
bản routing ở mọi phía có mặt, nên routing thay đổi giữa OLD và NEW vẫn hiện ra. **Tổng quan** ghi các cặp node, số
message routing đã ẩn và từng bản routing tìm thấy.

### Cách ghép cặp

DBC cùng đường dẫn được ghép trước, sau đó tìm file đã đổi tên. Trong các file đã ghép, message khớp theo frame
key, rồi tên, rồi điểm đổi tên; signal khớp theo tên rồi điểm đổi tên. Độ tin cậy đổi tên (**High**, **Medium**,
**Low**) chỉ là heuristic, nên hãy xem lại các dòng Medium và Low. Message chuyển sang DBC khác hoặc signal chuyển
sang message khác hiện là Added/Removed.

### Report Excel

- **Tổng quan** (Summary) đứng đầu: Complete hoặc Incomplete, chính sách ghép, tổng số thay đổi, độ phủ, chẩn đoán
  file và ghép cặp ECU.
- **Tổng quan DBC** chỉ có ở report folder. **Chi tiết message** và **Chi tiết signal** lọc được theo loại, CAN ID
  hoặc ECU; dòng đổi tên có độ tin cậy và lý do ghép.
- Tên có cột OLD và NEW riêng. Các trường khác hiện giá trị bằng nhau một lần, hoặc thay đổi dạng `old->new`.
  **Thuộc tính thay đổi** liệt kê các delta, ví dụ `Start Bit: 56->57; Length: 8->16`.
- Đóng workbook trước khi chạy so sánh lại. Trùng tên message, frame key hoặc tên signal là lỗi parse: so sánh file
  trực tiếp dừng lại, so sánh folder vẫn tạo report một phần.

## Phím tắt

| Phím | Tác dụng |
|---|---|
| Ctrl+K | Tìm lệnh: chạy lệnh, mở log gần đây hoặc vẽ signal |
| Ctrl+O / F5 | Mở log / tải lại |
| Ctrl+N / Ctrl+S | Workspace mới / lưu workspace |
| Ctrl+E | Export |
| Ctrl+G | Đi tới thời điểm |
| Ctrl+F / F3 / Shift+F3 | Tìm trong trace / kết quả kế tiếp / kết quả trước |
| Ctrl+T | Đồ thị mới |
| Ctrl+Shift+F | Tập trung đồ thị |
| Shift+lăn chuột | Cuộn các lane |
| Ctrl+Z | Hoàn tác xóa (signal, nhóm, marker) |
| Ctrl+0, Ctrl+Shift+X, Ctrl+Shift+Y | Vừa khung, vừa trục X, vừa trục Y |
| Ctrl++ / Ctrl+- | Phóng to / thu nhỏ |
| Ctrl+. / Ctrl+, | Cursor / 2 Cursor (nhấn lại để tắt) |
| ← / → | Đưa t1 từng sample |
| M, Alt+← / Alt+→ | Thêm marker; marker trước / sau |
| F9 / Esc, Shift+F9 | Bắt đầu / dừng measurement (trong trace, Esc bỏ frame tham chiếu trước) |

## Tài liệu thêm

[README](https://github.com/longvo92/can-toolbox#documentation) liên kết tới hướng dẫn này, bản tiếng Anh,
[Migrating from 1.0](https://github.com/longvo92/can-toolbox/blob/main/docs/migration-2.0.md), ghi chú kiến trúc và
changelog; [Releases](https://github.com/longvo92/can-toolbox/releases) có các bản tải về.

## Cần biết

- Viewer không bao giờ replay hay mô phỏng log.
- Đối tượng BLF không phải frame CAN (LIN, Ethernet, ghi chú) được liệt kê trong **Thông tin log** nhưng không hiện
  trong trace và không được chép vào phần cắt.
- Phát hiện đổi tên DBC là heuristic; việc chuyển giữa message hoặc file hiện là Added/Removed.
- CSV do Export ghi mở lại được ở đây nhưng không mang cờ error-state-indicator.
