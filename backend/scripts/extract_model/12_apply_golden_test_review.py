"""
scripts/extract_model/12_apply_golden_test_review.py — áp quyết định duyệt golden_test_v2 (golden_v2_review_decisions.md, 01/12/2026).

  python -m scripts.extract_model.12_apply_golden_test_review [--offline]

Đọc golden_test_v2_draft.json (golden_v2.py ghép từ cache) + cache written / accent / labeled → áp mục A–B:
  - sửa nhãn / câu bằng tay (giá trị ghi trong file duyệt, chép vào hằng số dưới đây);
  - viết lại câu (A5, B2 G306 / G328, B4): gpt-5.6-terra + "Không được giống câu sau", Gemini soát dấu câu không dấu,
    gần trùng phải < 0.85 (không thì viết lại, tối đa 2 lần) → review_rewrite.jsonl;
  - gán nhãn câu mới / viết lại: gemini-3.1-pro-preview, kiểm check_golden_test + label_rules, tối đa 3 lần → review_label.jsonl.
Mục C: kiểm lại check_golden_test + label_rules trên cả 400 ô → golden_test_v2.json, changes_v2.md, stats_v2.json.
--offline: không gọi API (ô chưa có trong cache → để trống + báo).

Gọi API thật, trần REVIEW_BUDGET_USD riêng cho bước này (đọc usage.jsonl, stage "review_*"). Không dùng gpt-5.6-luna.
Chỉ ĐỌC dữ liệu cũ; mọi đầu ra dưới data/finetune/v4/test_v2/. Không khoá sha256 (chờ người dùng duyệt các ô viết lại).
"""
import importlib
import argparse
import asyncio
import contextlib
import copy
import io
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from dotenv import load_dotenv

from app.core import llm_setup
from scripts import vietnamese_accents
from scripts.extract_model import check_golden_test
from scripts.extract_model import dataset_utils
build_golden_test_set = importlib.import_module("scripts.extract_model.11_build_golden_test_set")
from scripts.extract_model import golden_and_training_paths
from scripts.extract_model import label_rules
from scripts.paths import BACKEND

# A5 (+ G193, G345 vòng 3): ô người dùng duyệt giữ dù gần trùng bộ ngoài (val 6_final / golden cũ / rag_eval — không
# dùng train v3). Luật khoá vòng 3: chặn khi trùng trong bộ hoặc 6_final train / val (trừ ô ở đây); golden cũ / rag → card
KEPT_OUTSIDE_DUPS = ("G034", "G037", "G180", "G181", "G237", "G238", "G242", "G360", "G193", "G345")
BLOCKING_SOURCES = ("6_final train", "6_final val")
REVIEW_BUDGET_USD = 1.0              # trần thêm cho bước áp duyệt, người dùng duyệt 01/12/2026
MAX_ATTEMPTS = 3                     # 1 lần đầu + 2 lần làm lại (như golden_v2)
SF, FS, AN, PQ, PR, OS = ("search_flight", "filter_sort_flights", "analyze_flights", "policy_question", "promo_search",
                          "out_of_scope")

# ── quyết định (golden_v2_review_decisions.md) ───────────────────────────────────────────────────────────────

# A1: nhãn Gemini đúng, bộ kiểm 07_build_augmented_dataset báo nhầm → nhận nhãn đề xuất lần cuối (G321: đổi "8/12" → "08/12")
ACCEPT_PROPOSAL = ("G040", "G041", "G045", "G049", "G054", "G061", "G321")
DATE_FIXES = {"G321": {"8/12": "08/12"}}

# A2 / A3 / A4: câu viết tay (user_message, message_accented, nhãn — None = Gemini gán như ô thường)
MANUAL_SENTENCES = {
    "G157": ("check in online dc truoc may tieng vay b, ra sb som bao lau la kip",
             "check in online dc trước mấy tiếng vậy b, ra sb sớm bao lâu là kịp", None),
    "G166": ("ve da mua roi muon doi sang ngay khac thi mat phi bao nhieu",
             "vé đã mua rồi muốn đổi sang ngày khác thì mất phí bao nhiêu", None),
    "G077": ("to da co lich bay tu nha trang ra ha noi vao ngay hai muoi thang muoi hai, xem ve giup",
             "tớ đã có lịch bay từ nha trang ra hà nội vào ngày hai mươi tháng mười hai, xem vé giúp",
             [{"intent": SF, "query_context": "to da co lich bay tu nha trang ra ha noi vao ngay hai muoi thang muoi hai, "
                                               "xem ve giup",
               "entities": {"origin": "CXR", "destination": "HAN", "departure_date": "20/12"}}]),
    "G253": ("co ve di nha trang ko", "có vé đi nha trang ko",
             [{"intent": SF, "query_context": "co ve di nha trang ko", "entities": {"destination": "CXR"}}]),
    # chốt vòng 2 (01/12/2026) mục 4, 7: viết tay thay bản Terra viết lại (G236 trùng chủ đề thuê xe G231; G372 giữ
    # đúng hạng phổ thông đặc biệt của requirement)
    "G236": ("Mình cần đổi ít tiền Hàn Quốc trước khi bay, bên bạn có làm khôg?",
             "Mình cần đổi ít tiền Hàn Quốc trước khi bay, bên bạn có làm khôg?",
             [{"intent": OS, "query_context": "Mình cần đổi ít tiền Hàn Quốc trước khi bay, bên bạn có làm khôg"}]),
    "G372": ("chuyen sang xem ve hang pho thong dac biet cho lo trinh nay",
             "chuyển sang xem vé hạng phổ thông đặc biệt cho lộ trình này",
             [{"intent": SF, "query_context": "chuyen sang xem ve hang pho thong dac biet cho lo trinh nay",
               "entities": {"travel_class": "PREMIUM_ECONOMY"}}]),
    # chốt vòng 3 (01/12/2026): 2 ô trùng 6_final train (bị che ở lần kiểm chỉ báo trùng đầu tiên)
    "G229": ("Chào em, chúc một ngày tốt lành", "Chào em, chúc một ngày tốt lành",
             [{"intent": OS, "query_context": "Chào em, chúc một ngày tốt lành"}]),
    "G349": ("cho minh cong them 2 nguoi lon vao ve nay nhe", "cho mình cộng thêm 2 người lớn vào vé này nhé",
             [{"intent": SF, "query_context": "cho minh cong them 2 nguoi lon vao ve nay nhe", "entities": {"adults": 3}}]),
    # vòng 4: G360 trùng 6_final train S00334 (0.941) — lộ ra khi báo MỌI câu trùng của từng ô
    "G360": ("minh muon ngoi hang pho thong dac biet, tim lai ve giup nha",
             "mình muốn ngồi hạng phổ thông đặc biệt, tìm lại vé giúp nha",
             [{"intent": SF, "query_context": "minh muon ngoi hang pho thong dac biet, tim lai ve giup nha",
               "entities": {"travel_class": "PREMIUM_ECONOMY"}}]),
}
# A3: G152, G219, G260, G379 nhận bản Gemini sửa (mặc định của golden_v2.final_accented); G329 giữ bản cũ
KEEP_OLD_ACCENT = ("G329",)
# A3: câu gần như không dấu (vài chữ có dấu) chưa có query_context_accented → cắt từ bản có dấu Gemini đã soát
FORCE_ACCENTED = ("G208", "G270", "G326")

# A5 + B2 + B4: viết lại câu. Giá trị = chỉ dẫn thêm cho Terra (câu cần tránh tự lấy từ cặp gần trùng)
DUP_TRAIN = {"G185": "S00301", "G252": "S02032", "G351": "S00334"}          # trùng 6_final train
DUP_INSIDE = {"G031": "G021", "G190": "G163", "G191": "G176", "G205": "G193", "G206": "G200", "G207": "G195",
              "G234": "G229", "G358": "G349", "G359": "G341", "G366": "G357",
              "G385": "G373", "G387": "G375", "G396": "G378"}               # giữ ô đầu, viết lại ô sau
REWRITE_INSTRUCTIONS = {
    "G306": "Viết lại câu (vẫn liền một mạch không dấu câu, không có 'và', 4 vế: tìm vé, lọc giờ / hãng, sắp xếp giá, "
            "hỏi khuyến mãi) sao cho các vế LỌC / SẮP XẾP đứng LIỀN NHAU, không bị vế khác chen giữa.",
    "G328": "Viết lại câu (không dấu, 4 vế, có ngày mơ hồ) sao cho các vế LỌC / SẮP XẾP đứng LIỀN NHAU; thay 'thêm 1 em bé' "
            "bằng 'thêm 1 người lớn'.",
    "G266": "Giữ vế 1 hỏi chính sách mang vật phẩm đặc biệt (pin dự phòng, nhạc cụ…); viết lại vế 2 thành câu hỏi RÕ RÀNG "
            "ngoài phạm vi vé máy bay, ví dụ hỏi taxi / xe từ sân bay Nội Bài về phố cổ.",
    "G312": "Viết một câu liền mạch KHÁC (không dấu câu, không có 'và') gồm đúng 4 vế rõ ràng, không vế nào lẫn nghĩa sang "
            "vế khác (vd tìm vé có ngày cụ thể, lọc hãng / giờ, so sánh hai hãng, hỏi chính sách hành lý).",
}
# gợi ý thêm khi gán nhãn câu viết lại (B1: "làm visa hộ" = dịch vụ không hỗ trợ, như G226 đổi tiền / G231 thuê xe)
# (G236 viết tay ở vòng 2 — gợi ý "làm visa hộ → out_of_scope" không còn dùng)
LABEL_HINTS: dict[str, str] = {}
REQUIRED_INTENTS = {"G266": [PQ, OS]}

# B1 / B2 / B3: nhãn sửa tay — thay cả danh sách task
TASK_OVERRIDES = {
    "G221": [{"intent": OS, "query_context": "Bên mình có làm visa hộ đi Hàn không ạ"}],
    "G287": [{"intent": PR, "query_context": "Chặng này VN vs VJ h nào có deal ngon hơn",
              "entities": {"preferred_airlines": ["VN", "VJ"], "topic_keyword": "khuyến mãi"}},
             {"intent": AN, "query_context": "giá vé bên nào ok hơn v",
              "entities": {"compare_airlines": ["VN", "VJ"], "analysis_criteria": ["PRICE"]}}],
    "G029": [{"intent": SF, "query_context": "tim ve tu Noi Bai vao Cam Ranh ngay 18/12, bay sang",
              "entities": {"origin": "HAN", "destination": "CXR", "departure_date": "18/12", "start_hour": 5,
                           "end_hour": 11}}],
    "G086": [{"intent": SF, "query_context": "bay sg ra hp ngay hai muoi thang muoi hai, co VJ k",
              "entities": {"origin": "SGN", "destination": "HPH", "departure_date": "20/12",
                           "preferred_airlines": ["VJ"]}}],
    "G121": [{"intent": FS, "query_context": "chi coi ve VJ thoi nha, VN thi an di giup m",
              "entities": {"preferred_airlines": ["VJ"], "excluded_airlines": ["VN"]}}],
    # B2 G239: 6_final chỉ tách sort khỏi search khi khách nói "danh sách đang có"; tìm vé mới + "rẻ" → gộp (10 mẫu)
    "G239": [{"intent": SF, "query_context": "muon di phu quoc cuoi thang nay, co chuyen nao re re k",
              "entities": {"destination": "PQC", "sort_preference": "price_asc", "reset_params": ["departure_date"]}}],
}
# B2: giữ task đầu, thay phần sau bằng 1 filter_sort gộp
MERGE_TAIL = {
    "G316": {"intent": FS, "query_context": "có chuyến tối ko và giá đừng quá cao",
             "entities": {"start_hour": 18, "end_hour": 23, "sort_preference": "price_asc"}},
    "G334": {"intent": FS, "query_context": "chỉ xem Vietjet, ưu tiên chuyến bay buổi sáng",
             "entities": {"preferred_airlines": ["VJ"], "start_hour": 5, "end_hour": 11}},
}
# B2 G285: "tìm 2 người lớn nhé" gộp vào search_flight đầu (task cuối bỏ), còn 2 task
MERGE_INTO_FIRST = {"G285": {"departure_date": "05/12", "adults": 2}}
# B3: thêm trường vào task đầu có intent cho trước
ADD_FIELDS = {
    "G254": (SF, {"reset_params": ["departure_date"]}),
    "G255": (SF, {"reset_params": ["departure_date"]}),
    "G256": (SF, {"reset_params": ["departure_date"]}),
    "G356": (SF, {"start_hour": 5, "end_hour": 11}),
    "G262": (PR, {"preferred_airlines": ["VJ", "VN"]}),
}
# B5: topic_keyword có dấu, không mã sân bay
TOPIC_FIXES = {
    "G208": "khuyến mãi chặng Sài Gòn Đà Lạt", "G213": "ưu đãi chặng Hải Phòng Nha Trang",
    "G215": "săn vé rẻ đi Huế", "G265": "khuyến mãi chặng Sài Gòn Vinh", "G273": "khuyến mãi chặng Hà Nội Đà Nẵng",
    "G276": "khuyến mãi chặng TP.HCM Hà Nội", "G284": "khuyến mãi chặng Hà Nội Phú Quốc",
    "G291": "khuyến mãi chặng Đà Nẵng Hải Phòng",
}


# chốt vòng 2 (01/12/2026) — sửa SAU khi Gemini gán nhãn câu viết lại (mục 1–3, 6)
FINAL_TOPIC_FIXES = {"G207": "ưu đãi chặng TP.HCM Huế"}          # mục 1: không dùng mã sân bay (như B5)
FINAL_INTENT_FIXES = {"G351": SF}                                  # mục 2: đổi hạng là search_flight (như G372)
# mục 3, 6: "thêm N người lớn" → adults = (adults đang có, chưa có = 1) + N — quy ước 6_final; quét cả bộ: chỉ 2 ô lệch
FINAL_ADULTS_FIXES = {"G328": 2, "G349": 3}
# mục 5: query_context không gồm dấu câu cuối (6_final: 0 / 3265 task có) — bỏ bằng code cho mọi ô
END_PUNCTUATION = re.compile(r"[\s.?!…]+$")


@dataclass
class Cell:
    """Trạng thái 1 ô trong lúc áp duyệt."""
    skeleton: dict
    message: str = ""
    accented: str = ""
    tasks: list = field(default_factory=list)
    force_accented: bool = False
    changes: list[str] = field(default_factory=list)       # quyết định đã áp (ghi changes_v2.md)
    rewritten: bool = False

    @property
    def id(self) -> str:
        return self.skeleton["id"]


class BudgetExceeded(RuntimeError):
    pass


def main() -> None:
    dataset_utils.setup_console()
    load_dotenv(BACKEND / ".env")
    parser = argparse.ArgumentParser(description="Áp quyết định duyệt golden_test_v2 (gọi API thật trừ --offline)")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--lock", action="store_true", help="0 lỗi + 0 gần trùng → in sha256, ghi card (khoá)")
    args = parser.parse_args()
    if golden_and_training_paths.GOLDEN_V2_SHA256:
        sys.exit(f"golden_test_v2.json đã khoá (sha256 {golden_and_training_paths.GOLDEN_V2_SHA256[:12]}…) — không sửa nữa.")
    if dataset_utils.sha256_of(golden_and_training_paths.SKELETON) != golden_and_training_paths.SKELETON_SHA256:
        sys.exit("Khung golden_test_v2_skeleton.json khác sha256 đã chốt — dừng.")
    draft = json.loads(golden_and_training_paths.GOLDEN_V2_DRAFT.read_text(encoding="utf-8"))
    cells = {row["id"]: load_cell(row) for row in draft}
    before = {cell_id: copy.deepcopy(cell) for cell_id, cell in cells.items()}
    apply_manual_decisions(cells)
    try:
        asyncio.run(rewrite_and_label(cells, args.offline))
    except BudgetExceeded as error:
        print(f"DỪNG: {error}")
    apply_final_fixes(cells)
    rows = [to_row(cells[row["id"]]) for row in draft]
    errors = validate_all(rows)
    near_dups = near_dup_report(rows)
    dataset_utils.write_json(golden_and_training_paths.GOLDEN_V2, rows)
    write_changes(before, cells, rows, errors)
    dataset_utils.write_json(golden_and_training_paths.STATS_V2, build_stats(rows, errors))
    dataset_utils.update_run_config(golden_and_training_paths.GOLDEN_V2_CONFIG, "3_apply_review", {
        "budget_usd": REVIEW_BUDGET_USD, "spent_usd": round(review_spent(), 4), "filled": sum(1 for row in rows if row["user_message"]),
        "cells_with_errors": len(errors), "sha256_locked": False},
        {"draft": golden_and_training_paths.GOLDEN_V2_DRAFT, "decisions": golden_and_training_paths.REVIEW_DECISIONS, "rewrites": golden_and_training_paths.REVIEW_REWRITES,
         "labels": golden_and_training_paths.REVIEW_LABELS, "write_prompt": golden_and_training_paths.WRITE_PROMPT, "label_prompt": golden_and_training_paths.LABEL_PROMPT})
    print(f"{sum(1 for row in rows if row['user_message'])}/{len(rows)} ô có câu + nhãn · {len(errors)} ô còn lỗi "
          f"check_test / rules_v4 · chi phí bước này {review_spent():.4f} / {REVIEW_BUDGET_USD} USD")
    for cell_id, problems in errors.items():
        print(f"  {cell_id}: {'; '.join(problems)}")
    print(f"gần trùng (mọi câu ≥ {dataset_utils.NEAR_DUP}): {len(near_dups['blocking'])} ô chặn khoá, "
          f"{len(near_dups['noted'])} ô chỉ ghi card")
    for kind in ("blocking", "noted"):
        for cell_id, hits in near_dups[kind].items():
            print(f"  {kind} {cell_id}: {'; '.join(hits)}")
    if args.lock:
        lock(rows, errors, near_dups)


# ── nạp ô từ bản nháp + cache ────────────────────────────────────────────────────────────────────────────────

def load_cell(row: dict) -> Cell:
    skeleton = {key: value for key, value in row.items()
                if key not in ("user_message", "expected_output", "query_context_accented")}
    cell = Cell(skeleton=skeleton, message=row["user_message"], tasks=copy.deepcopy(row["expected_output"]["tasks"]))
    written = latest(golden_and_training_paths.WRITTEN).get(cell.id)
    if written and written.get("ok"):
        accent = latest(golden_and_training_paths.ACCENT_CHECK).get(cell.id)
        cell.accented = build_golden_test_set.final_accented(written, accent)
        if not cell.message:                       # ô trống (A1): câu đã viết đúng, chỉ nhãn bị bộ kiểm loại
            cell.message = written["user_message"]
    return cell


_CACHE: dict = {}


def latest(path) -> dict[str, dict]:
    if path not in _CACHE:
        _CACHE[path] = dataset_utils.latest_by_id(dataset_utils.read_jsonl(path))
    return _CACHE[path]


# ── A1–A4, B1–B5: sửa tay ────────────────────────────────────────────────────────────────────────────────────

def apply_manual_decisions(cells: dict[str, Cell]) -> None:
    for cell_id in ACCEPT_PROPOSAL:
        accept_proposal(cells[cell_id])
    for cell_id, (message, accented, tasks) in MANUAL_SENTENCES.items():
        cell = cells[cell_id]
        cell.message, cell.accented, cell.tasks = message, accented, copy.deepcopy(tasks) if tasks else []
        cell.changes.append("A2–A4: câu viết tay" + ("" if tasks else ", Gemini gán nhãn"))
    for cell_id in KEEP_OLD_ACCENT:
        cells[cell_id].accented = latest(golden_and_training_paths.WRITTEN)[cell_id]["message_accented"]
        cells[cell_id].changes.append("A3: giữ bản có dấu cũ (bỏ bản Gemini sửa)")
    for cell_id in FORCE_ACCENTED:
        cells[cell_id].force_accented = True
        cells[cell_id].changes.append("A3: thêm query_context_accented (bản có dấu Gemini đã soát)")
    for cell_id, tasks in TASK_OVERRIDES.items():
        cells[cell_id].tasks = copy.deepcopy(tasks)
        cells[cell_id].changes.append("B1/B2: thay nhãn")
    for cell_id, merged in MERGE_TAIL.items():
        cells[cell_id].tasks = cells[cell_id].tasks[:1] + [copy.deepcopy(merged)]
        cells[cell_id].changes.append("B2: gộp các vế lọc thành 1 filter_sort")
    for cell_id, entities in MERGE_INTO_FIRST.items():
        cell = cells[cell_id]
        cell.tasks[0].setdefault("entities", {}).update(entities)
        cell.tasks = [task for task in cell.tasks if task["query_context"] != "tìm 2 người lớn nhé"]
        cell.changes.append("B2: gộp 'tìm 2 người lớn nhé' vào search_flight đầu")
    for cell_id, (intent, entities) in ADD_FIELDS.items():
        task = next(task for task in cells[cell_id].tasks if task["intent"] == intent)
        task.setdefault("entities", {}).update(copy.deepcopy(entities))
        cells[cell_id].changes.append(f"B3: thêm {sorted(entities)}")
    for cell_id, topic in TOPIC_FIXES.items():
        task = next(task for task in cells[cell_id].tasks if task["intent"] == PR)
        task["entities"]["topic_keyword"] = topic
        cells[cell_id].changes.append("B5: topic_keyword")


def apply_final_fixes(cells: dict[str, Cell]) -> None:
    for cell_id, topic in FINAL_TOPIC_FIXES.items():
        task = next(task for task in cells[cell_id].tasks if task["intent"] == PR)
        task["entities"]["topic_keyword"] = topic
        cells[cell_id].changes.append("vòng 2: topic_keyword")
    for cell_id, intent in FINAL_INTENT_FIXES.items():
        cells[cell_id].tasks[0]["intent"] = intent
        cells[cell_id].changes.append(f"vòng 2: intent → {intent}")
    for cell_id, adults in FINAL_ADULTS_FIXES.items():
        task = next(task for task in cells[cell_id].tasks if task["intent"] == SF)
        task["entities"]["adults"] = adults
        cells[cell_id].changes.append(f"vòng 2: adults → {adults} (thêm N người lớn)")


def accept_proposal(cell: Cell) -> None:
    proposal = latest(golden_and_training_paths.LABELED)[cell.id]["expected_output"]
    tasks = json.loads(json.dumps(proposal["tasks"], ensure_ascii=False))
    for old, new in DATE_FIXES.get(cell.id, {}).items():
        for task in tasks:
            for key in ("departure_date", "return_date"):
                if (task.get("entities") or {}).get(key) == old:
                    task["entities"][key] = new
    cell.tasks = tasks
    cell.changes.append("A1: nhận nhãn đề xuất" + (" + ngày dd/mm 2 chữ số" if cell.id in DATE_FIXES else ""))


# ── A5 / B2 / B4: viết lại + gán nhãn ───────────────────────────────────────────────────────────────────────

async def rewrite_and_label(cells: dict[str, Cell], offline: bool) -> None:
    rewrite_ids = [*DUP_TRAIN, *DUP_INSIDE, *REWRITE_INSTRUCTIONS]
    for cell_id in rewrite_ids:
        cells[cell_id].rewritten = True
    await rewrite_cells(cells, rewrite_ids, offline)
    to_label = rewrite_ids + [cell_id for cell_id, (_, _, tasks) in MANUAL_SENTENCES.items() if tasks is None]
    await label_cells(cells, to_label, offline)


async def rewrite_cells(cells: dict[str, Cell], rewrite_ids: list[str], offline: bool) -> None:
    train_text = {record["id"]: dataset_utils.chat_message(record) for record in dataset_utils.read_jsonl(golden_and_training_paths.TRAIN_6)}
    original = {cell_id: cells[cell_id].message for cell_id in rewrite_ids}
    avoid = {cell_id: [original[cell_id]] for cell_id in rewrite_ids}
    for cell_id, train_id in DUP_TRAIN.items():
        avoid[cell_id].append(train_text[train_id])
    for cell_id, partner in DUP_INSIDE.items():
        avoid[cell_id].append(cells[partner].message)
    outside, outside_text = outside_index()
    for _ in range(MAX_ATTEMPTS):
        cached = latest(golden_and_training_paths.REVIEW_REWRITES)
        pending = [cell_id for cell_id in rewrite_ids if not rewrite_done(cached.get(cell_id))]
        if not pending:
            break
        if offline:
            print(f"[offline] {len(pending)} ô chưa viết lại: {pending}")
            break
        print(f"[rewrite] viết lại {len(pending)} ô")
        results = await call_terra([cells[cell_id] for cell_id in pending], avoid)
        for cell_id in pending:
            row = rewrite_row(cells[cell_id], results.get(cell_id), cached.get(cell_id))
            dataset_utils.append_jsonl(golden_and_training_paths.REVIEW_REWRITES, row)
        _CACHE.pop(golden_and_training_paths.REVIEW_REWRITES, None)
        await accent_rewrites(cells, pending)
        check_rewrite_near_dups(cells, rewrite_ids, outside, outside_text, avoid)
    for cell_id in rewrite_ids:
        row = latest(golden_and_training_paths.REVIEW_REWRITES).get(cell_id)
        cell = cells[cell_id]
        if row and row["ok"]:
            cell.message, cell.accented = row["user_message"], row.get("accented_final") or row["message_accented"]
            cell.tasks = []
            cell.changes.append(f"A5/B2/B4: viết lại câu (lần {row['attempt']})")
        else:
            cell.message, cell.tasks = "", []
            cell.changes.append(f"viết lại thất bại: {(row or {}).get('problem', 'chưa chạy')}")


def rewrite_done(row: dict | None) -> bool:
    return row is not None and (row["ok"] or row["attempt"] >= MAX_ATTEMPTS)


async def call_terra(cells: list[Cell], avoid: dict[str, list[str]]) -> dict[str, build_golden_test_set.WrittenItem]:
    llm = llm_setup.openai_chat(build_golden_test_set.WRITE_MODEL, reasoning_effort=build_golden_test_set.WRITE_EFFORT,
                                timeout=build_golden_test_set.WRITE_TIMEOUT_S, max_retries=0)
    chain = llm.with_structured_output(build_golden_test_set.WrittenBatch, method="json_schema", include_raw=True)
    system = golden_and_training_paths.WRITE_PROMPT.read_text(encoding="utf-8") + (
        "\n\nVIẾT LẠI: mỗi ô có `avoid` (câu đã dùng — câu mới phải KHÁC HẲN về cách nói, cấu trúc, từ mở đầu, vẫn đúng "
        "requirement) và có thể có `instruction` (làm đúng chỉ dẫn này).")
    payload = []
    for cell in cells:
        item = {key: cell.skeleton[key] for key in ("id", "group", "requirement", "noisy", "difficulty", "current_time",
                                                    "current_filters", "chat_history", "policy_topics")}
        item["avoid"] = [f"Không được giống câu sau: «{text}»" for text in avoid[cell.id]]
        if cell.id in REWRITE_INSTRUCTIONS:
            item["instruction"] = REWRITE_INSTRUCTIONS[cell.id]
        payload.append(item)
    ensure_budget()
    messages = [("system", system), ("user", json.dumps(payload, ensure_ascii=False, indent=1))]
    result = await dataset_utils.with_retry(lambda: chain.ainvoke(messages), "review_write")
    build_golden_test_set.log_openai_usage("review_write", result["raw"], len(cells))
    return {item.id: item for item in (result["parsed"].items if result["parsed"] else [])}


def rewrite_row(cell: Cell, item, previous: dict | None) -> dict:
    attempt = (previous or {}).get("attempt", 0) + 1
    base = {"id": cell.id, "attempt": attempt, "model": build_golden_test_set.WRITE_MODEL}
    if item is None:
        return {**base, "ok": False, "problem": "thiếu trong kết quả"}
    message, accented = item.user_message.strip(), item.message_accented.strip()
    if vietnamese_accents.has_mark(message):
        accented = message                        # câu có dấu: bản có dấu không dùng (như golden_v2.written_row)
    if not message or not build_golden_test_set.same_letters(message, accented):
        return {**base, "ok": False, "problem": "bỏ dấu message_accented ≠ user_message", "user_message": message}
    return {**base, "ok": True, "problem": None, "user_message": message, "message_accented": accented}


async def accent_rewrites(cells: dict[str, Cell], cell_ids: list[str]) -> None:
    """Câu viết lại gõ không dấu → Gemini soát bản có dấu (như khâu accent của golden_v2)."""
    rows = latest(golden_and_training_paths.REVIEW_REWRITES)
    targets = [rows[cell_id] for cell_id in cell_ids
               if rows[cell_id]["ok"] and not vietnamese_accents.has_mark(rows[cell_id]["user_message"])]
    if not targets:
        return
    system = golden_and_training_paths.ACCENT_PROMPT.read_text(encoding="utf-8")
    payload = [{"id": row["id"], "user_message": row["user_message"], "message_accented": row["message_accented"]}
               for row in targets]
    ensure_budget()
    parsed, _ = await build_golden_test_set.call_gemini(build_golden_test_set.gemini_client(), system,
                                            json.dumps(payload, ensure_ascii=False, indent=1), "review_accent", len(targets))
    fixes = build_golden_test_set.by_id(parsed)
    for row in targets:
        after = (fixes.get(row["id"]) or {}).get("message_accented", "").strip()
        if after and after != row["message_accented"] and build_golden_test_set.same_letters(row["user_message"], after):
            dataset_utils.append_jsonl(golden_and_training_paths.REVIEW_REWRITES, {**row, "accented_final": after,
                                                        "accent_note": fixes[row["id"]].get("note")})
    _CACHE.pop(golden_and_training_paths.REVIEW_REWRITES, None)


def check_rewrite_near_dups(cells: dict[str, Cell], rewrite_ids: list[str], outside: dataset_utils.NearIndex,
                            outside_text: dict[str, str], avoid: dict[str, list[str]]) -> None:
    """Câu viết lại phải < 0.85 với mọi câu khác (trong bộ, kể cả câu viết lại khác; train / val / golden cũ / rag)."""
    rows = latest(golden_and_training_paths.REVIEW_REWRITES)
    final_text = {cell_id: cell.message for cell_id, cell in cells.items()}
    for cell_id in rewrite_ids:
        if rows.get(cell_id, {}).get("ok"):
            final_text[cell_id] = rows[cell_id]["user_message"]
    inside = dataset_utils.NearIndex([(cell_id, text) for cell_id, text in final_text.items() if text])
    for cell_id in rewrite_ids:
        row = rows.get(cell_id)
        if not row or not row["ok"]:
            continue
        hit = inside.nearest(row["user_message"], skip=cell_id) or outside.nearest(row["user_message"])
        if hit:
            source_text = final_text.get(hit[1]) or outside_text[hit[1]]
            avoid[cell_id].append(source_text)
            dataset_utils.append_jsonl(golden_and_training_paths.REVIEW_REWRITES, {**row, "ok": False, "problem": f"gần trùng {hit[0]} với {hit[1]}"})
    _CACHE.pop(golden_and_training_paths.REVIEW_REWRITES, None)


def outside_index() -> tuple[dataset_utils.NearIndex, dict[str, str]]:
    items = [("golden cũ " + row["id"], row["user_message"])
             for row in json.loads(golden_and_training_paths.GOLDEN_OLD.read_text(encoding="utf-8"))]
    items += [("rag_eval " + row["id"], row["question"]) for row in dataset_utils.read_jsonl(golden_and_training_paths.RAG_EVAL)]
    items += [("rag_eval_v2 " + row["id"], row["question"]) for row in dataset_utils.read_jsonl(golden_and_training_paths.RAG_EVAL_V2)]
    for split, path in (("train", golden_and_training_paths.TRAIN_6), ("val", golden_and_training_paths.VAL_6)):
        items += [(f"6_final {split} {record['id']}", dataset_utils.chat_message(record)) for record in dataset_utils.read_jsonl(path)]
    return dataset_utils.NearIndex(items), dict(items)


async def label_cells(cells: dict[str, Cell], cell_ids: list[str], offline: bool) -> None:
    system = build_golden_test_set.label_system_prompt()
    version = build_golden_test_set.text_sha(system)
    client = None
    for _ in range(MAX_ATTEMPTS):
        cached = latest(golden_and_training_paths.REVIEW_LABELS)
        pending = [cell_id for cell_id in cell_ids if cells[cell_id].message
                   and not label_done(cached.get(cell_id), cells[cell_id], version)]
        if not pending:
            break
        if offline:
            print(f"[offline] {len(pending)} ô chưa gán nhãn: {pending}")
            break
        print(f"[label] gán nhãn {len(pending)} ô")
        client = client or build_golden_test_set.gemini_client()
        await asyncio.gather(*(label_one(client, system, version, cells[cell_id], cached.get(cell_id))
                               for cell_id in pending))
        _CACHE.pop(golden_and_training_paths.REVIEW_LABELS, None)
    for cell_id in cell_ids:
        row = latest(golden_and_training_paths.REVIEW_LABELS).get(cell_id)
        cell = cells[cell_id]
        if row and row["ok"] and same_label(row, cell, version):
            cell.tasks = row["expected_output"]["tasks"]
            cell.changes.append(f"Gemini gán nhãn (lần {row['attempt']})")
        elif cell.message:
            cell.changes.append(f"gán nhãn lỗi: {'; '.join((row or {}).get('errors') or ['chưa chạy'])}")
            cell.tasks = []


def same_label(row: dict | None, cell: Cell, version: str) -> bool:
    return row is not None and row.get("prompt_sha") == version and row.get("user_message") == cell.message


def label_done(row: dict | None, cell: Cell, version: str) -> bool:
    return same_label(row, cell, version) and (row["ok"] or row["attempt"] >= MAX_ATTEMPTS)


async def label_one(client, system: str, version: str, cell: Cell, previous: dict | None) -> None:
    prompt = json.dumps([build_golden_test_set.label_input(cell.skeleton, cell.message)], ensure_ascii=False, indent=1)
    if cell.id in LABEL_HINTS:
        prompt += "\n\n" + LABEL_HINTS[cell.id]
    retry = same_label(previous, cell, version)
    if retry:
        prompt += "\n\nLần gán trước bị lỗi kiểm tra: " + "; ".join(previous["errors"]) + "\nHãy gán lại đúng quy tắc."
    ensure_budget()
    parsed, raw_error = await build_golden_test_set.call_gemini(client, system, prompt, "review_label", 1)
    item = build_golden_test_set.by_id(parsed).get(cell.id)
    base = {"id": cell.id, "attempt": previous["attempt"] + 1 if retry else 1, "prompt_sha": version,
            "user_message": cell.message, "model": build_golden_test_set.GEMINI_MODEL}
    if item is None or not isinstance(item.get("expected_output"), dict):
        dataset_utils.append_jsonl(golden_and_training_paths.REVIEW_LABELS, {**base, "ok": False, "errors": [raw_error or "thiếu / sai JSON"]})
        return
    trial = copy.copy(cell)
    trial.tasks = item["expected_output"].get("tasks") or []
    errors = row_errors(to_row(trial))
    required = REQUIRED_INTENTS.get(cell.id)
    if required and [task.get("intent") for task in trial.tasks] != required:
        errors.append(f"intent phải là {required} (quyết định duyệt)")
    dataset_utils.append_jsonl(golden_and_training_paths.REVIEW_LABELS, {**base, "ok": not errors, "errors": errors, "note": item.get("note"),
                                              "expected_output": item["expected_output"]})


# ── dựng dòng + kiểm ─────────────────────────────────────────────────────────────────────────────────────────

def to_row(cell: Cell) -> dict:
    tasks = copy.deepcopy(cell.tasks)
    for task in tasks:                  # bản có dấu cắt theo độ dài query_context → cũng mất dấu câu cuối
        task["query_context"] = END_PUNCTUATION.sub("", task["query_context"])
    row = build_golden_test_set.golden_row(cell.skeleton, cell.message, cell.accented or cell.message, {"tasks": tasks})
    if cell.force_accented and cell.message:
        row["query_context_accented"] = [dataset_utils.slice_accented(cell.message, cell.accented, task["query_context"])
                                         for task in tasks]
    if not cell.message or not cell.tasks:
        row["user_message"] = ""                  # ô chưa xong (câu lỗi / chưa có nhãn) → để trống, không tính đã điền
        row["expected_output"] = {"tasks": []}
        row.pop("query_context_accented", None)
    return row


def row_errors(row: dict) -> list[str]:
    if not row["user_message"]:
        return ["ô trống"]
    if None in (row.get("query_context_accented") or []):
        return ["không cắt được query_context có dấu"]
    try:
        return build_golden_test_set.check_test_errors(row) + label_rules.rule_violations(dataset_utils.golden_as_record(row))
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        return [f"nhãn sai cấu trúc: {error}"]


def validate_all(rows: list[dict]) -> dict[str, list[str]]:
    """Mục C1: check_golden_test chạy 1 lần trên cả file (đúng cách người dùng chạy) + label_rules từng dòng."""
    temp = golden_and_training_paths.TEST_V2_DIR / "_check_all.json"
    dataset_utils.write_json(temp, rows)
    output = io.StringIO()
    argv = sys.argv
    try:
        sys.argv = ["check_test", str(temp)]
        with contextlib.redirect_stdout(output):
            check_golden_test.main()
    finally:
        sys.argv = argv
        temp.unlink(missing_ok=True)
    errors: dict[str, list[str]] = {}
    for line in output.getvalue().splitlines():
        if line.startswith("  G") and ": " in line:
            cell_id, _, message = line.strip().partition(": ")
            errors.setdefault(cell_id, []).append(f"check_test: {message}")
    for row in rows:
        if not row["user_message"]:
            errors.setdefault(row["id"], []).append("ô trống")
            continue
        if not row["expected_output"]["tasks"]:
            errors.setdefault(row["id"], []).append("chưa có nhãn")
            continue
        for problem in label_rules.rule_violations(dataset_utils.golden_as_record(row)):
            errors.setdefault(row["id"], []).append(f"rules_v4: {problem}")
    return errors


# ── xuất ─────────────────────────────────────────────────────────────────────────────────────────────────────

def write_changes(before: dict[str, Cell], cells: dict[str, Cell], rows: list[dict], errors: dict) -> None:
    by_id = {row["id"]: row for row in rows}
    lines = ["# Thay đổi golden_test_v2 theo quyết định duyệt", "",
             f"{datetime.now():%d/%m/%Y %H:%M} · nguồn: golden_v2_review_decisions.md · "
             f"{sum(1 for cell in cells.values() if cell.changes)} ô sửa · {len(errors)} ô còn lỗi kiểm tra · "
             "sha256 CHƯA khoá.", ""]
    rewritten = [cell for cell in cells.values() if cell.rewritten]
    lines += ["## Ô viết lại (chờ duyệt nhanh)", "", "| ô | câu cũ | câu mới | nhãn |", "|---|---|---|---|"]
    for cell in rewritten:
        lines.append(f"| {cell.id} | {before[cell.id].message} | {cell.message or '(lỗi)'} | "
                     f"{tasks_text(by_id[cell.id]['expected_output']['tasks'])} |")
    lines += ["", "## Mọi ô sửa (trước → sau)", ""]
    for cell_id, cell in cells.items():
        if not cell.changes:
            continue
        old = before[cell_id]
        lines += [f"### {cell_id} · {cell.skeleton['group']} — {'; '.join(cell.changes)}"]
        if old.message != cell.message:
            lines += [f"- câu: «{old.message or '(trống)'}» → «{cell.message or '(trống)'}»"]
        lines += [f"- trước: {tasks_text(old.tasks)}", f"- sau: {tasks_text(by_id[cell_id]['expected_output']['tasks'])}"]
        if by_id[cell_id].get("query_context_accented"):
            lines.append(f"- query_context có dấu: {by_id[cell_id]['query_context_accented']}")
        if cell_id in errors:
            lines.append(f"- ⚠ còn lỗi: {'; '.join(errors[cell_id])}")
        lines.append("")
    golden_and_training_paths.CHANGES_V2.write_text("\n".join(lines), encoding="utf-8")


def tasks_text(tasks: list[dict]) -> str:
    parts = [f"`{task.get('intent')}` «{task.get('query_context')}» "
             f"`{json.dumps(task.get('entities') or {}, ensure_ascii=False)}`" for task in tasks]
    return " · ".join(parts) or "(trống)"


def build_stats(rows: list[dict], errors: dict) -> dict:
    filled = [row for row in rows if row["user_message"]]
    typing = Counter()
    for row in filled:
        style = row["requirement"].split("kiểu gõ:")[-1].strip() if "kiểu gõ:" in row["requirement"] else None
        typing["có dấu" if not row["noisy"] else (style or "noisy (không ghi kiểu)")] += 1
    inside = dataset_utils.NearIndex([(row["id"], row["user_message"]) for row in filled])
    near_inside = sum(1 for row in filled if inside.nearest(row["user_message"], skip=row["id"]))
    return {"stage": "sau áp duyệt 01/12/2026", "filled": len(filled), "total": len(rows),
            "cells_with_errors": len(errors),
            "group": Counter(row["group"] for row in filled), "difficulty": Counter(row["difficulty"] for row in filled),
            "typing": typing, "unaccented_messages": sum(1 for row in filled if not vietnamese_accents.has_mark(row["user_message"])),
            "with_query_context_accented": sum(1 for row in filled if row.get("query_context_accented")),
            "tasks_per_row": Counter(len(row["expected_output"]["tasks"]) for row in filled),
            "intents": Counter(task["intent"] for row in filled for task in row["expected_output"]["tasks"]),
            "policy_topics": Counter(topic for row in filled for topic in row.get("policy_topics") or []),
            "near_dup_inside_cells": near_inside}


def near_dup_report(rows: list[dict]) -> dict[str, dict[str, list[str]]]:
    """MỌI câu gần trùng của từng ô (không chỉ câu đầu). blocking: trùng trong bộ / 6_final train / val (trừ ô A5 giữ
    với val); noted: golden cũ, rag_eval, rag_eval_v2, val của ô A5 giữ → ghi card, không chặn."""
    filled = [row for row in rows if row["user_message"]]
    inside = dataset_utils.NearIndex([(row["id"], row["user_message"]) for row in filled])
    outside, _ = outside_index()
    report = {"blocking": {}, "noted": {}}
    for row in filled:
        for score, source in inside.matches(row["user_message"], skip=row["id"]):
            report["blocking"].setdefault(row["id"], []).append(f"{score} với {source} (trong bộ)")
        for score, source in outside.matches(row["user_message"]):
            blocking = source.startswith(BLOCKING_SOURCES) and not (
                row["id"] in KEPT_OUTSIDE_DUPS and source.startswith("6_final val"))
            report["blocking" if blocking else "noted"].setdefault(row["id"], []).append(f"{score} với {source}")
    return report


def lock(rows: list[dict], errors: dict, near_dups: dict) -> None:
    """Khoá: chỉ khi đủ 400 ô, 0 lỗi kiểm, 0 gần trùng (trừ ô A5 giữ). In sha256 để chép vào paths.GOLDEN_V2_SHA256."""
    filled = sum(1 for row in rows if row["user_message"])
    if errors or near_dups["blocking"] or filled != len(rows):
        sys.exit("KHÔNG khoá: còn lỗi kiểm / gần trùng / ô trống.")
    sha = dataset_utils.sha256_of(golden_and_training_paths.GOLDEN_V2)
    write_card(sha, near_dups)
    dataset_utils.update_run_config(golden_and_training_paths.GOLDEN_V2_CONFIG, "4_lock", {"golden_test_v2_sha256": sha, "sha256_locked": True},
                             {"golden_test_v2": golden_and_training_paths.GOLDEN_V2, "card": golden_and_training_paths.GOLDEN_V2_CARD})
    print(f"ĐÃ KHOÁ golden_test_v2.json sha256 {sha} → ghi vào paths.GOLDEN_V2_SHA256; card {golden_and_training_paths.GOLDEN_V2_CARD.name}")


def write_card(sha: str, near_dups: dict) -> None:
    stats = json.loads(golden_and_training_paths.STATS_V2.read_text(encoding="utf-8"))
    config = json.loads(golden_and_training_paths.GOLDEN_V2_CONFIG.read_text(encoding="utf-8"))
    costs = {stage: usage.cost(build_golden_test_set.prices())["tổng"] for stage, usage in build_golden_test_set.usage_by_stage().items()}

    def counter(name: str) -> str:
        return ", ".join(f"{key} {value}" for key, value in sorted(stats[name].items(), key=lambda item: -item[1]))

    lines = [
        "# golden_test_v2 — bộ test extract_intent (400 câu)", "",
        f"- File: `data/finetune/v4/test_v2/golden_test_v2.json` · **sha256 `{sha}`** (khoá {datetime.now():%d/%m/%Y})",
        "- Định dạng: như golden_test cũ (id, group, requirement, noisy, current_time, current_filters, chat_history, "
        "user_message, expected_output) + difficulty, policy_topics; câu gõ không dấu có `query_context_accented` "
        "(query_context giữ nguyên văn để chấm qc, bản có dấu để chấm qc_accent).",
        "- Không sửa nữa. 7_final (train v4) phải lọc gần trùng ≥ 0.85 theo bộ này.", "",
        "## Nguồn", "",
        f"- Khung 400 ô: `golden_test_v2_skeleton.json` sha256 `{golden_and_training_paths.SKELETON_SHA256}` (13 nhóm, độ khó 80/200/120, "
        "chủ đề chính sách; sửa 5 ô khứ hồi 01/12/2026).",
        f"- Viết câu: {build_golden_test_set.WRITE_MODEL} (reasoning_effort {build_golden_test_set.WRITE_EFFORT}), prompt "
        "`scripts/extract_model/prompts/golden_write_prompt.md` — thấy requirement, không gán nhãn.",
        f"- Soát dấu câu không dấu: {build_golden_test_set.GEMINI_MODEL} (thinking_level {build_golden_test_set.GEMINI_THINKING}), "
        "`golden_accent_prompt.md`; bản sửa phải bỏ dấu ra đúng câu gốc.",
        f"- Gán nhãn: {build_golden_test_set.GEMINI_MODEL} (thinking_level {build_golden_test_set.GEMINI_THINKING}), `golden_label_prompt.md` (luật "
        f"train 6_final + 8 ví dụ golden cũ {', '.join(build_golden_test_set.FEW_SHOT_IDS)}) — KHÔNG thấy requirement. "
        "query_context_accented cắt bằng code từ bản có dấu.",
        f"- Chấm câu khớp requirement: {build_golden_test_set.GEMINI_MODEL}, `golden_requirement_prompt.md` (match / warn_style).",
        "- Không dùng gpt-5.6-luna (model được đánh giá) ở bất kỳ khâu nào.", "",
        "## Quy trình kiểm / duyệt", "",
        "1. Code: bỏ dấu message_accented = user_message; check_test + `rules_v4.rule_violations` (bản chép build_v3, "
        "sửa đếm trẻ); lỗi → gán lại nhãn ≤ 2 lần (không viết lại câu).",
        "2. Gần trùng ≥ 0.85 (sau bỏ dấu) với: chính bộ, golden cũ, rag_eval, rag_eval_v2, 6_final train / val.",
        "3. Người duyệt `review_v2.md` → `golden_v2_review_decisions.md` (A: ô có cờ, B: lệch quy ước train) + chốt "
        "vòng 2; áp bằng `apply_review.py` (sửa tay, Terra viết lại câu kèm câu cần tránh, Gemini gán nhãn lại). "
        "Trước → sau: `changes_v2.md`.",
        "4. Kiểm cuối: check_test + rules_v4 = 0 lỗi; gần trùng ≥ 0.85 (MỌI câu trùng của từng ô): trong bộ = 0, "
        "6_final train = 0, 6_final val = 0 (trừ ô người duyệt giữ theo A5); trùng golden cũ / rag_eval ghi dưới đây.",
        "5. Quy ước chốt khi duyệt: lọc nói cùng vế tìm vé → gộp vào search_flight; không 2 task filter_sort cho các vế "
        "lọc liền nhau; sort đi kèm tìm vé mới → search_flight; ngày dd/mm 2 chữ số; ngày tương đối / thiếu tháng → "
        "reset departure_date; 'thêm N người lớn' → adults = (đang có, mặc định 1) + N; làm visa hộ / đổi tiền / thuê "
        "xe → out_of_scope; topic_keyword có dấu, không mã sân bay; query_context không gồm dấu câu cuối.", "",
        "## Thống kê", "",
        f"- {stats['filled']}/{stats['total']} câu · không dấu hoàn toàn {stats['unaccented_messages']} · có "
        f"query_context_accented {stats['with_query_context_accented']}",
        f"- Nhóm: {counter('group')}", f"- Độ khó: {counter('difficulty')}", f"- Kiểu gõ: {counter('typing')}",
        f"- Số task / câu: {counter('tasks_per_row')}", f"- Intent (task): {counter('intents')}",
        f"- Chủ đề chính sách ({len(stats['policy_topics'])}): {counter('policy_topics')}", "",
        "## Gần trùng được giữ (không chặn khoá)", "",
        *[f"- {cell_id}: {'; '.join(hits)}" for cell_id, hits in sorted(near_dups["noted"].items())], "",
        "## Chi phí (USD, cận trên — token cache tính giá thường)", "",
        *[f"- {stage}: {cost:.4f}" for stage, cost in costs.items()],
        f"- Tổng: {sum(costs.values()):.4f}", "",
        "## run_config", "",
        f"Chi tiết model / tham số / sha256 prompt từng khâu: `run_config.json` (các mục {', '.join(config)}).", ""]
    golden_and_training_paths.GOLDEN_V2_CARD.write_text("\n".join(lines), encoding="utf-8")


# ── chi phí ──────────────────────────────────────────────────────────────────────────────────────────────────

def review_spent() -> float:
    return sum(usage.cost(build_golden_test_set.prices())["tổng"] for stage, usage in build_golden_test_set.usage_by_stage().items()
               if stage.startswith("review_"))


def ensure_budget() -> None:
    spent = review_spent()
    if spent >= REVIEW_BUDGET_USD:
        raise BudgetExceeded(f"bước áp duyệt đã tiêu {spent:.4f} USD ≥ trần {REVIEW_BUDGET_USD} USD")


if __name__ == "__main__":
    main()
