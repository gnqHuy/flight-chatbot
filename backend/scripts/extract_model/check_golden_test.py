"""
scripts/extract_model/check_golden_test.py — kiểm tra bộ test tự viết:
  python -m scripts.extract_model.check_golden_test [file]     # mặc định data/finetune/test/golden_test.json (paths.py)
Báo câu chưa điền, nhãn sai quy tắc (theo Hướng dẫn gán nhãn extract-v4). Không sửa file.
query_context: câu có dấu → đoạn con nguyên văn; câu gõ không dấu → bản CÓ DẤU của đoạn con (bỏ dấu phải trùng), ghi thẳng
vào query_context (bộ mới) hoặc ở query_context_accented (golden_test cũ giữ expected_output nguyên văn để so với v1).
"""
import argparse, json, re, collections
from pathlib import Path

from scripts import vietnamese_accents
from scripts.extract_model import paths

SF, FS, AN, PQ, PR, OS = "search_flight", "filter_sort_flights", "analyze_flights", "policy_question", "promo_search", "out_of_scope"
ALLOWED = {
 SF: {"origin","destination","departure_date","return_date","round_trip","travel_class","adults","children","infants","need_age_confirmation","preferred_airlines","excluded_airlines","max_price","non_stop","start_hour","end_hour","sort_preference","reset_params"},
 FS: {"preferred_airlines","excluded_airlines","max_price","non_stop","start_hour","end_hour","sort_preference","travel_class","reset_params"},
 AN: {"compare_flights","compare_airlines","analysis_criteria"}, PQ: {"topic_keyword","preferred_airlines"}, PR: {"topic_keyword","preferred_airlines"}, OS: set()}
RESET_OK = {"origin","destination","departure_date","return_date","round_trip","travel_class","adults","children","infants","preferred_airlines","excluded_airlines","max_price","non_stop","start_hour","end_hour","sort_preference"}
ENUMS = {"travel_class": {"ECONOMY","PREMIUM_ECONOMY","BUSINESS","FIRST"},
         "sort_preference": {"price_asc","price_desc","departure_time","arrival_time","duration_asc"}}
CRIT = {"PRICE","DURATION","SERVICE","AIRCRAFT","BAGGAGE","TIME","FLEXIBILITY","AIRLINE"}
DATE = re.compile(r"^(\+\d+|\d{2}/\d{2}(/\d{4})?)$"); IATA = re.compile(r"^[A-Z]{3}$"); AL = re.compile(r"^[A-Z0-9]{2}$")


def only_adds_marks(qc, msg):
    """Câu có dấu nhưng vài từ gõ không dấu ("Vé da nang…"): nhãn chỉ được thêm dấu cho đúng các ký tự đang không dấu."""
    plain_msg, plain_qc = vietnamese_accents.strip_marks(vietnamese_accents.nfc(msg)), vietnamese_accents.strip_marks(vietnamese_accents.nfc(qc))
    start = plain_msg.find(plain_qc)
    if start < 0: return False
    return all(old == new or not vietnamese_accents.has_mark(old) for old, new in zip(vietnamese_accents.nfc(msg)[start:], vietnamese_accents.nfc(qc)))


def accent_errors(row, tasks):
    """Câu gõ không dấu phải có bản có dấu của mọi query_context (query_context_accented hoặc chính query_context)."""
    if vietnamese_accents.has_mark(row["user_message"]): return []
    accented = row.get("query_context_accented")
    if accented is None: accented = [t.get("query_context", "") for t in tasks]
    if len(accented) != len(tasks): return ["query_context_accented khác số task"]
    out = []
    for text, t in zip(accented, tasks):
        if vietnamese_accents.fold(text) != vietnamese_accents.fold(t.get("query_context", "")): out.append(f"query_context_accented đổi chữ: {text!r}")
        elif len(text.split()) >= 3 and not vietnamese_accents.has_mark(text): out.append(f"thiếu bản có dấu: {text!r}")
    return out


def main():
    parser = argparse.ArgumentParser(description="Kiểm nhãn bộ test (không sửa file)")
    parser.add_argument("file", nargs="?", type=Path, default=paths.GOLDEN_TEST, help=f"mặc định {paths.short(paths.GOLDEN_TEST)}")
    args = parser.parse_args()
    rows = json.load(open(args.file, encoding="utf-8")); errs = collections.defaultdict(list); empty = []
    for r in rows:
        i, msg, tasks = r["id"], r["user_message"].strip(), r["expected_output"]["tasks"]
        if not msg or not tasks:
            empty.append(i); continue
        errs_accent = accent_errors(r, tasks)
        if errs_accent: errs[i] += errs_accent
        pos = -1
        for t in tasks:
            e, it, qc = t.get("entities", {}), t.get("intent"), t.get("query_context", "")
            if it not in ALLOWED: errs[i].append(f"intent lạ: {it}"); continue
            folded_msg, folded_qc = vietnamese_accents.fold(msg), vietnamese_accents.fold(qc)
            if folded_qc not in folded_msg: errs[i].append(f"query_context không phải đoạn con (sau bỏ dấu): {qc!r}")
            elif vietnamese_accents.has_mark(msg) and qc not in msg and not only_adds_marks(qc, msg):
                errs[i].append(f"câu có dấu: query_context phải chép nguyên văn: {qc!r}")
            elif folded_msg.find(folded_qc) <= pos: errs[i].append("task không đúng thứ tự xuất hiện")
            else: pos = folded_msg.find(folded_qc)
            if set(e) - ALLOWED[it]: errs[i].append(f"{it} không được có: {sorted(set(e) - ALLOWED[it])}")
            for k, v in e.items():
                if v in (None, False, "", []): errs[i].append(f"{k} rỗng/false — bỏ trường đi")
            for k in ("departure_date", "return_date"):
                if k in e and not DATE.match(str(e[k])): errs[i].append(f"{k}={e[k]} phải là +N hoặc dd/mm[/yyyy]")
            for k in ("origin", "destination"):
                if k in e and not IATA.match(str(e[k])): errs[i].append(f"{k}={e[k]} phải là mã IATA")
            for k in ("preferred_airlines", "excluded_airlines", "compare_airlines"):
                if k in e and not (isinstance(e[k], list) and all(AL.match(a) for a in e[k])): errs[i].append(f"{k} phải là list mã hãng")
            for k, ok in ENUMS.items():
                if k in e and e[k] not in ok: errs[i].append(f"{k}={e[k]} không hợp lệ")
            if "analysis_criteria" in e and not set(e["analysis_criteria"]) <= CRIT: errs[i].append("analysis_criteria sai giá trị")
            if set(e.get("reset_params", [])) - RESET_OK: errs[i].append("reset_params có tên trường lạ")
            if "need_age_confirmation" in e and e["need_age_confirmation"] is not True: errs[i].append("need_age_confirmation chỉ ghi true")
            if e.get("compare_flights") and not all(re.match(r"^[A-Z0-9]{2}\d{1,4}$", f) for f in e["compare_flights"]): errs[i].append("compare_flights viết hoa liền, vd VN213")
            cur = r["current_filters"]
            for k, v in e.items():
                if k in cur and cur[k] == v and k not in e.get("reset_params", []): errs[i].append(f"{k} trùng giá trị đang có trong state (delta: không ghi lại)")
    done = len(rows) - len(empty)
    print(f"Đã điền {done}/{len(rows)} · lỗi ở {len(errs)} câu")
    for i, es in errs.items():
        for e in es: print(f"  {i}: {e}")
    if empty: print("Chưa điền:", ", ".join(empty[:30]), "..." if len(empty) > 30 else "")
    c = collections.Counter(r["group"] for r in rows if r["user_message"].strip())
    print("Theo nhóm (đã điền):", dict(c))


if __name__ == "__main__":
    main()
