"""
Kiểm số liệu sau format (D2b, kb-format-v6) — HAI CHIỀU giữa bản extract (+ chữ đọc từ ảnh) và bản format:
  - thừa: số trong bản format không có trong extract → nghi LLM bịa;
  - thiếu: số trong extract không còn trong bản format → nghi bỏ sót.
Chuẩn hoá trước khi so: "1.000" / "1,000" / "1000" → 1000 (nhóm 3 chữ số = phân cách nghìn); "2,00" / "2.0" → 2 (dấu
thập phân); số 0 đầu bỏ ("02" → 2); ngày dd/mm/yyyy, d/m/yyyy, yyyy-mm-dd → 1 khoá ngày; giờ hh:mm / hhhmm → 1 khoá giờ;
số dính đơn vị (20USD, 7kg, 30%, 24h) tách lấy số. KHÔNG tính: số thứ tự mục đầu dòng ("1.", "2)", "a)", "I.") hoặc giữa dòng sau ; , : ("…; 2) …"), số hiệu mục
("Điều 13.", "8.2.1 Trẻ em"), số trong URL, dòng đánh dấu khối ảnh "[ẢNH: <file>]", dòng bản quyền ("© 2025…"). So theo TẬP (có / không), không đếm số lần (bản format nhắc lại chủ thể → số lặp nhiều hơn là bình thường).
Hàm thuần — không DB, không LLM.
"""
import re
from dataclasses import dataclass, field

URL = re.compile(r"https?://\S+")
QA_PREFIX = re.compile(r"^(Hỏi|Đáp):\s*")
# số thứ tự mục đầu dòng: "1. ", "2) ", "a) ", "IV. ", "- 3. " — ký hiệu, không phải số liệu
LIST_MARKER = re.compile(r"^\s*(?:[-*•+]\s*)?(?:\d{1,2}(?:\.\d{1,2})*[.)]|[a-zA-Zđ][.)]|[IVXLC]{1,5}\.)\s+")
# số thứ tự giữa dòng sau dấu ; , : ("…; 2) 20USD", "…: a) …") — liệt kê trên cùng dòng
INLINE_MARKER = re.compile(r"(?:(?<=[;,])|(?<=[^\d]:))\s*(?:\d{1,2}|[a-zA-Zđ])\)\s+")
# số hiệu mục: "Điều 13.", "Chương II", "8.1 Từ chối…", "8.2.1 Trẻ em" (nhiều cấp, KHÔNG dấu chấm cuối, sau là chữ hoa)
SECTION_NUMBER = re.compile(r"^\s*(?:[-*•+]\s*)?(?:(?:Điều|Chương|Mục|Phần|Khoản)\s+[\dIVXLC]+[.:]?\s*|\d{1,2}(?:\.\d{1,2})+\s+(?=[A-ZÀ-Ỹ]))")
# dòng không phải nội dung: đánh dấu khối ảnh "[ẢNH: <sha1>.jpg]" (chữ số trong tên file), dòng bản quyền (được bỏ)
SKIPPED_LINE = re.compile(r"^\s*\[/?ẢNH(:[^\]]*)?\]\s*$|©|bản quyền|copyright|all rights reserved", re.I)
# D2 toàn bộ 28/11/2026 — mẫu báo nhầm chung trong 30 trang NEEDS_REVIEW:
#  - dòng chỉ là tên file ảnh (alt = tên file: "4.jpeg", "638x444_huongdan-muave.jpg", "DSC00834.JPG");
IMAGE_FILE_LINE = re.compile(r"^[\s\-*]*[^\s|]*(\s[^\s|]+){0,8}\.(png|jpe?g|gif|webp|svg)\s*$", re.I)
#  - tên file sha1 của ảnh LLM chép từ dòng "[ẢNH: …]" vào nội dung ("Tên tệp hình ảnh: 1816d1…png");
IMAGE_FILE_NAME = re.compile(r"\b[0-9a-f]{40}\.(png|jpe?g|gif|webp|avif)\b", re.I)
#  - số mục nhiều cấp viết liền chữ ("5.2.1.Cá nhân…", "11.8.3.Bảo đảm…");
#    (cả 1 cấp "1.Nhấp vào đây") — chèn khoảng trắng để luật số mục / nhãn danh sách xử lý như bản LLM viết tách
GLUED_SECTION_NUMBER = re.compile(
    r"^\s*(?:[-*•+]\s*)?(?:\d{1,2}(?:\.\d{1,2})*\.|\d{1,2}(?:\.\d{1,2})+)(?=[A-ZÀ-Ỹ])")
#  - nhãn bước LLM đặt cho danh sách các bước ("Bước 1:") — số thứ tự, không phải số liệu.
#    (có hoặc không dấu ":" — "Bước 6" làm tiêu đề mục / path)
STEP_LABEL = re.compile(r"\bBước\s+\d{1,2}\b(?![.,]\d)\s*[:.]?", re.I)
DATE_DMY = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b")
DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
TIME = re.compile(r"\b(\d{1,2})(?::|h)(\d{2})\b")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
THOUSANDS = re.compile(r"^\d{1,3}(?:[.,]\d{3})+$")


@dataclass
class NumberDiff:
    """Số thừa / số thiếu giữa văn bản nguồn và kết quả format."""
    extra: dict[str, list[str]] = field(default_factory=dict)    # số thừa → các section (path) chứa nó
    missing: dict[str, str] = field(default_factory=dict)        # số thiếu → 1 dòng extract chứa nó

    @property
    def ok(self) -> bool:
        """Không có số thừa hay thiếu."""
        return not self.extra and not self.missing


def numbers(text: str, keep_markers: bool = False) -> set[str]:
    """Tập khoá số liệu đã chuẩn hoá của 1 đoạn văn bản. keep_markers: giữ cả số thứ tự / số hiệu mục."""
    found: set[str] = set()
    for line in text.splitlines():
        found |= line_numbers(line, keep_markers)
    return found


def line_numbers(line: str, keep_markers: bool = False) -> set[str]:
    """Các số liệu đã chuẩn hoá trong một dòng (bỏ số thứ tự, tên file ảnh, URL)."""
    if SKIPPED_LINE.search(line) or IMAGE_FILE_LINE.match(line):
        return set()
    line = IMAGE_FILE_NAME.sub(" ", line)
    line = STEP_LABEL.sub(" ", line)
    line = QA_PREFIX.sub("", URL.sub(" ", line.lstrip("#").strip()))     # "Hỏi: 8.4. …" (formatter.enforce_faq)
    line = GLUED_SECTION_NUMBER.sub(lambda match: match.group(0) + " ", line)
    if not keep_markers:
        line = LIST_MARKER.sub("", line)
        line = SECTION_NUMBER.sub("", line)
        line = INLINE_MARKER.sub(" ", line)
    found: set[str] = set()
    for pattern, key in ((DATE_DMY, _dmy), (DATE_ISO, _iso)):
        for match in pattern.finditer(line):
            found.add(key(match))
        line = pattern.sub(" ", line)
    for match in TIME.finditer(line):
        found.add(f"giờ:{int(match.group(1))}:{match.group(2)}")
    line = TIME.sub(" ", line)
    for raw in NUMBER.findall(line):
        found.add(normalize_number(raw))
    return found


def normalize_number(raw: str) -> str:
    """Chuẩn hoá số: bỏ dấu ngăn cách nghìn, thập phân dùng dấu chấm."""
    if THOUSANDS.match(raw):
        return str(int(re.sub(r"[.,]", "", raw)))
    if re.fullmatch(r"\d+[.,]\d+", raw):                   # thập phân: "2,00", "1.5"
        whole, fraction = re.split(r"[.,]", raw)
        fraction = fraction.rstrip("0")
        return f"{int(whole)}.{fraction}" if fraction else str(int(whole))
    digits = re.sub(r"[.,]", "", raw)
    return str(int(digits)) if digits.isdigit() else raw


def compare(source: str, doc: dict, title: str = "") -> NumberDiff:
    """source: bản extract (đã chèn chữ ảnh); doc: JSON format (sections[path, text]). Không đối xứng (người dùng duyệt
    D2e 27/11/2026): THỪA = số của bản format không có trong MỌI số của extract (kể cả số thứ tự / số hiệu mục — "Sản phẩm
    68." hợp lệ vì extract có "68."); THIẾU = số NỘI DUNG của extract (đã bỏ số thứ tự / số mục) không còn trong format."""
    # title = tiêu đề kho (staging.title, đưa cho LLM ở dòng "TIÊU ĐỀ:") — số trong đó coi là có trong nguồn
    # (người dùng duyệt 28/11/2026: skyjoy vietject-booking-terms-conditions)
    every_source = numbers(source, keep_markers=True) | numbers(title, keep_markers=True)
    wanted = numbers(source)
    diff = NumberDiff()
    # số trong tiêu đề trang (dòng "# …" của extract) nằm ở doc["title"], không ở sections
    produced: set[str] = numbers(doc.get("title") or "", keep_markers=True)
    for section in doc.get("sections") or []:
        path = " > ".join(section.get("path") or []) or "(đầu trang)"
        found = (numbers(section.get("text") or "", keep_markers=True)
                 | numbers("\n".join(section.get("path") or []), keep_markers=True))
        produced |= found
        for value in sorted(found - every_source):
            diff.extra.setdefault(value, []).append(path)
    for value in sorted(wanted - produced):
        diff.missing[value] = _line_with(source, value)
    return diff


def _line_with(source: str, value: str) -> str:
    """Dòng nguồn đầu tiên chứa số liệu."""
    for line in source.splitlines():
        if value in line_numbers(line):
            return line.strip()[:160]
    return ""


def _dmy(match: re.Match) -> str:
    """Ngày dd/mm/yyyy thành dạng chuẩn để so."""
    return f"ngày:{match.group(3)}-{int(match.group(2)):02d}-{int(match.group(1)):02d}"


def _iso(match: re.Match) -> str:
    """Ngày YYYY-MM-DD thành dạng chuẩn để so."""
    return f"ngày:{match.group(1)}-{match.group(2)}-{match.group(3)}"
