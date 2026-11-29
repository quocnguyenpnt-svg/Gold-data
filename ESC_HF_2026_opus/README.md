# Gold standard (Opus) · 2026 ESC Guidelines — Heart Failure

Bộ tham chiếu cho `ESC HF 2026.pdf` (112 trang, bản số, EHJ 2026;47:5346–5457, SHA-256 `a43de166…ac6038`). Claude Opus lập bộ này chỉ từ PDF gốc: lớp chữ, nét vẽ vector (ô màu Class/Level, khung đỏ của hình), bookmark và ảnh render. Không dùng `paddleocr-local/`, `pdf-to-markdown/` hay output của pipeline nào, và không mở bộ gold nào khác của tài liệu này (hiện cũng chưa có). Schema và cách lập theo mẫu [ESC_HTN_2024_opus](../ESC_HTN_2024_opus/README.md); `evaluate.py` và `evaluate_figures.py` là bản chép nguyên văn từ mẫu.

## Bảng được trích toàn bộ, không lấy mẫu

Mọi bảng có ô Class/Level (28 Recommendation Table, Table 5 *New recommendations*, Table 6 *Revised recommendations*) được trích bằng luật từ các cặp ô tô màu Class/Level trong PDF:

- **Mọi dòng khuyến cáo đều được chấm**: 189 dòng trên 33 trang (209 ô Class, gồm 20 ô cột 2026 của Table 6), cùng 40 dòng tiêu đề phụ nằm trong bảng (ví dụ `Prevention of heart failure—Section 4`, `HFrEF`, `Rate control`, `Recommendations for anticoagulation`).
- **Mỗi trang × cột là một mục chấm riêng** (41 đoạn). Bảng vắt trang hoặc vắt cột được tách đúng chỗ: Table 5 (tr. 11–13), Table 6 (tr. 13–15), RT1, 5, 9, 11, 15 sang trang sau, RT7 tr. 41 và RT27 tr. 74 sang cột phải. Đoạn nối tiếp mang id `rtN-pX`, đoạn ở cột phải cùng trang mang hậu tố `-right`; `reference.json → table_segments` ghi bbox và bảng mẹ của từng đoạn.
- **Level** theo hệ mới của ESC 2026: `A`, `B1`, `B2`, `C`. Cột 2021 của Table 6 vẫn dùng `B` cũ.
- **Nhãn dòng** là đoạn mở đầu ngắn nhất (≥ 6 từ) mà không ô đầu nào khác trên cùng trang chứa nó. Từ mang chỉ số trên bị bỏ cả từ, vì parser có thể dính chỉ số vào từ (`catheterizatione`). Nếu đoạn trước chỉ số trên quá ngắn để phân biệt, nhãn lấy đoạn ≥ 6 từ ngay sau đó (ví dụ RT4 tr. 30, hai dòng `Right heart catheterization^e …`).
- **Table 6** có hai cặp Class/Level (2021 và 2026) trên một dòng: khoá dòng theo cột 2021. Giá trị 2026 chỉ chấm khi đúng một dòng 2026 thẳng hàng. Ô gộp qua nhiều dòng của cột bên kia chỉ chấm nhãn, không chấm Class/Level.
- Ngắt dòng có gạch nối (`preven-` / `tion`) được nối lại khi từ ghép xuất hiện ở nơi khác trong tài liệu. Ngược lại, gạch nối được giữ (`cardioverter-defibrillator`).

18 bảng không có ô Class/Level (Table 1–4, 7–20) và 4 hình là bảng vẽ thành hình (Figure 2, 12, 17, 22) được gán tay trong [tables_gold.py](tables_gold.py), soát với render. Ô có chỉ số trên (trích dẫn, chữ chú thích, số `2` của m²) không chấm.

Xem nhanh toàn bộ bảng gold tại [tables_preview.md](tables_preview.md) (tự sinh).

## Phạm vi nhãn

| Lớp | Phạm vi |
|---|---|
| Ranh giới | 17 phần, 112 trang. Điểm đầu chương lấy từ bookmark cấp 2, tên chương lấy từ mục lục in (tr. 3–4, vì bookmark bỏ số của `18. Appendix` và `19. References`). Builder kiểm tiêu đề chương ở trang đầu mỗi phần. |
| Nhãn trang in | Số trang tạp chí = số trang PDF + 5345 (5347…5457). Trang 1 không có số ở header. |
| Văn bản | 223 câu mốc (2/trang ở 1/3 trên và 2/3 dưới; tr. 70 chỉ có Hình 21 nên 1 câu), duy nhất trong phần. 24 chuỗi thứ tự đọc 2 cột, rải từ chương 3 đến References, chỉ trên trang không có bảng hay hình rộng cả trang chen giữa thân bài. |
| Bảng | 64 mục chấm: 41 đoạn bảng khuyến cáo, 19 mục bảng tay (Table 11 vắt 2 trang) và 4 bảng-hình. 131 tiêu đề cột, 449 nhãn dòng, 537 ô. |
| Hình | 23 hình. Khung là khung đỏ ESC phía trên caption, nới tới logo và các nét vẽ chạm khung trong phạm vi 12 pt. Cả 23 khung đã soát trên render. 10 hình mơ hồ (có lớp thay thế). 43 anchor số liệu trong 10 lưu đồ. |

### Phần và trang dùng chung

Các chương 15, 16, 17 và 18 cùng bắt đầu ở tr. 80, nơi chương 14 cũng kết thúc. Trang này thuộc `17_17. Author information` vì chương 17 chiếm phần lớn trang. Đây cũng là lựa chọn của mẫu HTN 2024 cho bố cục giống hệt (tr. 82). Chương 15, 16 và 18 không có phần riêng. `19. References` được bookmark hai lần ở tr. 81.

| Phần | Trang |
|---|---|
| `00_Front_Matter` | 1–6 |
| `01_1. Preamble` … `13_13. Key messages` | 7–77 (theo bookmark) |
| `14_14. Gaps in evidence` | 78–79 |
| `17_17. Author information` | 80 |
| `19_19. References` | 81–112 |

### Lớp route của hình

Lớp route được gán từ chính hình (`content_type`), rồi suy ra `route_class`. Thuật toán, chuỗi bước và thang ngưỡng → `flowchart-kept`. Bảng vẽ thành hình → `table-from-image`. Còn lại → `illustration-noted`.

| Lớp | Hình |
|---|---|
| `flowchart-kept` | 4, 8, 9, 10, 11, 13, 15, 16, 18, 19, 20, 23 (thuật toán); 7 (chuỗi bước); 1 (central illustration: thanh liệu pháp trên trục LVEF), 14 (đích giảm sung huyết với ngưỡng optimal/acceptable) |
| `table-from-image` | 2 (giai đoạn A–D → định nghĩa), 12 (pha → mục tiêu), 17 (INTERMACS 1–7), 22 (giai đoạn × what/when/who) |
| `illustration-noted` | 3 (kim tự tháp FMT/AMT/GDIT), 5, 6 (vòng nguyên nhân/yếu tố nguy cơ), 21 (vòng đội HF + bảng nguyên tắc) |

### Hình có chữ dạng ảnh

Chỉ Figure 15 có lớp chữ Unicode đọc được. Các hình khác dùng ảnh nhỏ cho từng nhãn chữ (Fig 2, 4, 8–11, 13, 16–20, 23) hoặc glyph không map Unicode (Fig 1, 3, 5–7, 12, 14, 21, 22). Vì vậy:

- Anchor lưu đồ của Fig 15 được trích bằng luật từ lớp chữ: chỉ số trên được xoá trắng thay vì bỏ cả dòng, để `uNa⁺ … ≥70 mmol/L` vẫn được giữ. Anchor của 9 lưu đồ còn lại được đọc từ render 150–170 dpi theo cùng quy tắc (`FLOW_ANCHORS` trong `tables_gold.py`). Builder dừng nếu một lưu đồ có lớp chữ đọc được mà lại dùng anchor đọc tay, hoặc ngược lại.
- Ô của 4 bảng-hình cũng được đọc từ render.

## Cách lập nhãn

```bash
SRC="ESC HF 2026.pdf"
python3 ESC_HF_2026_opus/build_reference.py --source "$SRC"     # cần pymupdf; ~8 giây
python3 ESC_HF_2026_opus/evaluate.py --root <output> --source "$SRC"
python3 ESC_HF_2026_opus/evaluate_figures.py --root <output> --source "$SRC"
```

`build_reference.py` dừng ngay nếu gặp một trong các trường hợp sau:

- SHA-256 sai.
- Thiếu Recommendation Table nào trong 28.
- Ô Class không có ô Level đi kèm.
- Số hình khác 1–23.
- Nhãn trang in khác số trang + 5345.
- Phần không bắt đầu đúng trang bookmark, hoặc tiêu đề chương không nằm ở trang đầu phần.
- Bảng tay không nằm ở trang có caption của nó.
- Một lưu đồ lấy anchor sai nguồn.

## Tự kiểm tra

Chưa có output pipeline nào cho tài liệu này được chấm: theo yêu cầu, bộ gold được lập độc lập với `paddleocr-local/` và `pdf-to-markdown/`. Để kiểm tra bộ chấm đọc được gold, tôi dựng một output giả lập "hoàn hảo" từ chính gold. Ô đầu của mỗi dòng bảng khuyến cáo dùng toàn văn ô trong PDF thay vì nhãn, ở hai biến thể: chỉ số trên dính vào từ, và chỉ số trên tách ra. Cả hai biến thể đạt 100% ở mọi chỉ số của `evaluate.py` và `evaluate_figures.py`: câu mốc, ranh giới, nhãn trang, thứ tự đọc, tiêu đề, nhãn dòng và ô bảng, khung, lớp route, caption, anchor, ô bảng-hình. Lần chạy đầu bắt được 3 nhãn dòng kết thúc ngay trước chỉ số trên (RT4 tr. 30, RT8, RT14). Đã sửa bằng quy tắc bỏ cả từ mang chỉ số trên.

## Giới hạn

- **Không có bộ đối chiếu.** Mẫu HTN có `diff_vs_v2.json` so với gold Gemini. Tài liệu HF 2026 chưa có gold thứ hai nên bộ này không có tệp tương ứng.
- **Bảng một cột** (Table 4, 9, 14–17, 19) chỉ chấm nhãn dòng. Table 12 (ba danh sách tự do, không thẳng hàng) chỉ chấm tiêu đề và nhãn của danh sách bên trái. Parser có thể dựng chúng thành danh sách thay vì bảng; khi đó mục bảng trượt dù chữ vẫn đủ.
- **Table 7:** các dấu hiệu có ô *Symptoms* trống (`Cheyne–Stokes respiration` … `Narrow pulse pressure`) không có khoá dòng nên không chấm.
- **Table 18:** cột chữ cái lặp `A` (`Age ≥75 years` / `Age 65–74 years`), nên chỉ dòng `A` đầu được chấm.
- **Table 20:** *Category* là ô gộp, nên chỉ red flag đầu của mỗi nhóm được chấm.
- **Figure 17:** mô tả mỗi profile kết thúc bằng biệt danh trong ngoặc kép. Từ ảnh không phân biệt chắc nháy thẳng hay nháy cong, nên cột mô tả không chấm. Cột thời điểm MCS là hình kim tự tháp, không tính là cột.
- **Figure 1** (central illustration) được xếp `flowchart-kept` vì mỗi thanh gắn một liệu pháp với khoảng LVEF và lớp khuyến cáo. Bộ chấm chấp nhận cả `illustration-noted` và `table-from-image`.
