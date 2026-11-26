# Hướng dẫn sử dụng

Cửa sổ chính là Log Viewer. Menu **File** gom mọi thao tác với log đang mở, **Công cụ** mở
So sánh DBC trong cửa sổ riêng, còn **Cài đặt → Cài đặt…** gồm ngôn ngữ, chủ đề (theo Windows,
Sáng hoặc Tối), độ dày đường đồ thị, độ dày cursor và đường dẫn MATLAB.

## Log Viewer

1. Chọn **File → Mở log…** (Ctrl+O) hoặc kéo thả file `.blf`, `.asc`, `.mf4`, `.trc` (PEAK), `.log` (candump) hoặc `.csv` vào cửa sổ. Có thể chọn hoặc kéo thả nhiều file một lần; mỗi file đọc lần lượt ở luồng nền, **Hủy** dừng cả hàng đợi. **File → Log gần đây** mở lại tám log gần nhất, **Nạp lại** (F5) đọc lại log hiện tại.
2. Log mở thêm chứ không thay thế: tab **Danh sách log** cạnh Trace liệt kê mọi log đang mở như một nguồn của measurement, gồm **Bật**, thời điểm bắt đầu và kết thúc, **Offset**, **Channel Mapping**, số frame, channel và đường dẫn. Tích **Bật** để gộp log vào Trace và đồ thị (xem *Nhiều log trong một measurement*); nhấp đúp một dòng hoặc chọn **Chỉ bật log này** để xem riêng log đó. Menu chuột phải còn có **Bật tất cả**, **Tắt**, **Export…**, **Tải lại**, **Channel…** và **Đóng** (chọn được nhiều dòng). Mỗi log giữ toàn bộ frame trong RAM và gộp log tạo thêm một bảng nữa nên hãy đóng bớt log không dùng.
   Log chỉ nạp các channel có DBC (nạp tất cả khi có DBC gán cho mọi channel); **Channel…** chọn channel khác, thanh trạng thái ghi rõ channel đã nạp.
3. Danh sách signal giữ nguyên khi đổi log. Signal không có trong log hiện tại hiện màu xám, tooltip ghi *không có trong log này*, và không được vẽ.
4. Chọn **File → File DBC…** để thêm database và gán cho **Mọi channel** hoặc một channel CAN. DBC gán theo channel được ưu tiên; kéo thả file `.dbc` sẽ thêm cho mọi channel.
5. Trace liệt kê từng frame: thời gian, channel, ID (ID extended kết thúc bằng `x` như CANoe), tên message, hướng, loại, DLC và dữ liệu. Error frame hiển thị màu đỏ.
6. **Mở rộng một frame** (bấm mũi tên, nhấp đúp hoặc phím →) để xem signal đã decode ngay dưới frame đó: tên signal ở cột **Name**, giá trị vật lý hoặc text theo value table ở cột **Data**. Frame không có message trong DBC thì không mở rộng được. Nút **+** và **−** ở cuối thanh lọc, hoặc menu chuột phải, mở hết và thu hết; quá 100.000 dòng sẽ hỏi trước vì mỗi dòng mở ra đều phải decode.
7. Menu **Hiển thị** bật lại những phần không có trong màn hình mặc định: **Danh sách signal**, **Thống kê** và **Thông tin log**. Nhấp chuột phải vào trace để mở một panel thành cửa sổ riêng, vẽ mọi signal của message, hoặc đưa cursor tới frame đang chọn. Kéo panel trở lại cửa sổ để dock; bố cục được nhớ cho lần sau.
8. **Thanh lọc** nằm trong panel Trace. Ô lọc nhận ID, khoảng ID và một phần tên, ví dụ `100, 200-2FF, 18FF00x, Engine`; nhấn Enter để áp dụng. **Channel**, **Hướng** và **Error frame** thu hẹp thêm. **Tìm** nhảy tới frame khớp kế tiếp hoặc trước đó.
9. **Chế độ** chọn cách trace liệt kê frame. **Vị trí cố định** (mặc định) có một dòng cho mỗi channel và ID, hiện frame mới nhất tại hoặc trước cursor 1, giống trace vị trí cố định của CANoe; kéo cursor sẽ cập nhật các dòng và giữ nguyên dòng đang mở rộng, message chưa xuất hiện hiện màu xám. **Theo thời gian** liệt kê mọi frame theo thứ tự thời gian: kéo cursor 1 sẽ chọn frame tại đó, chọn một frame sẽ đưa cursor 1 tới nó. Đổi bộ lọc hoặc chế độ sẽ thu gọn các dòng đang mở rộng. **Đặt cursor tại đây** trong menu của dòng đưa cursor 1 tới frame đó. **Thời gian → Tuyệt đối** hiện giờ thực khi log có mốc bắt đầu.
10. **Thống kê** liệt kê số lượng và chu kỳ theo message. **Thông tin log** hiện file, thời điểm bắt đầu, DBC, log của lần export gần nhất và những đối tượng reader bỏ qua, ví dụ marker BLF hoặc frame LIN.

### Đồ thị

Mở **Hiển thị → Danh sách signal**: đây là cửa sổ riêng, có ô tìm kiếm và bộ lọc
**Channel**, **Message**. Nhấp đúp một signal, kéo thả cả nhóm đã chọn vào đồ thị, hoặc bấm
**Thêm vào đồ thị**. Mỗi signal có một plot riêng trên cùng trục thời gian và giữ giá trị
cho tới frame kế tiếp.

Bảng bên trái đồ thị là danh sách đang vẽ. Mỗi dòng hiện tên signal theo màu đường vẽ, cột
**Value** là giá trị tại cursor 1 — hiện tên trong value table nếu signal có — cột **y** là
giá trị số thô tương ứng, cột **Value2** là giá trị tại cursor 2, cùng **Min**, **Max** và
**Chênh lệch** — tính trên khoảng giữa hai cursor khi đang đo, còn lại tính trên khoảng thời
gian đang hiển thị. Các dòng được tô nền xen kẽ cho dễ đọc. Bỏ tick một dòng để giữ signal
trong danh sách mà không vẽ; cột Value2 và Chênh lệch chỉ hiện khi bật cursor thứ hai, các
cột khác ẩn/hiện qua menu chuột phải trên header.

Hàng tên nhóm được tô nền cả dòng nên dễ phân biệt với signal.

Chuột phải vào danh sách có **Thêm signal…**, **Nhóm mới**, **Đổi tên**, **Xóa**,
**Chuyển sang nhóm**, **Mở hết/Thu hết** và **Chế độ vẽ theo lựa chọn**. Khi bật chế độ này,
các dòng đang chọn chính là các plot đang vẽ: mọi checkbox được tick và không còn tác dụng,
nên hai cách chọn plot không chồng chéo nhau. Tắt chế độ thì quyền quyết định trả lại cho
checkbox, lúc đó tất cả đang bật. Kéo thả để sắp xếp hoặc chuyển nhóm, nhấn Delete để gỡ. Đồ thị vẽ
tối đa 16 plot cùng lúc; danh sách thì không giới hạn.

Đồ thị có toolbar riêng:

| Nút | Tác dụng |
|---|---|
| **Vừa khung** / **Vừa trục X** / **Vừa trục Y** | Vừa cả hai trục, chỉ trục thời gian, hoặc chỉ các plot. Vừa khung hiện toàn bộ log, hoặc tối đa 1000 s quanh khung nhìn |
| **Phóng to / Thu nhỏ** | Co giãn trục thời gian quanh cursor 1 |
| **Cursor 1 / Cursor 2** | Hiện cursor chính và cursor đo; bật cursor nào thì cursor đó nhảy về giữa khung nhìn. **Ctrl+.** chỉ hiện cursor 1, **Ctrl+,** hiện cả hai; bấm lại phím đó để ẩn |
| **◀ / ▶** | Đưa cursor 1 tới lần đổi giá trị trước hoặc sau của signal đang chọn |
| **Hiện điểm sample** | Đánh dấu từng sample bằng một chấm, khi mức zoom đủ thưa |
| **Bỏ plot / Xóa đồ thị** | Gỡ plot đang chọn, hoặc gỡ tất cả |
| **Ảnh ▾** | Lưu đồ thị thành file PNG, hoặc chép vào clipboard |

Log mở ở 50 s cuối với cursor 1 nằm trên frame cuối; thanh cuộn dưới đồ thị di chuyển dọc
log, và thu nhỏ dừng ở 1000 s (**Cài đặt → Đồ thị** đổi cả hai). Thêm, bớt hoặc bỏ tích
signal không làm các plot khác, mức zoom hay cursor thay đổi; mọi signal trong danh sách được
decode ở nền, dù có tích hay không.

Tên signal nằm ở góc trên-trái của từng plot, theo màu đường vẽ; trục trái chỉ có số, tooltip
của trục hiện tên đầy đủ và đơn vị. Rê chuột lên plot để xem signal, thời điểm dưới chuột và giá
trị đang giữ tại đó (signal có value table hiện thêm số đứng sau tên). **Đi tới thời điểm…**
(**Ctrl+G**, menu View) đặt cursor 1 tại thời điểm bạn nhập và canh giữa đồ thị quanh đó: giây
tính từ frame đầu (`12.5`), giờ trong ngày (`12:34:56.789`, giống cách trace hiện thời gian
Absolute) hoặc ngày giờ (`2024-05-01 12:34:56.789`); hai dạng sau cần log có thời điểm bắt đầu.
Di chuyển cursor 1 sẽ cập nhật trace. Kéo cursor thì
cursor bám vào sample gần nhất của plot đang kéo; giữ **Shift** để đặt tự do. Phím **←** /
**→** đưa cursor 1 qua từng sample của signal đang chọn. Đoạn đường nét đứt nghĩa là mất
sample: giá trị bị giữ lâu hơn 1,5 chu kỳ gửi (cycle time trong DBC, hoặc chu kỳ đo được);
signal gửi theo sự kiện không bao giờ vẽ nét đứt. Đoạn mất sample ngắn hơn vài pixel chỉ hiện khi
phóng to. Khi bật
**Cursor 2**, bảng readout hiện giá trị tại hai cursor và chênh lệch. Cuối toolbar hiện t1 của
cursor 1, thêm t2 và Δt khi cursor 2 bật.

### Workspace

**Workspace → Lưu workspace…** lưu log, DBC đã gán, thiết lập trace, signal đang vẽ và
cursor vào file `.cantoolbox.json`; **Mở workspace…** (hoặc kéo thả file vào cửa sổ) khôi
phục lại tất cả. Đường dẫn lưu tương đối so với file workspace nên có thể di chuyển hoặc
chia sẻ cả thư mục dự án.

### Nhiều log trong một measurement

Mọi log đang mở là nguồn của một **measurement**, như Offline Mode của CANoe. Các nguồn được tích
(**Bật**) được gộp thành một Trace, đồ thị, bảng thống kê và Export; chỉ tích một nguồn thì không khác
gì mở riêng log đó. **Measurement → Thêm log…** mở log và tích chúng cùng các log đã bật.

- **Chế độ gộp:** *Gộp theo ngày giờ* (mặc định) đặt mỗi log đúng thời điểm bắt đầu của nó nên khoảng
  trống giữa hai file vẫn là khoảng trống trên đồ thị. *Gộp chỉ theo time stamp* cho mọi log bắt đầu
  từ 0 và chồng các lần chạy lên nhau. Log không có thời điểm bắt đầu tuyệt đối (candump hoặc CSV
  không có ngày) không đặt theo ngày được: nó được đánh dấu ở tab Logs, bị bỏ khỏi phần gộp và báo
  trong **Log Info**; hãy chọn *Time Stamp Only* hoặc đặt **Offset** cho nó.
- **Offset:** nhấp đúp ô **Offset** và gõ số giây (`1.5`, `-0.25`) để dịch một log.
- **Đè thời gian:** hai log đang bật có frame của cùng một channel (sau channel mapping) trong cùng
  một khoảng thời gian được đánh dấu ở tab Logs, ở tooltip và thanh trạng thái, kèm channel và khoảng
  thời gian. Không chặn gì cả. Khác channel cùng lúc là bình thường. Cảnh báo so sánh frame đầu và
  cuối của mỗi log nên cũng báo cả khi hai log xen kẽ mà không bao giờ trùng một thời điểm.
- **Giữ nguyên:** tích hoặc bỏ tích, đổi offset, channel mapping hay chế độ gộp sẽ dựng lại view đã gộp
  ở luồng nền, còn danh sách signal, cursor và zoom giữ nguyên. **Chỉ bật log này** là chuyển log, không
  phải đổi cài đặt: log mở lại như lúc bạn rời nó.
- **Source:** nhấp chuột phải vào tiêu đề Trace và tích **Source** để xem mỗi frame đến từ file nào.
  Khi gộp từ hai log trở lên, thanh lọc còn có danh sách **Source** để chỉ xem một log.
- **Thêm thư mục…** (menu Measurement, hoặc kéo thả thư mục vào cửa sổ) thêm mọi log trong thư mục,
  tùy chọn kèm thư mục con, xếp theo thời điểm bắt đầu. Công cụ đếm file và cảnh báo trước khi đọc
  nhiều dữ liệu (hơn 20 file hoặc 1 GB). File không đọc được được liệt kê trong **Log Info**; các file
  còn lại vẫn được thêm.
- **Bộ nhớ:** gộp tạo một bảng nữa bằng tổng các log đang bật, ngoài chính các log.
- Workspace lưu log nào đang bật, offset, các bộ mapping và chế độ gộp.

### Channel mapping

**Measurement → Channel Mapping…** giữ các bộ cặp channel có tên (CAN 1 hiện thành CAN 3), như
Offline Mode của CANoe. Tạo bộ bằng **Mới**, thêm dòng hoặc gõ `1=3, 2=4` rồi bấm **Áp dụng**,
sau đó **Save**. Channel không có trong bộ giữ nguyên số.

Chọn bộ cho từng log ở cột **Channel Mapping** của tab Logs. Log được đổi số ngay sau khi đọc, nên
trace, đồ thị, thống kê, phạm vi channel của DBC và Export đều dùng số mới: DBC gán cho CAN 3 sẽ
decode các frame ghi ở CAN 1. **Channel…** liệt kê channel như đang hiện và cho biết nơi chúng được
ghi (`CAN 3 (ghi ở 1)`); log có frame của hai channel dồn vào cùng một số sẽ được báo trong **Log
Info**. Thanh trạng thái hiện *Channel mapping đang bật* khi log đang bật dùng bộ có đổi channel.
Xóa bộ đang dùng thì các log hiện lại như đã ghi; đổi tên thì log theo tên mới. Workspace lưu các bộ.

## Export

**Export…** làm việc trên log đang mở và ghi mọi định dạng đã chọn từ cùng một lát cắt.

1. **Khoảng:** toàn bộ log, đoạn giữa hai cursor của đồ thị, hoặc nhập từ/đến theo giây. Tích **Chỉ các frame đang hiện trong trace** để áp dụng bộ lọc hiện tại. **Channel mapping** đánh số lại channel đang hiện bằng một bộ của **Measurement → Channel Mapping…**, **Mốc thời gian** giữ nguyên hoặc bắt đầu lại từ 0.
2. **Định dạng output:** BLF, ASC, MF4, CSV, **MAT frames**, **MAT signals**, **Simulink Dataset**. Hai định dạng signal cần định nghĩa: DBC đã gán trong Log Viewer, file config mapping, Excel template, hoặc kết hợp.
3. **Định nghĩa signal:** **Config mapping** (`.yaml`, `.yml`, `.json` hoặc `.txt`) và **Excel template** tùy chọn. **Lưu Excel template…** tạo workbook rỗng đúng cột; **Lưu config nâng cấp…** ghi lại file cũ theo schema hiện tại.
4. **Output:** chọn thư mục và một tên file, ghi đúng như bạn gõ. Mỗi định dạng tự thêm phần mở rộng. MAT frames, MAT signals và Dataset đều ghi thành `<tên>.mat`, nên tích nhiều hơn một trong số đó thì chỉ còn file ghi sau cùng.

| Input | File kết quả |
|---|---|
| Không có định nghĩa | `<tên>.mat` với struct `Frames`, cùng các định dạng frame đã tích |
| Chỉ có DBC | `<tên>.mat`: mỗi message một nhóm, signal nằm bên trong |
| Config mapping hoặc Excel template | `<tên>.mat`, hoặc `<tên>_input.mat` và `<tên>_output.mat` khi khai báo cả hai chiều |

Bản cắt BLF giữ frame CAN và CAN FD, error frame, channel, hướng và thời gian nanosecond.
Marker, comment và đối tượng không phải CAN không được chép sang; **Thông tin log** liệt kê
chúng. ASC giữ mốc bắt đầu tới millisecond và không ghi ID hay data cho error frame.
Signal giữ timestamp CAN tính từ frame đầu tiên, không resample. Kiểu số nguyên làm tròn và
bão hòa như MATLAB; file trùng tên sẽ bị ghi đè.

### File mapping

Một schema duy nhất, viết bằng YAML, JSON hoặc TXT. Mỗi element khai báo datatype và tùy chọn
CAN signal nguồn, `status_mapping` (áp dụng trước), `formula` (áp dụng sau) hoặc `value` là
hằng số không decode từ CAN.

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

Excel dùng template cố định: sheet **Inputs** và **Outputs**, header ở dòng 1, các cột
`Interface | Data Element | CAN Signal | Datatype | Formula | Status Mapping | Enabled`.
Khi config và template mô tả cùng một element thì config được ưu tiên. `excel_skip_keywords`
bỏ các dòng template chứa từ khóa. Nếu không chọn config, tool dùng `signal_mapping.yaml`
(hoặc `.json`, `.txt`) đặt cạnh ứng dụng. File viết cho bản 1.0 vẫn đọc được; xem
[hướng dẫn chuyển đổi](https://github.com/longvo92/can-toolbox/blob/main/docs/migration-2.0.md).

## So sánh DBC

1. **Công cụ → So sánh DBC…**, chọn chế độ **File** hoặc **Folder**, rồi chọn hai baseline OLD và NEW cùng loại.
2. Mở **Cài đặt → Cài đặt…** để chọn **Ngôn ngữ GUI** và **Ngôn ngữ report**. Report mặc định theo GUI.
3. Để trống đường dẫn report để lưu cạnh NEW với tên `compared_<old>_vs_<new>.xlsx`, hoặc chọn đường dẫn `.xlsx` riêng.
4. Trong chế độ Folder, dùng **Ghép cặp DBC thủ công…** khi cần chọn cặp cụ thể hoặc đánh dấu file OLD đã xóa. Dùng **Ghép cặp ECU…** để ghép các node đã đổi tên; report giữ tên node gốc.
5. Bật **ECU focus** để quét node trong hai baseline, rồi chọn node cần xem. Dùng **Chọn ECU…** để sửa danh sách. Đổi input hoặc cặp ECU sẽ xóa lựa chọn focus.
6. Report gồm tất cả loại thay đổi trong phạm vi ECU hiện tại. Bật **Gồm mục không đổi** để xuất thêm message và signal không đổi.
7. Chọn **Chạy so sánh** rồi **Mở report**.

### ECU focus và report

- Tool xét route ở cả OLD và NEW để thấy cả trường hợp ECU có thêm hoặc mất Tx/Rx. Với Tx, focus gồm mọi signal do ECU phát. Với Rx, focus chỉ gồm từng signal ECU nhận, cùng các thay đổi cấp message liên quan.
- Chọn một đầu của cặp ECU đã đổi tên sẽ gồm đầu tương ứng ở baseline còn lại. Node cùng tên được áp dụng trên mọi DBC đã chọn.
- Sheet **Tổng quan** ghi đường dẫn baseline, danh sách node focus, tổng thay đổi, coverage và lỗi đọc DBC. Trong chế độ focus, **Tổng quan DBC** chỉ liệt kê các cặp file có dòng detail được xuất; số message/signal tại đó vẫn tính trên toàn DBC.
- **Chưa đầy đủ** nghĩa là có file không đọc được. Kiểm tra lỗi trong sheet **Tổng quan** hoặc log. So sánh trực tiếp hai file sẽ dừng nếu một file lỗi.
- Lọc sheet chi tiết theo loại thay đổi, CAN ID hoặc ECU Tx/Rx. **Thuộc tính thay đổi** hiển thị giá trị cũ và mới, ví dụ `Start Bit: 56->57`. Đóng file Excel trước khi xuất lại cùng đường dẫn.

### Ghép cặp

`classic-v067` ghép trước các DBC cùng đường dẫn, sau đó tìm file đã đổi tên. Trong cặp file,
message ghép theo frame key, rồi theo tên, rồi theo điểm rename. Trong cặp message, signal ghép
theo tên rồi theo điểm rename. Ngưỡng điểm: 0.55 cho DBC, 0.60 cho message, 0.65 cho signal và
0.55 cho signal dạng event. Mục không ghép được thành Thêm mới/Đã xóa. Mức tin cậy
**Cao/Trung bình/Thấp** là ước lượng; khi có nhiều ứng viên, mức tin cậy giảm. Message chuyển
giữa các DBC hoặc signal chuyển giữa các message hiện thành Thêm mới/Đã xóa.
