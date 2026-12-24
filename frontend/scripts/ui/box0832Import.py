# 登记管理 · 0832箱号登记的导入弹窗（2026-12-24，views/report/Box0832ImportDialog.vue）
M = {
"box0832Imp.open": ("导入", "Import", "Nhập"),
"box0832Imp.title": ("导入 0832箱号", "Import 0832 cartons", "Nhập số thùng 0832"),
"box0832Imp.template": ("下载导入模板", "Download template", "Tải mẫu nhập"),
"box0832Imp.drop": ("把 xlsx 文件拖到这里，或点击选择", "Drop an xlsx file here, or click to choose", "Kéo tệp xlsx vào đây hoặc bấm để chọn"),
"box0832Imp.help": (
    "按导入模板填写，读第一张表：订单PI、生产部门、填写时间、箱数四列必填，操作人可不填（不填为你，可写「姓名（工号）」）；按列名认列，顺序不限。"
    "列名都相同直接导入；有不同的列名时先列出来，确认后只导入列名相同的列。每一行登记为一批：起止箱号不读文件，由系统按文件里的顺序逐行生成（与「生成箱号」相同）；"
    "系统里没有的订单 PI 自动新建，已结单的 PI 不能追加；生产部门须为「组织管理 → 生产部门」里的名称（括号全角、半角均可）。"
    "内容有问题时列出行号、整个文件不导入，改好后重新选择文件。同一个文件导入两次会登记两遍。一次最多 1000 行。",
    "Fill in the import template; the first sheet is read. 订单PI, 生产部门, 填写时间 and 箱数 are required; 操作人 is optional (empty means you; “name（employee no.）” is accepted). Columns are matched by name, in any order. "
    "If every column matches, the file is imported right away; otherwise the different columns are listed first and only the matching ones are imported after you confirm. Each row becomes one batch: carton ranges are not read from the file but generated row by row in file order, the same as “Generate”; "
    "PIs not yet in the system are created automatically, and closed PIs cannot take more batches; the production department must be a name under Organization → Production departments (full- or half-width brackets both work). "
    "If anything is wrong, the rows are listed and nothing is imported; fix the file and choose it again. Importing the same file twice registers it twice. Up to 1000 rows per import.",
    "Điền theo mẫu nhập, đọc trang tính đầu tiên: bắt buộc 4 cột 订单PI, 生产部门, 填写时间, 箱数; 操作人 có thể để trống (trống là bạn, có thể ghi “tên（mã nhân viên）”); nhận cột theo tên, thứ tự tùy ý. "
    "Nếu mọi cột đều trùng tên thì nhập ngay; nếu có cột khác tên thì liệt kê trước, xác nhận xong chỉ nhập các cột trùng tên. Mỗi dòng đăng ký thành một lô: không đọc dải số thùng trong tệp, hệ thống tạo lần lượt theo thứ tự dòng trong tệp (giống “Tạo số thùng”); "
    "PI chưa có trong hệ thống được tạo tự động, PI đã chốt không thêm lô được; bộ phận sản xuất phải là tên trong “Tổ chức → Bộ phận sản xuất” (ngoặc toàn góc hay nửa góc đều được). "
    "Nội dung có vấn đề sẽ được liệt kê kèm số dòng và không nhập dòng nào; hãy sửa tệp rồi chọn lại. Nhập cùng một tệp hai lần sẽ đăng ký hai lần. Mỗi lần tối đa 1000 dòng.",
),
"box0832Imp.problems": (
    "文件有以下问题，未导入任何数据。请在 Excel 里改好、保存后重新选择文件：",
    "The file has the problems below and nothing was imported. Fix them in Excel, save, then choose the file again:",
    "Tệp có các vấn đề sau, chưa nhập dữ liệu nào. Vui lòng sửa trong Excel, lưu rồi chọn lại tệp:",
),
"box0832Imp.ignored": ("以下列与模板列名不同，不能导入：{x}", "These columns do not match the template and cannot be imported: {x}", "Các cột sau không trùng tên với mẫu nên không thể nhập: {x}"),
"box0832Imp.newPis": ("将新建订单 PI：{x}", "PIs to be created: {x}", "PI sẽ được tạo mới: {x}"),
"box0832Imp.confirm": (
    "是否继续导入其他列（共 {n} 批、{boxes} 箱）？",
    "Import the other columns ({n} batches, {boxes} cartons)?",
    "Tiếp tục nhập các cột còn lại ({n} lô, {boxes} thùng)?",
),
"box0832Imp.run": ("确定导入", "Import", "Nhập"),
"box0832Imp.done": ("已导入 {n} 批、共 {boxes} 箱", "{n} batches imported, {boxes} cartons in all", "Đã nhập {n} lô, tổng {boxes} thùng"),
"box0832Imp.created": ("已新建订单 PI：{x}", "PIs created: {x}", "Đã tạo mới PI: {x}"),
"box0832Imp.duplicate": (
    "这个文件刚才已经导入（{n} 批、共 {boxes} 箱），没有重复登记",
    "This file was already imported just now ({n} batches, {boxes} cartons); nothing was registered again",
    "Tệp này vừa được nhập ({n} lô, tổng {boxes} thùng); không đăng ký lặp lại",
),
}
