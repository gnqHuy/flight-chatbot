"""
scripts/vietnamese_accents.py — bỏ dấu tiếng Việt + so câu "cùng chữ, khác dấu". Hàm thuần, dùng chung cho evaluate_extract_intent (qc_ok,
qc_accent_*), check_golden_test và bước thêm dấu nhãn finetune (pipeline/accents, pipeline/build_v2). Đọc / ghi: không.

strip_marks giữ hoa thường, dấu câu và độ dài (1 ký tự NFC ↔ 1 ký tự) → chiếu dấu từng ký tự được; fold = strip_marks +
chữ thường + gom khoảng trắng.
"""
import re
import unicodedata
from difflib import SequenceMatcher

WORD = re.compile(r"\w+")
# dấu thanh kiểu mới (hoà, khoẻ, thuý) → kiểu cũ (hòa, khỏe, thúy): cùng 1 chữ, dữ liệu train toàn kiểu cũ.
# Không đổi khi có phụ âm cuối (hoàn, toán) — 2 kiểu viết giống nhau; "uy" sau q (quý, quỳ) cũng giữ
_NEW_TONE = re.compile(r"(?<![qQ])([ou])([àáảãạèéẻẽẹỳýỷỹỵ])(?!\w)", re.I)
_TONES = ("\u0300", "\u0301", "\u0309", "\u0303", "\u0323")


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def strip_marks(text: str) -> str:
    """Bỏ dấu (đ → d), giữ hoa thường và độ dài của chuỗi NFC."""
    decomposed = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


def has_mark(text: str) -> bool:
    return strip_marks(nfc(text)) != nfc(text)


def squeeze(text: str) -> str:
    return " ".join(text.split())


def fold(text: str) -> str:
    return squeeze(strip_marks(text).lower())


def old_tone_style(text: str) -> str:
    """hoà → hòa, khoẻ → khỏe, thuý → thúy (chỉ khác chỗ đặt dấu thanh)."""
    def move(match: re.Match) -> str:
        first, second = match.group(1), match.group(2)
        base, *marks = unicodedata.normalize("NFD", second)
        if f"{first}{base}".lower() not in ("oa", "oe", "uy") or not marks or marks[0] not in _TONES:
            return match.group(0)
        return unicodedata.normalize("NFC", first + marks[0]) + base
    return _NEW_TONE.sub(move, nfc(text))


def accent_words(text: str) -> list[str]:
    """Từ chữ thường, dấu thanh kiểu cũ — đơn vị so của qc_accent_*."""
    return WORD.findall(old_tone_style(text).lower())


def accent_word_hits(predicted: str, gold: str) -> tuple[int, int]:
    """(số từ của gold mà predicted viết ĐÚNG DẤU, số từ của gold). Gióng 2 câu theo từ đã bỏ dấu; từ thiếu = sai."""
    predicted_words, gold_words = accent_words(predicted), accent_words(gold)
    matcher = SequenceMatcher(None, [strip_marks(word) for word in predicted_words],
                              [strip_marks(word) for word in gold_words], autojunk=False)
    hits = 0
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            hits += predicted_words[block.a + offset] == gold_words[block.b + offset]
    return hits, len(gold_words)


def same_accented_text(predicted: str, gold: str) -> bool:
    return accent_words(predicted) == accent_words(gold)
