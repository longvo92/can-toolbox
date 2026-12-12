# Hướng dẫn sử dụng

CAN Toolbox mở ra với **Log Viewer**: trace của log CAN, đồ thị signal và các panel xung quanh.
Mọi thao tác với log nằm trong các menu **File**, **Hiển thị** và **Measurement**, còn **Công cụ → Export…**
ghi kết quả ra file. **Công cụ → So sánh DBC…** mở phần so sánh DBC trong cửa sổ riêng, còn **Cài đặt → Cài đặt…** gồm ngôn ngữ,
chủ đề (theo Windows, Sáng hoặc Tối), độ dày đường đồ thị, độ dày cursor và đường dẫn MATLAB.

## Bắt đầu nhanh

1. **Mở log** trên thanh công cụ (Ctrl+O), hoặc kéo thả file `.blf`, `.asc`, `.mf4`, `.trc`
   (PEAK), `.log` (candump) hoặc `.csv` (Export, CANedge/CANsub (mdf2csv)) vào cửa sổ.
2. **Thêm DBC** trên thanh công cụ để decode signal.
3. Mở rộng một frame trong trace và nhấp đúp một signal để vẽ, hoặc chọn signal bằng
   **Thêm signal** trên thanh công cụ.
4. **Export** trên thanh công cụ (Ctrl+E) ghi phần log cần dùng ra các định dạng cần dùng.

Khi đồ thị còn trống, nút ở giữa đồ thị dẫn bạn tới bước tiếp theo.

**Ctrl+K** (**Hiển thị → Bảng lệnh…**) mở ô tìm kiếm: gõ vài từ của một lệnh, một log gần đây hoặc một signal,
rồi nhấn Enter để chạy, mở hoặc vẽ nó. Esc đóng ô.

## Mở log và file DBC

- Có thể mở hoặc kéo thả nhiều file một lần. Các file được đọc lần lượt ở luồng nền; **Hủy** dừng
  cả hàng đợi. **File → Log gần đây** mở lại tám log gần nhất, **Tải lại** (F5) đọc lại log
  đang hiện.
- Log mở thêm chứ không thay thế nhau. Panel **Danh sách log**, ở đầu cột trái, liệt kê mọi log đang mở; xem
  *Nhiều log cùng lúc*.
- Log nạp mọi channel nó có. Muốn thu hẹp, dùng bộ lọc **Channel** của trace.
- **File → File DBC…** (hoặc **Hiển thị → File DBC**) hiện **Channel → CAN** với **Mọi channel** và
  từng channel của các log đang mở, cùng database dưới channel mà mỗi file decode. Nhấp chuột phải
  một channel rồi chọn **Thêm database…**, hoặc thả file `.dbc` lên nó. Kéo file sang channel khác,
  hoặc bấm chuột phải **Gán vào channel**, để chuyển; **Xóa** (hoặc Delete) bỏ file. File không tìm
  thấy hiện màu xám: nhấp đúp hoặc dùng **Chỉ đến file…** để chỉ chỗ mới. Database gán cho một
  channel được ưu tiên hơn database ở **Mọi channel**. Kéo thả file `.dbc` vào cửa sổ sẽ thêm cho
  mọi channel.
- Mỗi log đang mở giữ toàn bộ frame trong RAM, nên hãy đóng bớt log không dùng.

## Trace

Trace mở trong một cửa sổ riêng cạnh đồ thị; **Hiển thị → Trace** hiện hoặc ẩn nó. Trace liệt kê
từng frame: thời gian, channel, ID (ID extended kết thúc bằng `x` như CANoe), tên
message, hướng, loại, DLC và dữ liệu. Error frame màu đỏ.

- **Chế độ** chọn cách liệt kê frame. **Vị trí cố định** (mặc định) có một dòng cho mỗi channel
  và ID, hiện frame mới nhất tại hoặc trước cursor 1, giống trace vị trí cố định của CANoe;
  message chưa xuất hiện hiện màu xám. **Theo thời gian** liệt kê mọi frame theo thứ tự thời gian,
  và cursor 1 đi theo frame đang chọn.
- **Thời gian** hiện thời gian tương đối, **Tuyệt đối** (giờ thực, khi log ghi mốc bắt đầu) hoặc
  **Δt so với tham chiếu**.
- **Mở rộng một frame** (mũi tên, nhấp đúp hoặc →) để xem signal đã decode: tên ở cột **Tên**,
  giá trị vật lý hoặc text theo value table ở cột **Dữ liệu**. **Hiển thị → Mở hết** và
  **Thu hết** (cũng có trong menu chuột phải của trace) áp dụng cho mọi frame.
- **Sắp xếp** bằng cách nhấp tiêu đề cột; nhấp lần nữa để đảo chiều, nhấp **Time** để về thứ tự
  thời gian. Giá trị bằng nhau giữ thứ tự thời gian.
- **Hiển thị → Hiển thị** đổi ID và dữ liệu giữa hex và thập phân, giá trị signal giữa ký hiệu
  và số.
- **Hiển thị → Chi tiết frame** (cũng có trong menu chuột phải) mở panel dưới trace với mọi
  thông tin của frame đang chọn: thời gian, channel, ID, tên và ghi chú message, cờ, log chứa
  frame, các byte dữ liệu và bảng signal gồm giá trị, giá trị raw, đơn vị và ghi chú DBC.
- **Nguồn** (chuột phải tiêu đề trace) hiện mỗi frame đến từ log nào.

### Lọc và tìm

Một ô phía trên trace làm cả hai việc. Gõ ID, khoảng ID và một phần tên, ví dụ
`100, 200-2FF, 18FF00x, Engine`, hoặc một **điều kiện signal**; nhãn bên trái ô cho biết nó hiểu là
loại nào (**ID** hay **ƒ**). Nhấn Enter để áp dụng. **Hiện** thu hẹp thêm theo **Channel**,
**Hướng** và **Hiện error frame**; nút **.\*** đọc nội dung ô như một regular expression.

- Thêm `!` trước một mục để ẩn những gì nó khớp: `!100`, `!100-1FF`, `!Engine`.
- Tên signal và message được gợi ý khi gõ; nhấn ↓ ở ô trống để xem mười lần tìm gần nhất.
- Chuột phải một frame → **Chỉ hiện message này** hoặc **Ẩn message này**.
- **N ID không có DBC** ở thanh trạng thái lọc trace theo các ID đó.

Điều kiện signal chỉ giữ các frame có signal đã decode thỏa một phép thử:

```text
EngSpeed > 3000
GearLock == "LOCKED"
CAN2::Brake.Pressure >= 10 and not Gear == 0
```

Dùng `==`, `!=`, `<`, `<=`, `>`, `>=` với một số (cả `0x1F`) hoặc tên trong value table, ghép
bằng `and`, `or`, `not` và dấu ngoặc. Thêm tiền tố `CAN2::` hoặc `Message.` để chọn đúng một
signal. Frame không chứa signal thì không bao giờ thỏa phép thử, nên `and` giữa hai message
không khớp frame nào; hãy dùng `or`. Lỗi được đánh dấu tại ô và điều kiện trước đó vẫn được giữ.

Chọn **Tìm** thay cho **Lọc** để giữ nguyên mọi frame và nhảy qua các kết quả: Enter hoặc **▶** (F3) tới frame khớp
kế tiếp, **◀** (Shift+F3) tới frame khớp trước đó. Ctrl+F đưa con trỏ vào ô.

### Ghim, tham chiếu và sao chép

- **Ghim** (chuột phải một frame) giữ frame trong dải phía trên trace. Chọn một frame đã ghim sẽ
  đưa cursor 1 và đồ thị tới đó. **Bỏ ghim** và **Bỏ ghim tất cả** nằm trong menu của dải.
- **Đặt làm tham chiếu** chọn một frame để so sánh: **Thời gian → Δt so với tham chiếu** hiện
  thời gian có dấu tính từ frame đó, và các frame khác của cùng message tô sáng byte dữ liệu
  khác. **Esc** bỏ tham chiếu.
- **Sao chép** (Ctrl+C) chép các dòng đã chọn; **Xuất phần đã chọn…** chỉ export các frame đó.

## Vẽ signal

Mở **Hiển thị → Danh sách signal**, có ô tìm kiếm và bộ lọc **Channel**, **Message**. Nhấp đúp
một signal, kéo phần đã chọn vào đồ thị, hoặc bấm **Thêm vào đồ thị**. Ctrl+C (hoặc chuột phải →
**Sao chép tên**) chép tên các signal và message đang chọn; **Sao chép** chép cả dòng. Trong trace, nhấp đúp một dòng signal (hoặc chuột phải →
**Vẽ signal này**) để vẽ riêng signal đó. Cũng có thể kéo một dòng
message từ trace vào đồ thị hoặc danh sách signal để vẽ mọi signal của nó trong một nhóm mang tên
message. Mỗi signal có một plot riêng trên cùng trục thời gian và giữ giá trị cho tới frame kế
tiếp. Một tab đồ thị chứa tối đa 20 signal, và các plot chia nhau chiều cao của đồ thị.

Signal đã vẽ thuộc về message của nó, không gắn với một channel: mở log mà bus đó được ghi trên
channel khác thì signal được vẽ từ channel đó, tooltip ghi rõ channel. Khi message có trên nhiều
channel, channel số nhỏ nhất được vẽ và thanh trạng thái báo lại; gán DBC vào channel bạn muốn.

### Danh sách signal

Bảng bên cạnh đồ thị là những gì đang vẽ. Mỗi dòng hiện tên signal theo màu đường vẽ, cột
**Value** là giá trị tại cursor 1 (text theo value table nếu có),
**Value2** là giá trị tại cursor 2, cùng **Min**, **Max** và **Chênh lệch** — tính trên khoảng
giữa hai cursor khi đang đo, còn lại tính trên khoảng thời gian đang hiển thị. Bỏ tick một dòng
để giữ signal mà không vẽ. Signal không có trong log hiện tại hiện màu xám và không được vẽ. Khi danh sách hẹp, **Min** và **Max** tạm ẩn để nhường chỗ cho tên; kéo rộng danh sách để thấy lại. Chuột phải tiêu đề danh sách để hiện hoặc ẩn cột, ví dụ **y** (số thô).

Chuột phải danh sách để dùng **Sao chép tên** (cũng là Ctrl+C), **Sao chép**, **Thêm signal…**,
**Nhóm mới**, **Đổi tên**, **Xóa**, **Chuyển sang nhóm**, **Mở/Thu hết** và **Chế độ vẽ theo lựa
chọn** (các dòng đang chọn chính là những gì đồ thị vẽ). Kéo dòng để sắp xếp lại hoặc chuyển giữa
các nhóm; phím Delete xóa.

### Bố cục và trục Y

- Một nhóm cho mỗi signal một lane riêng. **Bố cục → Một lane chung** (menu chuột phải của nhóm)
  vẽ các signal đang tick của nhóm chồng lên nhau trên một trục Y chung. Một lane chứa tối đa 16
  signal.
- Trục Y đọc như CANoe: tên và đơn vị signal chạy dọc mép trục theo màu signal, và signal có
  value table hiện text thay cho số.
- **Dải Y** (chuột phải signal hoặc lane) chọn **Tự động**, bám theo dữ liệu, hoặc
  **Cố định…**, hiện khoảng min và max bạn nhập. **Lưu tỷ lệ hiện tại** và **Khôi phục** đưa
  dải đã lưu trở lại sau khi zoom. **Hiển thị → Y tự động cho tất cả** đặt mọi lane về Tự động.
- **Hiển thị → Đồ thị mới** (Ctrl+T, hoặc nút đồ thị mới sau tab cuối) thêm một tab đồ thị với
  signal, nhóm và bố cục riêng. Nhấp đúp vào tab để đổi tên; nút **×** hoặc nhấp chuột giữa để đóng. Cursor, marker và khoảng
  thời gian dùng chung cho mọi tab.
- **Bus load** của một channel cũng vẽ được như một signal: chuột phải channel trong **Thống kê →
  Channels → Vẽ bus load**. Cần bitrate của channel (xem *Bitrate*).

### Thanh công cụ đồ thị và cursor

| Nút | Tác dụng |
|---|---|
| **Vừa khung** / **Vừa trục X** / **Vừa trục Y** | Vừa cả hai trục, chỉ trục thời gian, hoặc chỉ các plot |
| **Phóng to / Thu nhỏ** | Co giãn trục thời gian quanh cursor 1 |
| **Cursor 1 / Cursor 2** | Hiện cursor chính và cursor đo |
| **◀ / ▶** | Đưa cursor 1 tới lần đổi giá trị trước hoặc sau của signal đang chọn |
| **Hiện điểm sample** | Đánh dấu từng sample bằng một chấm khi mức zoom đủ chỗ |
| **Xóa plot** | Bỏ plot đang chọn; chuột phải một plot → **Xóa đồ thị** bỏ tất cả |
| **Ảnh ▾** | Lưu các plot thành PNG hoặc chép vào clipboard |

- Log mở ra ở 50 s cuối với cursor 1 tại frame cuối; thanh cuộn dưới đồ thị di chuyển dọc log,
  và thu nhỏ dừng ở 1000 s (**Cài đặt → Đồ thị** đổi cả hai).
- Kéo cursor thì nó bám vào sample gần nhất; giữ **Shift** để đặt tự do. ← / → đưa cursor 1 từng
  sample của signal đang chọn.
- **Hiển thị → Đi tới thời điểm…** (Ctrl+G) đưa cursor 1 tới thời điểm bạn gõ: giây tính từ frame
  đầu (`12.5`), giờ trong ngày (`12:34:56.789`) hoặc ngày giờ (`2024-05-01 12:34:56.789`). Hai
  dạng sau cần log có mốc bắt đầu.
- Để chuột yên trên một đường cursor trong plot để đọc signal của plot và giá trị của nó tại cursor
  đó.
- Khi bật **Cursor 2**, phần đọc số liệt kê giá trị tại mỗi cursor, hiệu của chúng và Δt.
- Đoạn đường nét đứt nghĩa là mất sample: giá trị bị giữ quá 1,5 chu kỳ gửi. Signal gửi theo
  sự kiện không bao giờ bị nét đứt.

### Marker

Marker đánh dấu một thời điểm. Nhấp đúp dải phía trên các plot, hoặc nhấn **M** khi đồ thị đang
focus, để thêm marker tại cursor 1. Kéo cờ để di chuyển; chuột phải để sửa, khóa, ẩn hoặc xóa.
**Hiển thị → Marker** liệt kê tất cả: sửa tên, màu, nhóm và ghi chú, hoặc chọn hai marker rồi
**Đo Δt**. **Alt+←** / **Alt+→** nhảy tới marker trước hoặc sau. Marker lưu trong log (global
marker của CANoe) bị khóa: ẩn được nhưng không di chuyển hay xóa được. Ở trace theo thời gian,
marker là các dòng tại thời điểm của chúng.

## Thống kê và bitrate

**Thống kê**, **Thông tin log** và **Marker** dùng chung một vùng tab bên phải đồ thị; kéo một
panel sang bên trái hoặc ra ngoài cửa sổ để nó nổi riêng. Cửa sổ hẹp tự thu các panel hai bên và mở
lại khi rộng ra.

**Hiển thị → Thống kê** có hai tab. **Messages** liệt kê số lượng và chu kỳ theo message.
**Channels** liệt kê số frame, frame mỗi giây (trung bình và giây bận nhất), error, remote, CAN FD,
BRS và bus load ước tính của từng channel. **Hiển thị → Thông tin log** hiện file, thời điểm bắt
đầu, DBC, log của lần export gần nhất và những gì reader bỏ qua, ví dụ đối tượng LIN.

### Bitrate

Bus load là ước tính từ số bit của từng frame, có tính stuff bit; log không chứa frame gửi lại hay
error frame. Nó tính trên mọi frame của log, bất kể bộ lọc trace, và cần bitrate của channel.
**Measurement → Bitrate…** liệt kê các channel với bitrate **Nominal** và **Data** (CAN FD) theo
kbit/s. DBC có thuộc tính `Baudrate` và `BaudrateCANFD` sẽ cấp giá trị này; giá trị bạn gõ được ưu
tiên. Channel chưa có bitrate thì không hiện load, lý do nằm trong tooltip.

## Nhiều log cùng lúc

Mỗi log đang mở là một nguồn của một **measurement**, như Offline Mode của CANoe. Các nguồn được
tick **Bật** trong panel **Danh sách log** được gộp thành một trace, đồ thị, bảng thống kê và export.
Với một nguồn được tick thì không khác gì mở riêng log đó.

- **Measurement → Thêm log…** mở log và tick chúng cạnh các log khác. **Thêm thư mục…** (hoặc kéo
  thả thư mục) thêm mọi log trong thư mục, tùy chọn gồm thư mục con, xếp theo thời điểm bắt đầu,
  và cảnh báo trước khi đọc nhiều dữ liệu (hơn 20 file hoặc 1 GB).
- Nhấp đúp một dòng, hoặc dùng **Chỉ bật log này**, để xem riêng một log. Menu của dòng còn có
  **Bật tất cả**, **Tắt**, **Export…**, **Tải lại** và **Đóng**; log không tìm thấy thì ghi **Xóa** thay cho Đóng, và phím Delete làm đúng việc
  đó.
- **Gộp theo ngày giờ** (mặc định) đặt mỗi log tại thời điểm bắt đầu riêng, nên khoảng trống giữa
  các file vẫn là khoảng trống. **Gộp chỉ theo time stamp** cho mọi log bắt đầu từ 0 và chồng các
  lần chạy lên nhau. Log không có mốc bắt đầu tuyệt đối (candump hoặc CSV không có ngày) bị loại
  khỏi phép gộp theo ngày giờ và được đánh dấu; hãy dùng *chỉ theo time stamp* hoặc đặt **Offset**.
- **Offset:** nhấp đúp ô rồi gõ số giây (`1.5`, `-0.25`) để dịch một log.
- **Chồng lấn:** hai log đang bật có frame cùng channel trong cùng khoảng thời gian sẽ được đánh
  dấu ở panel Danh sách log và thanh trạng thái. Không có gì bị chặn.

## Thiết lập channel của CAN interface

**Measurement → Cấu hình phần cứng…** chọn channel nào của CAN interface (Vector hoặc PEAK PCAN)
được hiển thị thành **CAN n** nào. Ứng dụng chỉ nghe khi ô **Chỉ nghe** được tick (mặc định); nếu bỏ tick, interface acknowledge frame như mọi node khác.

- **Quét** hỏi các driver đã cài về channel của chúng; nhấp đúp một channel để thêm thành một dòng.
  Driver còn thiếu được nêu tên trong dòng chữ dưới danh sách (cài Vector Driver Setup hoặc driver
  PEAK PCAN).
- **Thêm** và **Xóa** sửa các dòng bằng tay. Mỗi dòng có số **CAN**, **Interface**, **Channel**
  (Vector: số channel, kèm **Serial** của thiết bị khi nối nhiều thiết bị; PCAN: tên như
  `PCAN_USBBUS1`), **Bitrate** tính bằng kbit/s, **CAN FD** cùng bitrate **Data**, và **Chỉ nghe**.
  Bitrate phải khớp với bus: PCAN chỉ nhận một tập bitrate cố định.
- Mọi dòng phải cùng một loại interface: đừng trộn Vector và PCAN.
- Lỗi trong bảng được liệt kê ở cuối và **OK** bị khóa cho đến khi hết lỗi.

## Đo trực tiếp

Sau khi thiết lập phần cứng, nút **Bắt đầu** ở cuối bên phải thanh công cụ (hoặc **Measurement → Bắt đầu
measurement**, F9) mở các interface; trace, graph và statistics được điền dần khi frame đến. Nút đó khi đó
thành **Dừng**; nhấn nó (hoặc **Dừng measurement**, Esc hay Shift+F9) sẽ kết thúc và mở capture đã hoàn
tất như một log bình thường, nên mọi thao tác ở trên đều dùng được. File là BLF tên
`capture_<ngày>_<giờ>.blf` trong **Thư mục capture** của hộp thoại phần cứng (mặc định
`Documents\CAN Toolbox\Captures`); đóng cửa sổ khi đang đo cũng kết thúc capture.

- **Theo dõi** giữ frame mới nhất trong khung nhìn; cuộn lên thì thoát chế độ này, cuộn xuống cuối
  thì bật lại.
- Thanh trạng thái hiển thị thời gian đã đo, số frame và tải của từng channel.
- Vẽ signal như khi mở log; graph hiển thị hai phút gần nhất.
- Mở, thêm hoặc đóng log, Export và workspace phải chờ **Dừng**. Điều kiện signal áp dụng
  cho capture sau khi nó được mở.

## Workspace

Workspace là một file `.cantoolbox.json` ghi nhớ phiên làm việc: log, phần gán DBC, thiết lập
trace, signal đã vẽ, marker, frame ghim, bitrate và cursor.

- **File → Lưu workspace…** (Ctrl+S) ghi file; **Mở workspace…**, **Workspace gần đây**, hoặc kéo thả file vào cửa sổ,
  nạp lại; **Workspace mới** (Ctrl+N) bắt đầu lại từ đầu.
- Đường dẫn lưu tương đối so với file workspace, nên thư mục dự án có thể di chuyển hoặc chia sẻ.
- Khi workspace nhắc tới file DBC hoặc log không còn ở chỗ cũ, cửa sổ **Không tìm thấy file** liệt
  kê chúng trước khi nạp gì. Chọn file thay thế cho từng file bằng **Chỉ đến file…** (file có thể đổi
  tên), để **Tìm trong thư mục…** lấy các file cùng tên từ thư mục bạn chọn, hoặc **Xóa** một mục;
  **Mở** áp dụng lựa chọn, **Bỏ qua** mở workspace mà không thay. Lưu workspace sẽ ghi đường dẫn mới.
  File còn thiếu hiện là **Thiếu file** ở thanh trạng thái (bấm để chọn lại) và, với log, là
  **Không tìm thấy** ở panel Danh sách log.

## Export

**Công cụ → Export…** (Ctrl+E) ghi các log đang bật, đã gộp, từ một lần cắt ra mọi định dạng bạn
tick. **Export…** ở một dòng của panel Danh sách log chỉ export log đó; **Xuất phần đã chọn…** trong
menu trace chỉ export các frame đang chọn.

1. **Phạm vi:** toàn bộ log, khoảng giữa hai cursor đồ thị, hoặc từ/đến theo giây. Tick **Chỉ các
   frame đang hiện trong trace** để áp dụng bộ lọc hiện tại.
2. **Mốc thời gian** giữ thời gian gốc hoặc bắt đầu từ 0.
3. **Định dạng đầu ra:** BLF, ASC, MF4, CSV, **MAT frames**, **MAT signals**, **Simulink
   Dataset**. Hai định dạng signal decode phần đã cắt và cần định nghĩa: DBC đã gán trong viewer,
   file mapping config, Excel template, hoặc kết hợp.
4. **Đầu ra:** một thư mục và một tên file, ghi đúng như bạn gõ. Mỗi định dạng thêm đuôi riêng.
   Khi tick từ hai trong số MAT frames, MAT signals và Simulink Dataset, mỗi loại thêm `_frames`,
   `_signals` hoặc `_dataset` vào tên. Export hỏi trước khi ghi đè file.
5. Export xong, **Mở thư mục** ở thanh trạng thái mở nơi chứa các file.

| Đầu vào | File |
|---|---|
| Không có định nghĩa | `<tên>.mat` với struct `Frames`, cộng các định dạng frame đã tick |
| Chỉ DBC | `<tên>.mat`: mỗi message một nhóm, signal nằm bên trong |
| Mapping config hoặc Excel template | `<tên>.mat`, hoặc `<tên>_input.mat` và `<tên>_output.mat` khi khai báo cả hai phía |

File BLF giữ frame CAN và CAN FD, error frame, channel, hướng và thời gian nanosecond; marker,
ghi chú và đối tượng không phải CAN không được chép, **Thông tin log** nêu tên chúng. ASC giữ
mốc bắt đầu đến mili giây và không lưu ID hay dữ liệu của error frame. Signal giữ timestamp CAN;
không có gì bị resample. Simulink Dataset cần MATLAB; các định dạng khác thì không. Nội dung của nó và cách đưa vào model
nằm trong [hướng dẫn Simulink Dataset](https://github.com/longvo92/can-toolbox/blob/main/docs/simulink-dataset.md) (tiếng Anh).

### File mapping

Mapping config là một schema, viết bằng YAML, JSON hoặc TXT. Mỗi element khai báo datatype và,
tùy chọn, signal CAN nguồn, `formula` áp dụng sau khi decode, `status_mapping` áp dụng trước, hoặc
`value` hằng không bao giờ decode.

```yaml
version: 2
interfaces:
  - name: VehicleInputs
    side: input
    elements:
      - element: VehicleSpeed
        dtype: single
        can_signal: VehicleSpeedCAN
        formula: "/10"
      - element: Enable
        dtype: boolean
        value: true
```

Excel template có hai sheet **Inputs** và **Outputs**, header ở dòng 1, các cột
`Interface | Data Element | CAN Signal | Datatype | Formula | Status Mapping | Enabled`. **Save
Excel template…** ghi một workbook trống; **Save upgraded config…** ghi lại config cũ theo schema
hiện tại. Khi config và template cùng mô tả một element thì config thắng. `excel_skip_keywords`
bỏ các dòng template chứa một trong các từ đó. File `signal_mapping.yaml` (hoặc `.json`, `.txt`)
cạnh ứng dụng được dùng khi không chọn config. File viết cho bản 1.0 vẫn nạp được; xem
[Migrating from 1.0](https://github.com/longvo92/can-toolbox/blob/main/docs/migration-2.0.md).

## So sánh DBC

1. **Công cụ → So sánh DBC…**, rồi chọn **File** hoặc **Folder** và chọn đầu vào OLD và NEW cùng
   loại.
2. Trong **Cài đặt → Cài đặt…** chọn **Ngôn ngữ GUI** và **Ngôn ngữ report**. Để trống **Report
   Path** thì report `compared_<old>_vs_<new>.xlsx` lưu cạnh NEW, hoặc chọn một đường dẫn.
3. Ở chế độ folder, **Ghép cặp DBC thủ công…** ép cặp DBC hoặc đánh dấu file OLD là **Đã xóa**.
   Cặp đã lưu thắng ghép tự động; file OLD không liệt kê coi như bị xóa, file NEW không được tham
   chiếu coi như thêm mới.
4. **Ghép cặp ECU…** đổi tên node ECU cho lần so sánh; report giữ tên gốc.
5. Bật **ECU focus** để quét cả hai đầu vào, rồi tick các node cần gồm bằng **Chọn ECU…**.
   Transmitter được chọn gồm mọi signal đổi của nó; receiver được chọn chỉ gồm signal của riêng
   nó. Đổi đầu vào hoặc ghép cặp ECU sẽ xóa phần đã chọn.
6. Bật **Gồm mục không đổi** để liệt kê cả message và signal không đổi.
7. Ở chế độ folder, bật **Bỏ qua message routing** để ẩn bản routing của gateway (xem bên dưới).
8. Bấm **Chạy so sánh**; report được ghi tự động. Bấm **Mở report**.

Trạng thái kết thúc cho biết lỗi file và các cặp cần xem lại. **Report chưa đầy đủ** nghĩa là một
số đầu vào không so sánh được, và report như vậy không có thay đổi nào không có nghĩa là bằng nhau.

### Message routing

ECU gateway nhận một message trên một mạng rồi gửi lại trên mạng khác. Mỗi mạng là một DBC trong
folder, nên cùng một thay đổi hiện hai lần. **Bỏ qua message routing** ẩn bản routing và giữ bản
gốc. Message là bản routing khi một DBC khác của cùng baseline có message **cùng tên** mà một node
của ECU **nhận**, và chính ECU đó **gửi** bản này.

ECU có thể mang tên node khác nhau trên mỗi mạng. Trong **Cặp node routing…**, ghép các tên đó, ví
dụ `IVC_P` (PCAN) với `IVC_D` (DiagCAN). Node cùng tên trên hai mạng được ghép sẵn. Một dòng chỉ bị
ẩn khi message của nó là bản routing ở mọi phía có mặt, nên routing thay đổi giữa OLD và NEW vẫn
hiện ra. **Tổng quan** ghi các cặp node, số message routing đã ẩn và từng bản routing tìm thấy.

### Cách ghép cặp

DBC cùng đường dẫn được ghép trước, sau đó tìm file đã đổi tên. Trong các file đã ghép, message
khớp theo frame key, rồi tên, rồi điểm đổi tên; signal khớp theo tên rồi điểm đổi tên. Độ tin cậy
đổi tên (**High**, **Medium**, **Low**) chỉ là heuristic, nên hãy xem lại các dòng Medium và Low.
Message chuyển sang DBC khác hoặc signal chuyển sang message khác hiện là Added/Removed.

### Report Excel

- **Tổng quan** (Summary) đứng đầu: Complete hoặc Incomplete, chính sách ghép, tổng số thay đổi,
  độ phủ, chẩn đoán file và ghép cặp ECU.
- **Tổng quan DBC** chỉ có ở report folder. **Chi tiết message** và **Chi tiết signal** lọc được
  theo loại, CAN ID hoặc ECU; dòng đổi tên có độ tin cậy và lý do ghép.
- Tên có cột OLD và NEW riêng. Các trường khác hiện giá trị bằng nhau một lần, hoặc thay đổi dạng
  `old->new`. **Thuộc tính thay đổi** liệt kê các delta, ví dụ `Start Bit: 56->57; Length: 8->16`.
- Đóng workbook trước khi chạy so sánh lại. Trùng tên message, frame key hoặc tên signal là lỗi
  parse: so sánh file trực tiếp dừng lại, so sánh folder vẫn tạo report một phần.

## Phím tắt

| Phím | Tác dụng |
|---|---|
| Ctrl+K | Bảng lệnh: chạy lệnh, mở log gần đây hoặc vẽ signal |
| Ctrl+O / F5 | Mở log / tải lại |
| Ctrl+N / Ctrl+S | Workspace mới / lưu workspace |
| Ctrl+E | Export |
| Ctrl+G | Đi tới thời điểm |
| Ctrl+F / F3 / Shift+F3 | Tìm trong trace / kết quả kế tiếp / kết quả trước |
| Ctrl+T | Đồ thị mới |
| Ctrl+0, Ctrl+Shift+X, Ctrl+Shift+Y | Vừa khung, vừa trục X, vừa trục Y |
| Ctrl++ / Ctrl+- | Phóng to / thu nhỏ |
| Ctrl+. / Ctrl+, | Một cursor / hai cursor |
| ← / → | Đưa cursor 1 từng sample |
| M, Alt+← / Alt+→ | Thêm marker; marker trước / sau |
| F9 / Esc, Shift+F9 | Bắt đầu / dừng measurement (trong trace, Esc bỏ frame tham chiếu trước) |

## Tài liệu thêm

[README](https://github.com/longvo92/can-toolbox#documentation) liên kết tới hướng dẫn này, bản tiếng Anh,
[Migrating from 1.0](https://github.com/longvo92/can-toolbox/blob/main/docs/migration-2.0.md),
ghi chú kiến trúc và changelog; [Releases](https://github.com/longvo92/can-toolbox/releases) có các bản tải về.

## Cần biết

- Viewer không bao giờ replay hay mô phỏng log.
- Đối tượng BLF không phải frame CAN (LIN, Ethernet, ghi chú) được liệt kê trong **Thông tin
  log** nhưng không hiện trong trace và không được chép vào phần cắt.
- Phát hiện đổi tên DBC là heuristic; việc chuyển giữa message hoặc file hiện là Added/Removed.
- CSV do Export ghi mở lại được ở đây nhưng không mang cờ error-state-indicator.
