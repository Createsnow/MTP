# 登记管理 · 报告命名排号的修改弹窗（2026-12-28，views/report/RnEditDialog.vue）：排错了直接改这一条，保留周流水号
M = {
"rn.edit": ("修改", "Edit", "Sửa"),
"rnEdit.title": ("修改报告名称", "Edit report name", "Sửa tên báo cáo"),
"rnEdit.before": ("原名称", "Current name", "Tên hiện tại"),
"rnEdit.after": ("修改后", "New name", "Tên mới"),
"rnEdit.unchanged": ("（没有改动）", " (no changes)", " (không thay đổi)"),
"rnEdit.notComposed": (
    "这条的名称与各段对不上（导入时按文件原样登记），保存后按下面的各段重新组成。",
    "This name does not match its parts (it was imported as written in the file); saving rebuilds it from the parts below.",
    "Tên này không khớp với các thành phần (được nhập nguyên văn từ tệp); khi lưu, tên sẽ được ghép lại từ các thành phần bên dưới.",
),
"rnEdit.serialTip": (
    "默认为原来的号。填了须在这一组里没被别的名称用过；清空则接着这一组排",
    "Defaults to the current serial. A serial you enter must not be used by another name in this group; clear it to continue the group's numbering",
    "Mặc định là số hiện tại. Số đã nhập không được trùng với tên khác trong nhóm này; xóa trống để đánh tiếp theo nhóm",
),
"rnEdit.group": (
    "{group} 这一组已排到 {n}；清空周流水号则接着排 {next}",
    "{group} is numbered up to {n}; clear the weekly serial to continue with {next}",
    "Nhóm {group} đã cấp đến {n}; xóa trống số thứ tự tuần để đánh tiếp {next}",
),
"rnEdit.groupAuto": ("{group} 这一组已排到 {n}", "{group} is numbered up to {n}", "Nhóm {group} đã cấp đến {n}"),
"rnEdit.help": (
    "改各段的内容、勾选或顺序，名称随之重新组成（规则同生成）。周流水号默认保留原来的；改了工厂位置或年、月、周、日（换到另一组）时须在新的一组里没用过，清空则接着新的一组排。组织、创建人、创建时间不变；原来的流水号同删除一样退回（是原来那一组最后的号时，下次接着从它排）；改后原名称不再占用，操作日志里留有记录。",
    "Change the parts, their ticks or order and the name is rebuilt (same rules as generating). The weekly serial stays as it is; if you change the location, year, month, week or day (another group), it must be unused in the new group, or clear it to continue that group's numbering. Organization, creator and creation time do not change. The old serial is given back as on delete (if it was the last in its old group, numbering there continues from it); the old name is released, and the change is kept in the operation log.",
    "Sửa nội dung, đánh dấu hoặc thứ tự các thành phần, tên sẽ được ghép lại (quy tắc như khi tạo). Số thứ tự tuần giữ nguyên; nếu đổi vị trí nhà máy hoặc năm, tháng, tuần, ngày (sang nhóm khác) thì số phải chưa dùng trong nhóm mới, hoặc xóa trống để đánh tiếp theo nhóm đó. Tổ chức, người tạo, thời gian tạo không đổi; số thứ tự cũ được trả lại như khi xóa (nếu là số cuối của nhóm cũ thì lần sau nhóm đó đánh tiếp từ số này); tên cũ được giải phóng, thay đổi được lưu trong nhật ký thao tác.",
),
"rnEdit.save": ("保存修改", "Save", "Lưu"),
"rnEdit.saved": ("已改为 {name}，已复制到剪贴板", "Changed to {name} and copied it to the clipboard", "Đã đổi thành {name} và sao chép vào bộ nhớ tạm"),
"rnEdit.savedNoCopy": ("已改为 {name}", "Changed to {name}", "Đã đổi thành {name}"),
"rnEdit.backTail": ("；原来的流水号已退回，下次从 {next} 开始排", "; the old serial was given back, numbering there continues from {next}", "; số thứ tự cũ đã được trả lại, lần sau đánh tiếp từ {next}"),
"rnEdit.noChange": ("没有改动，未保存", "Nothing changed, so nothing was saved", "Không có thay đổi nên chưa lưu"),
}
