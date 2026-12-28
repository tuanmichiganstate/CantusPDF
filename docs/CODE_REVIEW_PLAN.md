# Kế hoạch và kết quả rà soát Cantus PDF 0.19.0

Mốc đối chiếu là `af1987749a5a`, gồm 66 file Git theo dõi. Mục tiêu là đọc từng
dòng mã và cấu hình, kiểm tra tài liệu và tài nguyên theo nơi sử dụng, sau đó
loại bỏ phần thừa mà vẫn giữ được hành vi của app trên macOS và Windows.

## Tiến độ

- [x] Kiểm kê 18 file Python của app (3.976 dòng), 10 file test (1.605 dòng),
  8 script (287 dòng), 11 file cấu hình (181 dòng), 9 file tài liệu và báo cáo,
  7 file trong bộ mẫu và 3 tài nguyên biểu tượng.
- [x] Chạy bộ test trước khi dọn bằng môi trường `.venv-build` với
  `QT_QPA_PLATFORM=offscreen`. Kết quả 182 đạt, 5 cảnh báo deprecation từ SWIG.
- [x] Gỡ hai báo cáo của lần thử mẫu ban đầu khỏi cây làm việc và cập nhật
  [README](../README.md). Báo cáo dọn PDF dùng định dạng 0.1.0. Báo cáo Linux
  ghi 25 test. Cả hai chỉ được README tham chiếu và còn trong Git tại
  `4c521ccaa267`. Giữ báo cáo đóng gói Qt do quy trình phát hành tạo.
- [x] Chạy lại sau khi dọn. Cả 182 test đều đạt, vẫn có 5 cảnh báo SWIG.
- [x] Đọc đủ 6.049 dòng mã, test, script và cấu hình tại mốc đối chiếu. Đọc lại
  các thay đổi, đối chiếu tài liệu, năm PDF mẫu và ba tài nguyên biểu tượng.
- [x] Chạy 579 test trên macOS và 10 nhóm kiểm tra của bản đóng gói.
- [x] Thử hộp thoại mở và lưu macOS với đường dẫn tiếng Việt, phím tắt
  Command-O, Command-S, Esc và chọn nhiều PDF để mở Batch. Mở lại bản xuất,
  so sánh chữ, hình vẽ và hash của bản gốc. Kéo thả được thử bằng sự kiện Qt.
- [ ] Kiểm tra bộ cài trên Windows 11, máy Mac khác và thao tác kéo thả trực tiếp
  từ Finder hoặc Explorer.

## Nhật ký theo file

Các khoảng dòng dưới đây tính theo phiên bản ban đầu. Tên file Python của
app nằm trong `preview_cleaner/`, trừ `run_app.py` ở gốc. Cột cuối ghi test
đã đọc và số trường hợp đạt sau khi sửa. Một số hàng dùng chung bộ test.

| Phần đã đọc | Hành vi kiểm tra và quyết định | Bằng chứng |
|---|---|---|
| `core.py` 1–210 | Dùng chung bộ đọc có giới hạn cho PDF, ảnh và dự án, kể cả khi file tăng kích thước trong lúc đọc. Giữ xử lý mật khẩu, bộ đọc toán hạng và từ chối inline image. | `test_core.py` 1–177 |
| `core.py` 211–466 | Giữ kiểm tra chữ ký, hình học, nội dung, quyền in và ghi độc quyền. Dừng đọc các stream tiếp theo khi tổng vượt 4 MB, ghép các đoạn sửa một lần và dùng phiên bản từ gói. | `test_core.py` 178–325, tổng 55. `test_corpus.py` 1–47, 9 |
| `run_app.py` 1–12, `__init__.py` 1–2, `__main__.py` 1–63 | Giữ định tuyến giao diện, CLI, worker, chẩn đoán và mã thoát. | Test CLI, ba lần mở và đóng app |
| `jobs.py` 1–118, `worker.py` 1–44, `qt_common.py` 1–101 | Giữ mật khẩu qua stdin, giới hạn thời gian và hủy. Bỏ PDF đầu vào rỗng, bản sao yêu cầu dư và lệnh thumbnail không có bên gọi. Giải phóng callback sau khi xong. | `test_jobs.py` 1–127, 8 |
| `assembly.py` 1–125 | Giữ kiểm tra nguồn, giới hạn, phạm vi trang, mục lục và so sánh hình ảnh. Dùng chung hàm băm. | `test_assembly.py` 1–145 |
| `assembly.py` 126–237, `assembly_jobs.py` 1–67 | Kiểm tra kích thước thực, thiết bị và inode trước khi dọn. Dùng chung luồng dừng tiến trình với CleaningJob. Khôi phục đường dẫn đã xuất khi bản ghi cuối bị ghi dở. | `test_assembly.py` 146–252, tổng 73 |
| `music_library.py` 1–272 | Đối chiếu manifest, hash và tương thích v1/v2. Tái sử dụng bản sao còn nguyên, thay bản hỏng qua file tạm riêng và dùng chung cơ chế lưu an toàn. | `test_music_library.py` 1–142 |
| `music_library.py` 273–499 | Giữ ghi chú riêng tư ngoài PDF, kiểm tra ảnh, trang xoay, xuất và mở lại dự án. Báo lỗi khi ZIP hỏng, thiếu manifest hoặc JSON sai cú pháp. | `test_music_library.py` 143–191, tổng 60 |
| `pdf_layout.py` 1–151 | Giữ chuyển đổi tọa độ, liên kết mục lục, từ chối đánh số đè nội dung. Bỏ import thừa. | `test_pdf_layout.py` 1–241, 70 |
| `qt_app.py` 1–289, `qt_prepare.py` 1–548 | Giữ phím tắt tại cửa sổ chính. Dùng chung luồng mở file, từ chối cả lượt thả nếu có thư mục hoặc URL từ xa. Xóa liên kết bản lưu cũ khi đổi tài liệu hoặc tùy chọn. | `test_qt_prepare.py` 1–165, 72 |
| `ui_helpers.py` 1–51 | Giữ định dạng ngày và cảnh báo. Sửa nhãn số ít, số nhiều. Thay 5 test hàm nhập trang đã bỏ bằng 5 test trên ô chọn trang thật. | `test_ui_helpers.py` 1–22, 8 và test Prepare |
| `qt_tools.py` 1–271 | Join và Split chỉ gửi đường dẫn cùng hash. Join loại đường dẫn trùng trong cùng lượt chọn. Split chờ xử lý xong mới thay tài liệu, kể cả khi hủy giữa hai sự kiện của worker. | `test_qt_workspaces.py` 120–203 |
| `qt_music.py` 1–601 | Tách lịch sử Undo theo dự án, giữ bản nháp khi nhập lỗi và bảo toàn kích thước ghi chú khi đổi tên bài. Save As chọn tên có hậu tố khi trùng. | `test_qt_workspaces.py` 1–119 |
| `qt_music_dialogs.py` 1–331 | Giữ thứ tự nhóm trang, duy trì chọn tất cả sau khi xoay và cập nhật đúng dung lượng. Chỉ lưu bố cục và phê duyệt chất lượng sau khi chọn Apply. | `test_qt_workspaces.py` tổng 221 |
| `qt_diagnostics.py` 1–125 | Kiểm tra trực tiếp nút phê duyệt trên hộp thoại xem trước, sau đó áp dụng bố cục và xuất. | 10 nhóm đạt trong bản macOS đóng gói |

Đã gộp `FullPrepare` vào `PrepareWindow` và bỏ nhánh chọn file của cửa sổ
độc lập không còn nơi gọi. Hủy chọn file không thay tài liệu, chọn một file
mở Prepare và chọn nhiều file mở Batch. Nút Expand và nhấp đúp dùng cùng
trình xem. Chuyển trang trong trình xem không đổi trang ở tab Prepare.

Nếu mở cửa sổ phóng to trong khi xử lý, người dùng có thể chọn bản in
ngay khi kiểm tra xong. Khi bản in hết hiệu lực, cửa sổ chuyển về bản gốc
ở cùng trang. Ứng dụng đóng cửa sổ phóng to trước khi thay hoặc đóng tài
liệu để không đọc số trang cũ trên PDF ngắn hơn.

Fit width điều chỉnh theo trang và kích thước cửa sổ. Giữ vị trí cuộn khi
so sánh cùng một trang và đưa về đầu trang khi chuyển trang. Đặt lại vùng
hiển thị theo trang hiện tại để bỏ khoảng trống do trang lớn trước đó.
Đã thử 4 lượt mở cửa sổ phóng to offscreen với 64 lần chuyển giữa bản gốc
và bản in trên 4 cỡ trang. Cả 4 lần làm mới và thay bằng PDF một trang
đều không còn lỗi đọc trang hay cửa sổ chưa được giải phóng.
Đã kiểm tra thêm 40 lần căn chiều rộng với 5 kích thước cửa sổ cho từng
trang ở cả hai bản. Phóng to thủ công giữ nguyên tỷ lệ khi đổi kích thước.
Nút Fit đưa toàn bộ trang trở lại khung xem.

Thông tin PDF và báo cáo kiểm tra dùng chung hộp thoại văn bản chỉ đọc.
Trước khi sửa, sau hai lần mở rồi đóng, mỗi loại hộp thoại vẫn còn hai
đối tượng con trong cửa sổ chính. Đã mở và đóng 15 hộp thoại trên macOS
qua ba lượt, gồm bản gốc phóng to, bản in phóng to, báo cáo, thông tin PDF
và cảnh báo. Sau khi Qt xử lý yêu cầu xóa, không còn hộp thoại thừa.
Đã kiểm tra tham chiếu import trong 33 file Python bằng cây cú pháp.

Khi chuyển từ Prepare, Join hoặc Split sang không gian ghi chú, worker đối chiếu
hash của bản đã xem với dữ liệu đọc từ đĩa trước khi nhập. Các test thay thế
file bằng một PDF hợp lệ khác để kiểm tra cả đường dẫn bản gốc, bản đã lưu và
đường dẫn từ Split. Dự án hiện tại chỉ được thay sau khi nhập thành công.

Prepare chỉ lưu PDF hoặc báo cáo nếu kết quả đã kiểm tra vẫn là bản đang
xem sau khi chọn tên file. Không chuyển tài liệu sang Notes hoặc Collection
khi đang xử lý, khi hủy lưu hay khi bản xem trước đã thay đổi. Đóng cửa sổ
giải phóng tham chiếu tới dữ liệu PDF và kết quả. Nếu đã mở PDF khác, phản
hồi từ hộp thoại mở file hoặc nhập mật khẩu trước đó không thay tài liệu mới.

Nếu dự án đích đổi trong lúc chọn nơi lưu bản in, Prepare giữ bản PDF đã
lưu và dừng chuyển sang Notes hoặc Collection. Khi gửi lại, ứng dụng dùng
đúng bản đã lưu và kiểm tra mã băm trước khi nhập.

Đã mô phỏng 9 lần chạy lại tác vụ trên cùng đường dẫn ngay khi chọn tên
file. Các phản hồi cũ không ghi file và không chuyển tài liệu. Với hai lần
lưu hợp lệ dùng nhãn khác nhau, mã băm trong báo cáo khớp từng PDF nguồn
và đích. Với cả hai nhãn Preview và Draft, bản xuất qua CLI và giao diện
cho cùng hình ảnh từng trang, kết quả kiểm tra trang và thông báo về quyền
in. Chuyển trang vẫn cho phép lưu cùng kết quả đã kiểm tra. Dùng chung hộp
thoại lưu để thêm đuôi `.pdf` và `.json` nếu tên chưa có phần mở rộng.

Bỏ hai lệnh căn trang chạy trễ trong Prepare và PDF notes. Trước khi sửa,
chúng có thể ghi đè mức phóng to vừa chọn hoặc gọi vào khung xem mà Qt đã
xóa. Đã kiểm tra 48 lần căn trang với bốn cỡ PDF, ba kích thước cửa sổ và
các lần mở rộng rồi thu gọn vùng ghi chú. Nội dung vừa khung và không còn
lỗi gọi vào đối tượng đã xóa trong các phép thử này.

Khi thoát, ứng dụng kiểm tra lại những tab có chỉnh sửa mới trong lúc tab khác
đang lưu, kể cả tab đã chọn bỏ bản nháp. Esc và nút đóng đều hỏi trước khi
hủy tác vụ Join, Split hoặc Batch. Hủy Batch cũng dừng bộ hẹn giờ chuyển file
để lần chạy kế tiếp không khởi động hai tiến trình cho cùng một PDF.

Sau khi người dùng xác nhận đóng cửa sổ, ứng dụng kiểm tra lại tác vụ đang
chạy. Xác nhận cũ vẫn có hiệu lực khi Batch chuyển sang file kế tiếp trong
cùng lượt. Nếu đã bắt đầu lượt mới, ứng dụng giữ nguyên lượt đó.

Khi nhận thông báo tiến độ và kết quả trong cùng lần đọc, ứng dụng bỏ qua
phần còn lại nếu tác vụ vừa bị hủy hoặc thay thế. Lỗi khi xử lý kết quả
hay dọn file tạm của tác vụ trước cũng không hủy tác vụ mới. Khi lưu dự án,
ứng dụng cập nhật đường dẫn và trạng thái đã lưu trước khi báo rảnh.
Đã thử 12 lần hủy rồi chạy lại xen kẽ Join và Split. Join giữ các file đã
đọc xong trước lúc hủy, Split chỉ hiển thị file mới. Cả 24 tiến trình đã
thoát, 24 thư mục tạm đã được xóa và không còn bộ hẹn giờ đang chạy.

Batch giữ chỗ cho mọi đường dẫn nguồn, kể cả file bị xóa sau khi xếp hàng.
Đã thử tên chỉ khác chữ hoa và chữ thường, nhập sai mật khẩu, bỏ qua một
file, hủy giữa hai file và chạy lại. Phản hồi mật khẩu của lượt đã hủy
không khởi động lại tác vụ. Danh sách cập nhật từng dòng khi xử lý và giữ
dòng đang chọn. Cuối lượt, ứng dụng đếm số file đã lưu, bỏ qua và gặp lỗi.

Batch kiểm tra lại danh sách, tùy chọn và tác vụ đang chạy khi đóng hộp
thoại chọn thư mục và sau khi dừng bản xem trước. Thêm file, xóa hàng đợi
hoặc đổi tùy chọn trong lúc chờ đều dừng lượt xuất cũ. File vừa thả vẫn
nằm trong hàng đợi để kiểm tra.
Đã thử đóng cửa sổ, khởi động lượt khác và nhận phản hồi muộn từ hộp
thoại xác nhận đóng. Phản hồi cũ không hủy lượt mới. Đã mô phỏng 20 lần
nhận đường dẫn sau khi Qt hủy cửa sổ Batch. Không có tiến trình nào khởi
động hay file nào được ghi trong các lần này.

Đã thử đổi nhãn lúc Prepare cập nhật tiến độ và ẩn thanh tiến độ. Chỉ kết
quả ứng với nhãn mới được phép lưu. Khi hủy Batch rồi chạy lại trong cùng
lần đọc tiến độ, chỉ lượt mới ghi file. Khi hủy ngay lúc dòng đã lưu thay
đổi hoặc khi đã lên lịch xử lý file tiếp theo, Batch giữ đúng trạng thái
của bản đã lưu và dừng các file còn lại.
Đã chạy lại Batch 6 lần ngay trong lúc cập nhật dòng đầu tiên. Cả 18 bản
sao đều mở được và có đúng nội dung. Ba file gốc giữ nguyên từng byte.
Cả 18 tiến trình đã thoát và thư mục tạm tương ứng đã được xóa.

Prepare và Batch dùng chung quy tắc kiểm tra nhãn trước khi xử lý.
Tắt tùy chọn xóa chữ thì nội dung ô nhãn không được gửi tới tiến trình.
Đã chạy hai lượt với hai PDF trùng tên ở hai thư mục, một PDF hỏng và
một file bị xóa. Mỗi lượt lưu đúng hai bản và báo lỗi hai file còn lại.
Lượt chỉ bật quyền in vẫn chạy khi ô nhãn chứa 8.000 ký tự. Hai PDF vốn
đã in được giữ nguyên từng byte. Các file đã có và kết quả lượt đầu
không bị ghi đè.

Khi lưu bản in hoặc báo cáo, ứng dụng đối chiếu thiết bị và inode sau khi
đóng file và trước khi dọn bản ghi lỗi. Đã mô phỏng việc thay file đích
khi đóng và kiểm tra file thay thế vẫn còn. Vẫn có khoảng thời gian nhỏ
giữa lần kiểm tra cuối và thao tác xóa. Báo cáo từ giao diện cũng từ chối
ghi vào đường dẫn gốc nếu người dùng đã di chuyển PDF đi nơi khác.

Đã thử xóa và sửa dự án ngay sau khi ghi `publishing.json`. App kiểm tra
lại file đích trước `os.replace`, báo người dùng chọn Save As và dọn file tạm
khi phát hiện thay đổi. Vẫn có một khoảng thời gian nhỏ giữa lần kiểm tra
cuối và thao tác thay file nếu một ứng dụng khác cùng ghi vào đường dẫn đó.
Nếu đường dẫn dự án là liên kết tượng trưng, ứng dụng yêu cầu Save As để
giữ cả liên kết và file đích. Đã thử di chuyển dự án, thay đường dẫn bằng
liên kết đến file đã di chuyển và tạo liên kết trỏ về chính nó. Trong cả ba trường
hợp, bản sửa vẫn còn trong ứng dụng và mở lại được sau khi lưu sang tên mới.

Trước khi lưu dự án hoặc xuất PDF từ Join, Split và các tab nhạc, ứng dụng
đọc lại file tạm theo từng phần 1 MiB và so sánh với nội dung đã kiểm tra.
Ca thử thay ba byte cuối vẫn phát hiện khác biệt dù kích thước và thời gian
sửa không đổi. Ứng dụng kiểm tra lại thiết bị, inode, kích thước và thời
gian sửa tại đường dẫn đích sau khi ghi. Khi hủy, ứng dụng đối chiếu các
thuộc tính này với `publishing.json` trước khi báo file đang ghi đã lưu.

Thử riêng hàm `publish` với 100 MiB dữ liệu giả lập cho kết quả SHA-256
trùng đầu vào và không còn file tạm. Đỉnh cấp phát Python theo `tracemalloc`
là 1.058.650 byte trong lần gọi, không bao gồm dữ liệu đầu vào đã tạo sẵn.
Phép đo này chỉ áp dụng cho bước ghi và kiểm tra file.

Khi xuất PDF, chỉ xử lý ghi chú và thay đổi bố cục trên các trang được giữ.
Đã thử lưu, mở lại và khôi phục trang có ghi chú quá dài. Nội dung ghi chú
vẫn còn và ứng dụng báo lỗi tràn chữ khi đưa trang đó trở lại bản xuất.
Kiểm tra giới hạn 300 ghi chú trước khi sửa dự án và giữ ghi chú nằm trong
trang gốc khi kéo trên vùng cắt nhỏ hơn ghi chú.

PDF notes và Service collection xóa ảnh cũ và vùng nhận chuột khi chuyển
trang hoặc bài. Đã thử nhấp vào vị trí cũ khi ảnh mới chưa tải xong, sau đó
đặt ghi chú trên ảnh mới. Chỉ thao tác thứ hai tạo ghi chú. Kéo bằng nút
phải, thả ngoài trang, đổi trang hoặc nhấn Esc không làm di chuyển ghi chú.
Đã thử lưu dự án, xuất PDF, hủy mở và mở dự án bị thiếu khi đang tải
trang. Ứng dụng dựng lại trang đang chọn và giữ thông báo kết quả.
Trong mỗi tab, đã chuyển nhanh 24 lần trên tài liệu 25 trang xoay theo
bốn góc. Sau mỗi lần chuyển, thử nhấp khi trang đang tải. Sau đó đặt một
ghi chú trên trang cuối và xuất. Cả hai PDF đều chỉ có một ghi chú ở trang
25, các thư mục của 24 tác vụ đã được dọn và file gốc không đổi.

Đã xuất PDF sau khi đổi thứ tự trang, cắt lề và xoay. Khi nhập lại, các
ghi chú Cantus bị che một phần hoặc toàn bộ vẫn có thể chọn từ danh sách.
Đã lưu và mở lại dự án, so sánh hình ảnh trang, di chuyển ghi chú vào vùng
hiển thị và xóa ghi chú. Khi thử 16 tổ hợp góc xoay của trang gốc và phần
chỉnh sửa, ảnh từng trang đều khớp sau khi lưu, mở lại dự án và xuất lần
nữa. Cắt lề không làm cho ghi chú trở thành riêng tư.

Nếu dữ liệu Cantus hoặc cờ in của PDF đánh dấu ghi chú là riêng tư, ứng
dụng loại ghi chú đó khỏi bản xuất, kể cả khi ghi chú còn nằm trong bản
sao PDF của dự án cũ. Khi gộp bình luận vào trang, đã đối chiếu hình ảnh
ở 0°, 90°, 180° và 270°, gồm cả hai trang dùng chung biểu tượng bình luận.

Mỗi lần xem trước dùng một thư mục tạm riêng. Chỉ tạo PDF đối chiếu khi giảm
chất lượng ảnh. Đã kiểm tra việc dọn thư mục khi duyệt, hủy, đổi bố cục giữa
lúc dựng và đóng cửa sổ chính của phần xem trước trong lúc đang chuyển trang.
Khi đổi trang liên tiếp, xóa ảnh cũ ở cả hai khung và chỉ bật nút duyệt sau
khi tải đủ ảnh của trang được chọn. Đã tạm đổi tên PDF giảm chất lượng
trong lúc chuyển trang. Khung tương ứng để trống, nút duyệt bị khóa và
hoạt động lại sau khi khôi phục file rồi chuyển trang. Nếu người dùng
đồng ý dừng tác vụ nhưng hủy thoát ở bước hỏi lưu, ứng dụng dọn thư mục
xem trước và giữ các tùy chọn nháp.

Khi hộp thoại chọn đích xuất, sắp xếp trang hoặc bố cục đang mở, kiểm tra
lại phiên bản dự án trước khi ghi file hay áp dụng thay đổi. Hủy sắp xếp
trang giữ nguyên bản nháp mới. Không ghi nhận phê duyệt nếu chưa tải xong
trang hoặc nếu dự án hay tùy chọn bố cục khác bản đang xem.

Apply giữ nguyên dự án khi các tùy chọn cuối cùng giống lúc mở hộp thoại,
kể cả khi file không ghi các giá trị mặc định. Đã thử Apply 50 lần khi
không đổi tùy chọn, sau đó thêm bìa, lưu và mở lại dự án. Lề 18,125 pt
giữ nguyên trong cả `manifest.json` và dự án mở lại.
Với mô hình thử 100 bài và 10.000 ghi chú, bật tắt bìa 100 lần dùng chung
danh sách bài. Sau Apply, lịch sử Undo không tăng và dữ liệu manifest
1.105.897 byte giữ nguyên.

Đối chiếu hai bộ PDF tự tạo ở chất lượng gốc, 300 dpi và 150 dpi. Mỗi bản
xuất có 6 trang, gồm bìa và mục lục. Cả 36 trang khớp bản xem trước về
ảnh dựng ở tỷ lệ 1,5 lần, văn bản, nhãn trang và số liên kết. Với ảnh nguồn
2.760 × 3.600 pixel, ảnh đầu trong hai bản giảm chất lượng lần lượt còn
1.380 × 1.800 và 690 × 900 pixel. File nguồn giữ nguyên từng byte.

Kiểm thử cũ so dung lượng của hai lần tạo PDF độc lập. Khi chạy lặp, có
1 trong 50 lượt lệch 1 byte. Nay đối chiếu số byte được báo với từng file
xem trước thực tế, rồi so kích thước ảnh nhúng và hình ảnh trang đã dựng
với bản xuất độc lập. Cả 60 lượt sau khi sửa đều đạt. Thử báo sai 1 byte
và tráo hai khung xem trước đều bị phát hiện.

Trước khi sửa, khi đóng cửa sổ chính, tiến trình dựng ảnh có thể tiếp tục
sau khi thư mục dự án đã bị xóa. Hộp thoại đóng còn khiến tab khởi động
lại tiến trình. Đã dùng chung cách dừng và gỡ tiến trình khỏi danh sách
theo dõi. Thử trên giao diện macOS khi dựng ảnh thu nhỏ, vẽ vùng cắt, dựng
PDF xem trước và chuyển trang. Sau cả bốn lượt đều không còn hộp thoại,
tiến trình xử lý hoặc thư mục dự án tạm. PDF gốc giữ nguyên từng byte.

Các danh sách kéo thả dùng chung bộ lọc. Danh sách nhạc nhận thêm ảnh hoặc
một dự án riêng lẻ.

Mỗi lần nhập hoặc mở dự án có thư mục tạm riêng. Chỉ đưa bản sao đã kiểm tra
vào tab đích. Khi hủy, gặp lỗi hoặc đổi dự án, giữ những PDF còn được dự án
hoặc 30 bước Undo gần nhất sử dụng. Kiểm tra thiết bị và inode trước khi xóa
bản sao hết hạn. Đã thử nhập trùng, khôi phục bản sao bị ghi dở, hủy sau khi
tiến trình kết thúc, vượt giới hạn trang và xuất lại sau Undo.

Undo bỏ thay đổi chưa áp dụng trong biểu mẫu trước khi lùi lịch sử. Nếu bài
và ghi chú còn tồn tại, ứng dụng giữ nguyên bài, trang và ghi chú đang chọn.
Khi hết lịch sử, Undo không làm thay đổi trang hoặc nhãn trạng thái. Đã bỏ
bước ép trạng thái đã lưu trong kiểm tra đóng gói và dùng Undo để khôi phục
tùy chọn in của ghi chú.

Các thao tác đổi thứ tự, xóa bài và xóa ghi chú thay danh sách đã sửa để
không ghi đè dữ liệu dùng chung với bản đã lưu hoặc lịch sử. Đã đổi tên
dự án 35 lần, lưu ở lần thứ 8 rồi hoàn tác 30 bước. Chỉ phiên bản thứ 8
hiện trạng thái đã lưu. File dự án trên đĩa giữ nguyên từng byte.
Thử thêm 12 lượt sửa ghi chú xen kẽ 12 lần đổi thứ tự trong bộ gồm ba
bài dùng chung một PDF. Hoàn tác liên tiếp 24 bước vẫn giữ đúng mã bài,
mã ghi chú và trang đang xem. Bản xuất có 9 trang, chỉ trang 3 có ghi chú.

Khi mở `.pcset` từ tab khác, chỉ hỏi lưu thay đổi ở tab nhận dự án. Nếu chọn
lưu trước khi mở, đọc lại file trên đĩa để tránh nạp phiên bản cũ. Đã kiểm tra
cả ba lựa chọn Save, Discard và Cancel khi mở lại dự án đang sửa.

Khi chọn PDF, ảnh hoặc dự án, phản hồi đến sau lúc đóng ứng dụng không tạo
thư mục tạm mới. Nếu tab đích thay đổi trong lúc chọn hoặc đọc dự án, ứng
dụng bỏ kết quả cũ trước khi chuyển tab. Chỉnh sửa ở tab khác vẫn được giữ
và không cản việc mở. Đã thử hai chiều giữa Notes và Collection với tên file
tiếng Việt. Cả 8 kết quả cũ đều bị bỏ qua, hai lần mở lại thành công, file
gốc giữ nguyên từng byte và 10 thư mục tạm của tiến trình đều được dọn.

Nếu dự án thay đổi trong lúc hỏi lưu, chọn đích, ghi file hoặc nhập PDF,
ứng dụng giữ bản nháp mới và dừng thao tác thay dự án. Với cả PDF notes
và Service collection, các bản sao tạm của lượt nhập bị bỏ đều được dọn.

Khi hủy sau lúc ghi xong nhưng trước khi nhận kết quả, ứng dụng đối chiếu
thiết bị, inode, dung lượng và thời gian sửa file với bản ghi của tiến trình.
Nếu khớp và có đủ mã băm, lần lưu tiếp theo vẫn dùng đúng file. Thao tác
chờ sau khi lưu bị hủy. Đã thử cả lưu mới và ghi đè khi chưa có báo cáo cuối.
Nếu file bị thay, bản ghi bị mất hoặc mã băm bị cắt ngắn, Save As giữ nguyên
đường dẫn cũ và trạng thái chưa lưu.

Đã thử đóng cửa sổ khi đang lưu trên dự án có đường dẫn tiếng Việt. Cửa sổ
vẫn mở khi có chỉnh sửa mới hoặc khi hủy tác vụ lưu sau lúc ghi file. Sau
đó, thay một byte trong dự án trên đĩa và khôi phục thời gian sửa ban đầu.
Lần lưu kế tiếp phát hiện thay đổi, giữ nguyên file và yêu cầu Save As.
Khi Save As trùng tên và chỉ còn thông tin trong `publishing.json`, ứng dụng
nhận đúng bản có hậu tố `(2)`. Lưu tiếp và mở lại bản này cho thấy chỉnh sửa
mới nhất, còn file đầu tiên giữ nguyên từng byte.

Dung lượng `manifest.json` được tính theo đúng số byte UTF-8 trước khi nén.
Với mẫu gồm 3 bài dùng chung một PDF và 900 ghi chú có dấu, phép kiểm tra cũ
tính 4.989.415 byte do mã hóa ký tự thành chuỗi thoát. Bản ghi mới có
1.734.056 byte và mở lại đủ nội dung. Giới hạn vẫn là 2 MiB cho manifest
và 4 MiB cho yêu cầu xử lý dự án. Đổi bố cục hoặc di chuyển ghi chú vượt
giới hạn không làm thay đổi dự án hay lịch sử Undo.

Khi lưu, ứng dụng ghi chính dữ liệu PDF đã xác minh vào ZIP. Đã thử thay
file tạm giữa lúc kiểm tra và ghi. Khi mở, ứng dụng từ chối các trường JSON
trùng tên trước khi nhập PDF, kể cả trường `print` có hai giá trị trái ngược.

Join, Split và xuất bộ nhạc dùng chung cách chuyển dấu trang sang số trang
mới. Nếu bỏ trang chứa mục cha, các mục con cùng cấp vẫn ngang hàng dưới mục
tổ tiên gần nhất còn lại. Khi xuất bộ nhạc, kiểm tra trực tiếp các trang vừa
ghép rồi đóng từng tài liệu nguồn. Không còn tạo PDF trung gian cho từng bài.

Đã thử làm mất dấu trang, đổi đích giữa hai liên kết, xóa URL và tạo mục lục
trỏ sai trang. Kiểm tra cả vùng bấm và đích trang hoặc URL vì lỗi này có thể
không làm thay đổi hình ảnh. File thử có 160 liên kết nội bộ giữ đủ liên kết
khi cắt, đổi thứ tự và xoay lần lượt 0°, 90°, 180° và 270°. Không truy cập URL
trong quá trình kiểm tra.

Join và Split giữ tọa độ, mức phóng to và chế độ hiển thị của liên kết
nội bộ và dấu trang có đích xác định trực tiếp. Đã kiểm tra trên trang
cắt lề ở bốn góc xoay với mức phóng to 130%. Dấu trang mới cho từng file
trong Join mở ở đầu vùng hiển thị. Split bỏ liên kết đến trang ngoài phần
được tách.

Khi tách giữa một dãy nhãn, ứng dụng giữ kiểu đánh số và tính lại số bắt
đầu. Đã thử số La Mã, nhãn nhiều cấp, tiền tố tiếng Việt, dấu ngoặc và
hai loại dấu gạch chéo. Mở lại bản xuất để kiểm tra quy tắc đánh số và
đích liên kết trước khi ghi file. Đã thử làm mất nhãn và đổi vị trí dấu
trang, cả hai trường hợp đều bị chặn.

Join và Split bỏ bước tạo nhãn khi nguồn không có nhãn. Trước đây Join
ghép hai tài liệu bốn trang thành hai dãy cùng mang số 1–4. Khi ghép
chung với tài liệu có nhãn, trang không có nhãn lấy số theo vị trí đầu ra.
PDF notes và Service collection giữ nhãn theo từng trang được chọn, trừ
khi bật đánh số để in. Khi đó nhãn trong trình đọc PDF theo số in và
các trang trước dãy số dùng tiền tố `PDF `. Đã kiểm tra riêng hàm chuyển
nhãn với 1.956 cách chọn và sắp xếp từ sáu trang mẫu. Bản macOS đóng gói
đã lưu, mở lại và xuất dự án 7 và 10 trang ở cả hai chế độ đánh số.

Mục lục hiển thị số in nhưng liên kết vẫn trỏ đến đúng trang trong PDF.
Trước trang đầu tiên được đánh số, nhãn như `PDF 3` chỉ vị trí trong file.
Khi không đánh số, mục lục giữ nguyên số trang PDF. Đã kiểm tra 15 bài,
hai trang mục lục và các trang trắng xen kẽ. Bài cuối ở trang PDF 33,
in số 37. Đã đối chiếu 32 trang với bốn góc xoay, bốn vị trí đánh số và
hai chế độ giữ hoặc gộp chú thích.

PDF notes và Service collection dùng chung phần ghi và kiểm tra dấu trang
với Join và Split. Dấu trang mới cho phần và bài hát cùng liên kết mục lục mở
ở đầu vùng hiển thị. Dấu trang gốc có đích trực tiếp giữ vị trí, mức phóng to
và chế độ hiển thị. Đã kiểm tra hai lần dùng cùng một PDF với thứ tự trang
khác nhau trong một bộ, kể cả khi bỏ trang chứa mục cha. Đổi tọa độ, mức
phóng to hoặc chế độ hiển thị của dấu trang gốc đều bị phát hiện trước khi lưu.
Đã dùng tiến trình xử lý của bản macOS đóng gói để lưu, mở lại dự án trong
thư mục mới và xuất PDF. Bản thử PDF notes có 4 trang và 4 dấu trang.
Bản thử Service collection có 6 trang và 7 dấu trang. Đã đối chiếu vị trí
và mức phóng to 130% của điệp khúc cùng chế độ FitH của phiên khúc.

Thiếu số trang, sai nhãn mục lục hoặc sai điểm đến sẽ chặn
xuất file. Hộp thoại bố cục báo lỗi nếu trang bắt đầu đánh số vượt quá
tổng số trang. Không đặt số đè lên nội dung hoặc vùng bấm của liên kết.

Trong Organize, các nút di chuyển giữ lựa chọn theo trang gốc khi đi qua
ranh giới nhóm 12 trang. Đổi nhóm bằng nút điều hướng sẽ bỏ lựa chọn khi
thực sự chuyển nhóm. Đã xuất và mở lại PDF sau khi đổi chỗ trang 12 và 13,
xoay trang 12 và loại trang 1. Undo khôi phục đúng dự án trước khi sửa.

Giữ hình thu nhỏ của nhóm đang xem theo trang và góc xoay. Khi đã tải xong
12 hình, đổi thứ tự trong nhóm không yêu cầu dựng lại hình nào. Xoay một
trang chỉ yêu cầu dựng lại một hình. Khi cắt trang sớm, ứng dụng tải tiếp
những hình còn thiếu. Trong lúc phát hiện lề, có thể hủy hoặc hoàn nguyên
bản nháp. Chỉ áp dụng thay đổi sau khi xử lý xong và kiểm tra dự án hợp lệ.
Các cách cắt trang dùng chung ngưỡng giữ lại tối thiểu 5% mỗi chiều.

Trong Service collection, đổi tên rồi chọn bài khác sẽ cập nhật đồng thời
dòng được chọn, bảng chỉnh sửa và bài cần xóa. Undo sau khi đổi thứ tự vẫn
giữ bài đang chọn. Nếu ghi chú chưa hợp lệ, giữ bản nháp để sửa. Join giữ
file đang chọn khi thêm PDF. Cả hai công cụ đều khôi phục danh sách nếu
thứ tự mới thiếu hoặc trùng dòng. Đã mô phỏng việc chuyển bài thứ hai
xuống cuối trong Qt, xuất và mở lại cả hai PDF để đối chiếu từng trang.

Chỉ nhận file từ bên ngoài khi nguồn cho phép sao chép. Join, Batch và
Service collection gộp các lượt thả đang chờ theo đúng thứ tự. Split và
PDF notes chỉ nhận một file mỗi lần. Không ghép dự án `.pcset` với tài liệu
khác. Khi công cụ đang nhập hoặc xuất, tạm khóa thao tác thêm file. Đóng
cửa sổ hoặc xóa danh sách Batch sẽ hủy lượt thả còn chờ. Các ca này dùng
sự kiện Qt, chưa kéo thả trực tiếp từ Finder.

Join và Split giữ danh sách và dòng đang chọn nếu hủy chuyển sang PDF notes
hoặc nếu nguồn đã thay đổi. Chỉ tự đóng công cụ sau khi nhập thành công và
người dùng vẫn đang chọn cùng tài liệu trong cùng danh sách, với cùng tùy
chọn tách trang. Khi chọn nơi xuất, nếu đổi thứ tự, xóa PDF hoặc sửa cách
tách, ứng dụng dừng để người dùng kiểm tra lại trước khi xuất.

Join, Split và Batch bỏ qua phản hồi chọn file khi cửa sổ đã đóng hoặc
danh sách đã đổi. Khi lượt xuất mới đã xong, hộp thoại cũ không ghi thêm
bản sao dù các file đầu vào vẫn như cũ. Join và Split chờ xử lý lượt thả
đã nhận trước khi cho phép xuất hoặc chuyển sang Notes.

Đã thả PDF có tên tiếng Việt rồi yêu cầu xuất ngay bằng sự kiện Qt. Thư
mục đích vẫn trống cho đến khi xuất lại. Mở lại ba file kết quả để đối
chiếu văn bản và thứ tự của 8 trang ghép và 2 trang tách. Cả bốn PDF
nguồn giữ nguyên từng byte, sáu tiến trình đều thoát và dọn thư mục tạm.

Split giữ kế hoạch trước đó nếu PDF thay thế bị lỗi. Giá trị số trang mỗi
file và khoảng trang tùy chọn được nhớ riêng. Bỏ trường metadata trong kết
quả kiểm tra đầu vào gửi về Qt. Khi xuất, tiến trình vẫn đọc metadata của
PDF đã xác minh. Đã tách một PDF 300 trang thành 300 file và kiểm tra thứ tự,
văn bản, tiêu đề, tác giả, chủ đề và đường dẫn thực tế của từng file. Bản gốc
và file trùng tên giữ nguyên. Ở lượt khác, hủy giữa chừng giữ đủ 20 file đã
ghi và không còn file tạm trong thư mục đích.
Đã thử thêm PDF có trường chủ đề tiếng Việt dài 90.000 ký tự. Bản tách
giữ nguyên tiêu đề, tác giả và toàn bộ nội dung trường chủ đề.

Trước khi sửa, đặt 300 đường dẫn vào nhãn trạng thái khiến Qt yêu cầu cửa
sổ cao tối thiểu 4.756 px khi thử offscreen. Nay nút Saved files mở danh
sách chỉ đọc có thanh cuộn. Với đủ 300 kết quả, chiều cao tối thiểu trước
và sau khi xuất đều là 556 px. Cửa sổ thực tế cao 660 px.

Khi xuất gặp lỗi, thanh trạng thái hiển thị số file đã ghi. Nút Saved files
vẫn mở được nếu chỉ có một file. Thử dừng đột ngột tiến trình tách PDF sau
khi ghi 25 file. Danh sách khớp cả 25 file trên đĩa và nội dung từng trang
đều đúng. Thử lại với trang 300 thành công, không còn đường dẫn cũ trong
kết quả mới. Không còn file tạm và PDF gốc giữ nguyên từng byte.

Thử các nút chọn file bằng cách mô phỏng kết quả của hộp thoại Qt. Ghép
các trang 3, 1, 7, 12, 6, 2 theo thứ tự đó. Tách theo `6; 1–2` cho hai file
chứa trang 2 và cặp 3, 1. Chuyển lại chế độ hai trang mỗi file cho đúng
ba cặp 3–1, 7–12 và 6–2.
Đã chạy trực tiếp tiến trình xử lý trong bản macOS đóng gói để tách
`300; 3–5; 1` hai lần vào cùng thư mục. Cả 6 file giữ đúng nội dung,
thứ tự và tác giả. Lượt thứ hai dùng tên có hậu tố `(2)`.

## Đóng gói và tài liệu

- `scripts/build_macos.sh` 1–22, `notarize_macos.sh` 1–31, `CantusPDF.spec`
  1–22. Kiểm tra cú pháp Bash, đóng gói riêng bằng PyInstaller, xác minh
  chữ ký ad-hoc. Không gửi bản dựng lên dịch vụ công chứng.
- `scripts/build_windows.ps1` 1–46, `CantusPDFWindows.spec` 1–18,
  `packaging/windows.iss` 1–38 và `.github/workflows/windows.yml` 1–47.
  Đối chiếu đường dẫn, worker, cài đặt và gỡ cài đặt qua mã nguồn.
- `scripts/build_icon.py` 1–22 và `build_windows_icon.py` 1–28. Dựng lại từ
  `assets/icon.svg` trong thư mục riêng. PNG và ICNS có SHA-256 trùng bản
  trong repo. ICO có đủ 6 kích thước.
- `scripts/generate_fixtures.py` 1–59. Đối chiếu README, manifest và SHA-256
  của năm file trong `tests/fixtures/`. Giữ `malformed.pdf` để thử nhánh lỗi.
- `scripts/record_release.py` 1–50, `record_windows_release.py` 1–29 và
  `tests/test_release_record.py` 1–32, 3 test đạt. Giữ
  [báo cáo cũ](qt-release-validation.json) vì hash vẫn khớp ZIP trong `dist/`.
- Giữ năm file `requirements*.txt` cho runtime, test, tạo mẫu và hai nền tảng.
  Kiểm tra phụ thuộc trong `.venv-build` đạt. Giữ `.gitignore` và
  `.gitattributes` để tách file sinh tự động và bảo toàn PDF nhị phân.
- Sửa README, QT_DESKTOP và CODING_AGENT_HANDOFF theo hành vi hiện tại.
  Giữ UI_DESIGN và hai hướng dẫn phát hành. Mức tối thiểu trong cấu hình
  macOS là 14.0. Chưa xác nhận app chạy trên macOS 14.

## Kết quả ngày 29/12/2026

- Có 65 file sau khi bỏ 2 báo cáo và thêm nhật ký này. Đã đối chiếu SHA-256
  của cả 65 file, không có file trùng nội dung hoặc rỗng. Mã app có 5.552 dòng,
  test có 5.882 dòng. Script và cấu hình vẫn có tổng cộng 468 dòng.
- Trên macOS 27.2.1 arm64, Python 3.12.16 và Qt 6.12, 579 test đạt, 0 lỗi,
  0 bỏ qua. Tăng 397 trường hợp so với mốc 182. Năm cảnh báo SWIG vẫn còn.
  Có thể tái hiện cảnh báo bằng cách chỉ nhập PyMuPDF 1.28.2.
- Bản đóng gói thử qua kiểm tra chữ ký ad-hoc và đạt 10/10 nhóm ở cả hai
  chế độ. Lần chạy cuối ghi nhận một thông báo `getApplicationProperty`
  trên giao diện macOS và không có thông báo này khi chạy offscreen.
  Có thể tái hiện thông báo bằng cửa sổ Qt và hộp thoại phóng to trên
  macOS mà không nạp mã Cantus PDF. Chưa xác định nguyên nhân cụ thể.
  Giữ nguyên bản trong `dist/`.
- Giới hạn 4 MB áp dụng khi cộng các stream đã giải nén. Thư viện vẫn có thể
  cấp phát toàn bộ một stream trước khi app kiểm tra kích thước.
