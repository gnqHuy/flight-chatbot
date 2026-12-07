"""
Vector sparse (kiểu BM25) cho hybrid search — dùng chung cho bước index và lúc truy vấn.

Vì sao cần: vector dense hay trượt với truy vấn dựa vào từ khoá cụ thể ("SkyBoss", "Eco Smart", "23kg",
"VN-A321"). Sparse bắt đúng các token đó; Qdrant gộp 2 danh sách bằng RRF.

- Token: âm tiết tiếng Việt (chữ thường, NFC) + cặp âm tiết liền nhau ("hành_lý" — từ tiếng Việt phần lớn là
  2 âm tiết) + số kèm đơn vị dính liền ("7kg", "100wh").
- Trọng số phía tài liệu = phần TF của BM25 (k1, b); IDF do Qdrant tự tính (Modifier.IDF trên collection).
- Phía truy vấn: mỗi token trọng số 1.
- Chỉ số = hash 31-bit ổn định của token (không cần lưu từ điển).
"""
import hashlib
import re
import unicodedata
from collections import Counter

WORD = re.compile(r"[0-9a-zà-ỹđ]+", re.I)
NUM_UNIT = re.compile(r"(\d+(?:[.,]\d+)?)\s?(kg|cm|mm|ml|wh|usd|vnd|%|kiện|tuổi|tuần|giờ|phút)\b", re.I)
STOP = {"và", "của", "là", "có", "được", "cho", "các", "những", "với", "trong", "khi", "thì", "này", "một",
        "để", "không", "theo", "từ", "tại", "đến", "về", "hoặc", "nếu", "như", "đã", "sẽ", "bị", "nào", "gì",
        "thế", "ạ", "nhé", "vậy", "bạn", "tôi", "mình", "em", "anh", "chị", "cho", "hỏi", "muốn", "ơi"}
K1, B = 1.2, 0.75


def tokens(text: str) -> list[str]:
    """Tách từ cho BM25: từ đơn, cặp từ liền nhau và số kèm đơn vị."""
    t = unicodedata.normalize("NFC", (text or "").lower())
    words = WORD.findall(t)
    out = [w for w in words if w not in STOP and len(w) > 1 or w.isdigit()]
    out += [f"{a}_{b}" for a, b in zip(words, words[1:]) if a not in STOP and b not in STOP]
    out += [f"{n.replace(',', '.')}{u}" for n, u in NUM_UNIT.findall(t)]
    return out


def _index(tok: str) -> int:
    """Chỉ số của token trong vector sparse (băm)."""
    return int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).digest(), "little") & 0x7FFFFFFF


def _merge(weights: dict[int, float]) -> tuple[list[int], list[float]]:
    """Vector sparse dạng (chỉ số, trọng số) đã sắp theo chỉ số."""
    items = sorted(weights.items())
    return [i for i, _ in items], [round(v, 5) for _, v in items]


def doc_sparse(text: str, avgdl: float) -> tuple[list[int], list[float]]:
    """Vector sparse BM25 của văn bản."""
    toks = tokens(text)
    tf = Counter(toks)
    dl = max(len(toks), 1)
    w: dict[int, float] = {}
    for tok, f in tf.items():
        v = f * (K1 + 1) / (f + K1 * (1 - B + B * dl / max(avgdl, 1.0)))
        idx = _index(tok)
        w[idx] = w.get(idx, 0.0) + v              # va chạm hash hiếm → cộng dồn (Qdrant cần chỉ số duy nhất)
    return _merge(w)


def query_sparse(text: str) -> tuple[list[int], list[float]]:
    """Vector sparse của câu truy vấn (mỗi token trọng số 1)."""
    return _merge({_index(t): 1.0 for t in set(tokens(text))})


def avg_len(texts: list[str]) -> float:
    """Độ dài trung bình (số token) của các văn bản."""
    return sum(len(tokens(t)) for t in texts) / max(len(texts), 1)
