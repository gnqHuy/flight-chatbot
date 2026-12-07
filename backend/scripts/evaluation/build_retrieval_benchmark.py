"""
scripts/evaluation/build_retrieval_benchmark.py — BƯỚC 2.2 bộ đánh giá truy xuất rag_eval_v2: chốt danh sách câu (phần A–D) rồi viết
lại câu hỏi theo giọng người dùng bằng LLM.

    python -m scripts.evaluation.build_retrieval_benchmark plan      # CHỈ ĐỌC: chốt danh sách + gán kiểu viết + in prompt mẫu + ước chi phí
    python -m scripts.evaluation.build_retrieval_benchmark rewrite   # GỌI OPENAI (REWRITE_MODEL) — chỉ chạy sau khi người dùng duyệt chi phí

plan đọc faq_mapping.jsonl + cross_airline_pairs.jsonl (bước 2.1b, map_faq_answer_chunks) và Qdrant KB_COLLECTION (scroll
payload — kiểm vắng mặt phần D); ghi rag_eval_v2_plan.json + plan_report.md. Không gọi LLM, không nạp model.
  A — phần A của 2.1b; câu cẩm nang VJ: bỏ câu không về chuyến bay / dịch vụ hãng (GUIDE_DROP_RULES), bỏ câu trùng ý,
      tối đa GUIDE_MAX câu (câu về chuyến bay trước câu visa du lịch); bù bằng câu trang FAQ VJ cùng topic (seed 42).
  B — 45 câu trong phần A, ~23 VJ / 22 VN, theo nhóm hay gặp PART_B_PRIORITIES; 4 biến thể / câu.
  C — cặp VJ × VN chấm tay (C_PAIRS, C_DROPPED): giữ cặp mà 1 câu chung trả lời được bằng đáp án của cả hai.
  D — D_CANDIDATES: câu khách có thể hỏi mà kho không có; tìm từ khoá trên mọi chunk (text + tiêu đề + section, có dấu
      và bỏ dấu) — có chunk chứa từ khoá → loại câu.
Kiểu viết gán bằng code (seed 42): A / D 50 % co_dau, 20 % khong_dau, 15 % viet_tat, 15 % sai_chinh_ta (A cân theo
hãng); B 4 kiểu / câu gốc; C xen kẽ co_dau / khong_dau.
rewrite: LLM chỉ thấy câu gốc, tên hãng, kiểu viết (KHÔNG thấy câu trả lời / chunk). Kiểm bằng code (check_question):
overlap từ nội dung với câu gốc (bỏ dấu, bỏ tên hãng / từ dừng) > 0.5; kiểu khong_dau không được có dấu, co_dau phải có
dấu; A / B phải nhắc đúng hãng, C không được nêu đúng 1 hãng; 4 biến thể B không được gần trùng nhau. Sai → gọi lại
(tối đa 2 lần, kèm ghi chú lỗi), vẫn sai → needs_manual. Chi phí thực > 1,5 × ước tính → dừng, ghi phần đã có.
Ghi rag_eval_v2_draft.jsonl, review_sample.md (60 câu, seed 42), rewrite_report.md.
"""
import argparse
import asyncio
import json
import math
import random
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date

from pydantic import BaseModel

from app.ai_orchestrator.rag.qdrant_store import COLLECTION_NAME, get_client
from scripts.paths import BACKEND

OUT_DIR = BACKEND.parent.parent / "thesis_eval_export_20261130" / "rag_eval_v2"
MAPPING = OUT_DIR / "faq_mapping.jsonl"
OLD_PAIRS = OUT_DIR / "cross_airline_pairs.jsonl"
PLAN = OUT_DIR / "rag_eval_v2_plan.json"

SEED = 42
REWRITE_MODEL = "gpt-5.6-luna"       # người dùng chọn 30/11/2026 (effort "none", structured output strict=False)
BATCH_SIZE = 10                      # câu gốc / lần gọi
CONCURRENCY = 4
OVERLAP_MAX = 0.5                    # tỉ lệ từ nội dung câu mới có trong câu gốc; vượt → gọi lại
MAX_RETRIES = 2
COST_GUARD = 1.5                     # chi phí thực > 1.5 × ước tính → dừng
RETRY_SHARE_ESTIMATE = 0.4           # ước ~40 % câu phải gọi lại (câu FAQ ngắn, nhiều thuật ngữ khó tránh)
OUTPUT_TOKENS_PER_QUESTION = 45      # câu ~25 từ tiếng Việt + vỏ JSON

GUIDE_MAX = 25                       # tối đa câu cẩm nang VJ trong phần A
PART_A_PER_AIRLINE = 165             # chỉ tiêu phần A / hãng (bước 2.1b)
TOPIC_CAP = 20                       # giữ giới hạn ≤ 20 câu / topic / hãng của 2.1b khi bù
PART_B_PER_AIRLINE = {"VJ": 23, "VN": 22}
PART_A_STYLE_SHARE = (("co_dau", 0.50), ("khong_dau", 0.20), ("viet_tat", 0.15), ("sai_chinh_ta", 0.15))
PART_B_STYLES = ("co_dau", "khong_dau", "viet_tat", "sai_chinh_ta")
PART_C_STYLES = ("co_dau", "khong_dau")
AIRLINE_NAMES = {"VJ": "Vietjet", "VN": "Vietnam Airlines"}
FREQUENT_TOPICS = ("hành lý xách tay", "hành lý ký gửi", "mua thêm hành lý", "hoàn vé", "đổi vé / đổi chuyến",
                   "check-in & giờ đóng quầy", "giấy tờ tùy thân", "trẻ em & em bé", "phụ nữ mang thai & sức khỏe",
                   "vật phẩm đặc biệt")

# sửa topic tay (người dùng 30/11/2026) — luật từ khoá 2.1b gán nhầm
TOPIC_FIXES = {"VN-203": "trẻ em & em bé", "VJ-136": "bảo hiểm", "VN-249": "vật phẩm đặc biệt",
               "VN-250": "vật phẩm đặc biệt"}

# câu cẩm nang VJ không về chuyến bay / dịch vụ hãng → bỏ (người dùng: đường đi, quận huyện, ăn chơi, mẹo du lịch)
GUIDE_DROP_RULES = (
    (r"quận|bến xe|đường đi|di chuyển từ|ăn gì|chơi gì|khách sạn", "đường đi / địa điểm quanh sân bay"),
    (r"mạng xã hội", "mẹo du lịch thuần tuý (đăng ảnh thẻ lên máy bay)"),
    (r"giá rẻ|rẻ hơn", "mẹo săn vé rẻ, không phải quy định của hãng"),
    (r"có khó không", "hỏi ý kiến chủ quan (khó / dễ), không có đáp án quy định"),
)
# câu cẩm nang về visa / nhập cảnh nước ngoài: thông tin du lịch, không phải dịch vụ hãng → xếp sau khi giới hạn 25
GUIDE_VISA = re.compile(r"visa|passport|e-arrival|nhập cảnh|hàn quốc|bali|singapore", re.I)
# câu cẩm nang trùng ý câu đã chọn: tập từ nội dung chỉ khác ĐÚNG 1 từ, từ đó không phải số / tên riêng. Không dùng
# Jaccard: lượt đầu gộp nhầm câu khác đúng chi tiết quyết định đáp án (phí visa Nhật / Bali, vali size 24 / 28)
GUIDE_DUPLICATE_MAX_DIFF = 1
# trang FAQ VJ ngách — không dùng làm câu BÙ (lượt đầu bù "giấy tờ khi ra ngân hàng" cho câu giấy tờ đi máy bay):
# đổi ngoại tệ, quyền riêng tư dữ liệu, trung chuyển Almaty (đường bay châu Âu — đã 13 câu trong phần A của 2.1b)
NICHE_PAGES = re.compile(r"ngoai-te|quyen-rieng-tu|duong-bay-chau-au", re.I)
NEAR_DUPLICATE_RATIO = 0.85          # báo cáo cặp câu gần trùng trong phần A (cùng hãng) để người dùng quyết
# người dùng 30/11/2026: cặp gần trùng CÙNG ĐÁP ÁN → bỏ 1 câu (13 cặp chỉ khác địa danh giữ cả hai)
NEAR_DUP_DROPS = {"VJ-009": "cùng đáp án VJ-008 (giữ thẻ lên tàu bay ở Almaty) — giữ VJ-008",
                  "VJ-087": "cùng đáp án VJ-088 (vé Business = Skyboss vào phòng chờ) — giữ VJ-088 (Skyboss)"}
# người dùng 30/11/2026: trang trung chuyển Almaty ≤ 3 câu (khác ý nhau nhất), trang VJ khác ≤ 10 câu. Chỉ áp cho VJ:
# câu VN đều thuộc 1 trang FAQ (support/faq#<nhóm>, 16 nhóm có câu) — ≤ 10 / nhóm chỉ còn tối đa 139 < 165 câu
ALMATY_PAGE = re.compile(r"duong-bay-chau-au", re.I)
ALMATY_CAP = 3
PAGE_CAP = 10

# phần B: nhóm câu hay gặp (người dùng 30/11/2026), lấy lần lượt từng nhóm; câu ít gặp bị loại
PART_B_PRIORITIES = (
    ("chất lỏng", r"chất lỏng"),
    ("hành lý xách tay (kg, kích thước)", r"xách tay|vali size|kích thước"),
    ("hành lý ký gửi miễn cước", r"miễn cước|bao gồm hành lý|23 ?kg"),
    ("mua thêm hành lý", r"mua (thêm )?hành lý|hành lý trả trước|gói hành lý"),
    ("hoàn vé khi không bay", r"hoàn vé|không đi được|hủy vé|huỷ vé"),
    ("đổi ngày bay", r"đổi (ngày|vé|chuyến|hành trình)|thay đổi (đặt chỗ|hành trình|chuyến bay)"),
    ("giờ đóng quầy / đến sân bay trước bao lâu", r"đóng quầy|trước bao lâu|muộn nhất|có mặt"),
    ("mất CCCD / giấy tờ thay thế", r"cccd|cmnd|căn cước|giấy tờ tùy thân|hộ chiếu"),
    ("trẻ em đi một mình", r"một mình"),
    ("em bé dưới 2 tuổi", r"dưới 2 tuổi|sơ sinh|em bé|infant"),
    ("phụ nữ mang thai", r"mang thai"),
    ("thú cưng", r"thú cưng|thú nuôi"),
    ("xe lăn", r"xe lăn"),
)
PART_B_EXCLUDE = {"VN-249", "VN-250", "VN-229", "VJ-106", "VJ-136"}   # người dùng: câu ít gặp
# nhãn nhóm sửa tay (người dùng 30/11/2026) — từ khoá kéo nhầm nhóm
PART_B_GROUP_FIXES = {"VJ-257": "giấy tờ", "VN-253": "vật phẩm đặc biệt / trẻ em", "VN-240": "mua thêm hành lý"}
# khoảng trống của kho phát hiện khi chọn phần B (ghi vào rewrite_report.md)
KB_GAPS = ('Kho không có câu FAQ nào về sạc dự phòng / pin lithium (cả VJ lẫn VN) — nhóm "sạc dự phòng" của phần B '
           "bị bỏ.",)

# phần C — chấm tay 30/11/2026 (Claude, người dùng duyệt): giữ cặp mà MỘT câu chung trả lời được bằng đáp án của cả hai
C_PAIRS: tuple[tuple[str, str, str], ...] = (
    ("VJ-035", "VN-153", "cùng hỏi: bị tai nạn ở nước ngoài thì làm gì (bảo hiểm du lịch của hãng)"),
    ("VJ-051", "VN-209", "cùng hỏi: giá vé trẻ em tính thế nào"),
    ("VJ-138", "VN-216", "cùng hỏi: những đồ không được mang lên máy bay"),
    ("VJ-028", "VN-145", "cùng hỏi: không cư trú ở Việt Nam có mua bảo hiểm du lịch của hãng được không"),
    ("VJ-200", "VN-278", "cùng hỏi: đặt dịch vụ xe lăn có check-in online được không"),
    ("VJ-075", "VN-190", "cùng hỏi: đặt trước suất ăn được không"),
    ("VJ-231", "VN-204", "cùng hỏi: phụ nữ mang thai đi máy bay cần giấy tờ gì"),
    ("VJ-130", "VN-137", "cùng hỏi: yêu cầu bồi thường bảo hiểm thế nào"),
    ("VJ-072", "VN-119", "cùng hỏi: đổi chuyến thì chỗ ngồi đã đặt trước xử lý ra sao"),
    ("VJ-071", "VN-244", "cùng hỏi: mua thêm hành lý ký gửi tại sân bay"),
    ("VJ-054", "VN-303", "cùng hỏi: thanh toán online xong thì nhận / kiểm tra vé ở đâu"),
    ("VJ-142", "VN-219", "cùng hỏi: tiêu chuẩn hành lý xách tay"),
    ("VJ-077", "VN-234", "cùng hỏi: phải mua thêm hành lý trước giờ bay bao lâu"),
    # ghép lại (thay cặp cũ khác ý) / thêm từ ứng viên điểm ≥ 0.5 ngoài 30 cặp cũ
    ("VJ-189", "VN-273", "ghép lại: cùng hỏi những chuyến bay nào check-in online được"),
    ("VJ-206", "VN-274", "ghép lại: cùng hỏi check-in online không được thì làm sao"),
    ("VJ-203", "VN-270", "thêm: check-in online xong ra sân bay có phải qua quầy không"),
    ("VJ-017", "VN-140", "thêm: bảo hiểm du lịch có chi trả hoạt động thể thao không"),
    ("VJ-036", "VN-143", "thêm: quyền lợi của bảo hiểm du lịch hãng bán"),
    ("VJ-069", "VN-117", "ghép lại: chọn chỗ ngồi trước có mất phí không"),
    ("VJ-074", "VN-238", "ghép lại: mua thêm hành lý ký gửi trước chuyến bay (online)"),
    ("VJ-139", "VN-260", "ghép lại: mất hành lý ký gửi thì được bồi thường / khiếu nại thế nào"),
    ("VJ-098", "VN-170", "thêm: trẻ em đi máy bay một mình được không, quy định ra sao"),
    ("VJ-212", "VN-168", "thêm: mang thú cưng lên khoang hành khách được không"),
)
C_DROPPED = {
    ("VJ-188", "VN-273"): "điểm 0,91 nhưng khác ý (web check-in là gì / chuyến nào check-in online) → ghép lại VJ-189 + VN-273",
    ("VJ-206", "VN-275"): "khác ý (vì sao không check-in online được / cách check-in) → ghép lại VJ-206 + VN-274",
    ("VJ-189", "VN-271"): "điểm 0,67 nhưng khác ý (chuyến nào check-in online / quên check-in) → VJ-189 ghép VN-273",
    ("VJ-258", "VN-195"): "khác ý (có được đi không cùng cha mẹ / giấy tờ của người đi cùng)",
    ("VJ-139", "VN-158"): "VN-158 hẹp hơn (bị móc trộm đồ, cần giấy tờ gì) → ghép lại VJ-139 + VN-260",
    ("VJ-256", "VN-218"): "khác ý (đồ cấm trong xách tay / số kiện xách tay)",
    ("VJ-265", "VN-383"): "khác ý; VJ-265 là câu cẩm nang về đường đi (bị loại khỏi phần A)",
    ("VJ-160", "VN-300"): "khác ý (huỷ giao dịch đã thanh toán / thanh toán trả sau)",
    ("VJ-259", "VN-173"): "khác ý (giấy tờ trẻ sơ sinh / giấy tờ trẻ đi một mình)",
    ("VJ-063", "VN-269"): "khác ý (hãng đổi lịch bay / khách đổi chuyến sau check-in)",
    ("VJ-253", "VN-199"): "khác ý (giấy tờ nhập cảnh Hàn Quốc / giấy tờ thay hộ chiếu)",
    ("VJ-181", "VN-301"): "VN-301 chỉ nói thanh toán trả sau — hẹp hơn câu VJ",
    ("VJ-069", "VN-116"): "VN-116 hỏi vị trí ghế → ghép lại VJ-069 + VN-117 (có mất phí không)",
    ("VJ-074", "VN-235"): "VN-235 hẹp hơn (một số chặng) → ghép lại VJ-074 + VN-238",
    ("VJ-086", "VN-117"): "khác ý (Skyboss có được chọn chỗ / phí chọn chỗ)",
    ("VJ-144", "VN-217"): "khác ý (chất lỏng trong ký gửi / danh sách đồ cấm xách tay được ký gửi)",
    ("VJ-101", "VN-114"): "khác ý (nối chuyến là gì / lỡ nối chuyến do huỷ chuyến)",
}

# phần D — câu khách có thể hỏi THẬT về chính sách / dịch vụ bay mà kho không có (người dùng 30/11/2026, lần 2). Kiểm
# vắng mặt bằng từ khoá trên mọi chunk; có chunk chứa từ khoá → loại. Thứ tự = ưu tiên (4 câu người dùng giữ đứng đầu).
D_CANDIDATES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("VJ", "Mang xe điện cân bằng lên máy bay Vietjet được không?", ("xe điện cân bằng", "hoverboard", "segway")),
    ("VN", "Vietnam Airlines có giảm giá vé cho cựu chiến binh không?", ("cựu chiến binh",)),
    ("BL", "Jetstar có cho hoàn vé không?", ("jetstar",)),
    ("TR", "Scoot có bán suất ăn trên máy bay không?", ("scoot",)),
    ("VJ", "Mang máy tạo oxy cá nhân lên máy bay Vietjet được không?", ("máy tạo oxy", "tạo oxy", "poc")),
    ("VN", "Bay Vietnam Airlines có được mang máy tạo oxy cá nhân không?", ("máy tạo oxy", "tạo oxy", "poc")),
    # từ khoá dài: "nôi" / "súng" bỏ dấu thành "noi" / "sung" khớp "nội, nối" / "bổ sung" (lượt 2: 1821 / 223 chunk)
    ("VN", "Chuyến nội địa của Vietnam Airlines có nôi cho em bé không?",
     ("nôi em bé", "nôi cho em bé", "nôi trẻ em", "bassinet", "giường nằm cho em bé")),
    ("VJ", "Vận động viên mang súng thể thao đi thi đấu thì bay Vietjet thế nào?",
     ("súng thể thao", "súng săn", "súng thi đấu")),
    ("VJ", "Bay Vietjet có được mang máy trợ thở CPAP không?", ("cpap", "máy trợ thở")),
    ("VJ", "Khách quá khổ người bay Vietjet có phải mua thêm ghế không?", ("béo phì", "quá khổ người", "ngoại cỡ",
                                                                         "mua thêm ghế")),
    ("VJ", "Vietjet có giảm giá vé cho sinh viên không?", ("sinh viên",)),
    ("VJ", "Bay Vietjet mang theo máy hút sữa được không?", ("máy hút sữa", "hút sữa")),
    ("VJ", "Vietjet có vận chuyển tro cốt người thân không?", ("tro cốt", "hài cốt")),
    ("VN", "Vietnam Airlines có hỗ trợ khách dị ứng đậu phộng không?", ("dị ứng", "đậu phộng")),
    ("VN", "Vietnam Airlines có giảm giá vé cho giáo viên không?", ("giáo viên",)),
    ("VN", "Bay Vietnam Airlines có được mang máy trợ thính không?", ("máy trợ thính", "trợ thính")),
    ("VN", "Vietnam Airlines có vận chuyển nội tạng hiến tặng không?", ("nội tạng", "hiến tạng")),
    ("VN", "Bay Vietnam Airlines mang theo máy hút sữa được không?", ("máy hút sữa", "hút sữa")),
    ("VN", "Vietnam Airlines có vận chuyển tro cốt người thân không?", ("tro cốt", "hài cốt")),
)
# người dùng loại 30/11/2026: không phải câu khách hỏi thật về chính sách / dịch vụ bay, hoặc là câu tìm vé (không qua
# truy xuất) — chỉ ghi vào báo cáo
D_REMOVED_BY_USER = ("cầu hôn", "PS5", "cực quang", "Bắc Cực", "nhật thực", "World Cup", "buồng lái", "tiệc cưới",
                     "combo concert", "vé thứ 7 tuần này (câu tìm vé)")
D_TOTAL = 10
D_TARGET = {"VJ": 4, "VN": 4, "other": 2}

STOPWORDS = set("""tôi có thể được không thì là gì nào như thế của cho và các những khi nếu này đó với tại trên trong
về bởi vì sao làm muốn cần phải đã đang sẽ bị ở ra vào lên hay hoặc mà để từ đến một hai ai bạn quý khách mình em ạ
nhé nha vậy ạ ko k dc đc j hả thế à ơi""".split())
# tên hãng + tên SẢN PHẨM riêng của hãng: bỏ khỏi từ nội dung khi tính overlap — quy tắc 3 BẮT câu mới nhắc hãng / sản
# phẩm, tính vào overlap thì câu ngắn diễn đạt tốt vẫn bị 1,0 (chạy thử 1 lô 30/11/2026: 9 / 10 câu lượt 1 vượt 0,5)
AIRLINE_WORDS = re.compile(r"vietnam airlines|vietjet air|vietjet|vjc|vna|\bvj\b|\bvn\b|bamboo airways|vietravel airlines"
                           r"|hãng|hang bay|hãng bay|travel safe|sky ?care|tripcare|sky ?boss|skyjoy|bông sen vàng"
                           r"|bông sen|lotusmiles|lotushop|bảo hiểm du lịch", re.I)
MENTION = re.compile(r"vietjet|\bvj\b|vietnam airlines|\bvna\b|vn airlines|skyboss|business|bông sen|bong sen|\bbsv\b"
                     r"|lotusmiles|travel safe|sky ?care|tripcare|skyjoy|\bfun\b|deluxe|eco\b", re.I)
WORD = re.compile(r"\w+", re.UNICODE)

SYSTEM_PROMPT = """Bạn viết lại câu hỏi cho bộ đánh giá chatbot hỗ trợ khách hàng của hãng hàng không (Việt Nam).
Mỗi mục có: id, câu hỏi gốc, hãng, kiểu viết được giao. Hãy viết câu hỏi MỚI như một khách hàng thật đang nhắn cho chatbot.

Yêu cầu:
1. Giọng khách nhắn tin: ngắn (thường 8–25 từ), tự nhiên. Có thể đặt vào một hoàn cảnh cụ thể ("mình đặt vé xong mà…",
   "nhà mình có bé 1 tuổi…") nhưng hoàn cảnh không được làm đổi ý hỏi. Hoàn cảnh không được thêm chi tiết làm đổi
   đáp án (vd không thêm "bay quốc tế", "hạng thương gia", số tuổi cụ thể nếu câu gốc không có).
2. Giữ NGUYÊN ý hỏi: không thêm điều kiện mới, không hỏi rộng hơn hay hẹp hơn câu gốc, không gộp thêm câu hỏi khác.
3. {airline_rule}
4. Không lặp lại cụm từ đặc trưng của câu gốc khi có cách nói đời thường (vd "thực hiện chuyến bay" → "bay",
   "tiêu chuẩn hành lý miễn cước" → "được mang free bao nhiêu kg"). Đổi cấu trúc câu; ngoài tên hãng / tên sản phẩm,
   thay ít nhất một nửa số từ của câu gốc bằng từ khác. Bỏ số mục ở đầu câu gốc (vd "5.3.").
5. Đúng kiểu viết được giao:
   - co_dau: tiếng Việt có dấu đầy đủ, đúng chính tả, văn nói tự nhiên.
   - khong_dau: KHÔNG có dấu ở bất kỳ chữ nào (kể cả "đ" viết thành "d"), như gõ khi không bật bộ gõ tiếng Việt.
   - viet_tat: kiểu nhắn tin / teencode: dùng viết tắt phổ biến (k/ko, đc/dc, j, ntn, bn, vs, hl = hành lý, mb = máy bay…),
     có dấu hoặc không, vẫn đọc hiểu được.
   - sai_chinh_ta: có dấu nhưng có 1–3 lỗi nhẹ tự nhiên (gõ nhầm phím, sai dấu hỏi / ngã, thiếu dấu vài chữ), vẫn đọc hiểu.
Chỉ trả về JSON đúng schema: {{"items": [{{"id": "...", "questions": ["..."]}}]}} — mỗi id đúng số câu yêu cầu."""
AIRLINE_RULE_NAMED = ('Câu mới phải nhắc tới hãng: nói thẳng ("vietjet", "vj", "vna", "vietnam airlines") hoặc ngầm qua '
                      'sản phẩm riêng của hãng có trong câu gốc ("skyboss", "bông sen vàng", "travel safe", "tripcare").')
AIRLINE_RULE_COMMON = ("Mỗi mục có 2 câu gốc của 2 hãng cùng hỏi một ý. Viết 1 câu chung: hoặc KHÔNG nêu tên hãng nào, "
                       'hoặc hỏi so sánh hai hãng (vd "vietjet với vna hãng nào…"). Đáp án của cả hai câu gốc đều phải '
                       "trả lời được câu mới.")
AIRLINE_RULE_D = "Giữ nguyên tên hãng, địa điểm, ngày tháng có trong câu gốc."
PART_INSTRUCTION = {
    "A": "Mỗi mục viết 1 câu theo đúng kiểu được giao.",
    "B": ("Mỗi mục viết 4 câu theo đúng thứ tự kiểu: co_dau, khong_dau, viet_tat, sai_chinh_ta. Bốn câu phải khác nhau về "
          "CÁCH DIỄN ĐẠT (từ ngữ, cấu trúc câu, hoàn cảnh), không chỉ khác cách gõ."),
    "C": "Mỗi mục viết 1 câu chung theo đúng kiểu được giao.",
    "D": "Mỗi mục viết 1 câu theo đúng kiểu được giao.",
}
RETRY_NOTE = 'Lần trước bạn viết "{previous}" — {problem}. Hãy viết lại, vẫn giữ nguyên ý hỏi.'
PROBLEM_TEXT = {
    "overlap": "còn trùng nhiều từ với câu gốc, hãy diễn đạt khác hơn, dùng từ đời thường",
    "co_dau_thieu_dau": "kiểu co_dau / sai_chinh_ta nhưng câu không có dấu",
    "khong_dau_con_dau": "kiểu khong_dau nhưng còn chữ có dấu (kể cả đ)",
    "thieu_hang": "chưa nhắc tới hãng (tên hãng hoặc sản phẩm riêng của hãng)",
    "c_neu_mot_hang": "câu chung không được nêu đúng 1 hãng — bỏ tên hãng hoặc hỏi so sánh cả hai hãng",
    "trung_bien_the": "trùng cách diễn đạt với một biến thể khác của cùng câu gốc, hãy diễn đạt khác hẳn",
    "rong": "câu trống",
    "thieu_cau": "thiếu câu (mỗi id phải đủ số câu yêu cầu)",
}
MAX_WORDS = 60                       # câu khách nhắn > 60 từ là bất thường → coi như lỗi
VARIANT_SIMILAR = 0.85               # 2 biến thể B (bỏ dấu) giống ≥ 0.85 → "trùng diễn đạt"
REVIEW_SIZE = 60
REWRITE_TIMEOUT_S = 120              # lô 10 câu (B: 40 câu) — đầu ra dài hơn câu chat thường
VJ_MENTION = re.compile(r"vietjet|\bvj\b|\bvjc\b|sky ?boss|travel ?safe|sky ?care|skyjoy|\bfun\b|deluxe")
VN_MENTION = re.compile(r"viet ?nam airline|\bvna\b|\bvn airline|bong sen|\bbsv\b|lotusmiles|tripcare|lotushop")


@dataclass
class Task:
    """1 mục gửi LLM: 1 câu gốc (A, B, D) hoặc 1 cặp (C); B cần 4 câu."""
    task_id: str
    part: str
    airlines: list[str]
    topic: str
    faq_ids: list[str]
    faq_questions: list[str]
    styles: list[str]
    relevant: dict[str, list[str]]
    equivalent: dict[str, list[str]]
    answerable: bool = True
    absence_check: dict | None = None
    note: str = ""


@dataclass
class Plan:
    tasks: list[Task]
    guide_dropped: list[dict] = field(default_factory=list)
    near_dup_dropped: list[dict] = field(default_factory=list)
    page_cut: list[dict] = field(default_factory=list)
    added: list[dict] = field(default_factory=list)            # câu bù (thay câu bị bỏ ở 3 bước trên)
    page_counts: dict = field(default_factory=dict)            # số câu phần A theo trang (sau khi chỉnh)
    c_kept: list[dict] = field(default_factory=list)
    c_dropped: list[dict] = field(default_factory=list)
    d_checked: list[dict] = field(default_factory=list)
    part_b_groups: dict = field(default_factory=dict)
    topic_fixes: dict = field(default_factory=dict)


def main() -> None:
    args = build_parser().parse_args()
    if args.command == "plan":
        run_plan()
    else:
        asyncio.run(run_rewrite(args.limit_batches))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="rag_eval_v2 bước 2.2: chốt danh sách + viết lại câu hỏi")
    parser.add_argument("command", choices=("plan", "rewrite"))
    parser.add_argument("--limit-batches", type=int, help="rewrite: chỉ N lô đầu (chạy thử)")
    return parser


# ── PLAN (chỉ đọc) ────────────────────────────────────────────────────────────────────────────────────────────

def run_plan() -> None:
    rows = {row["faq_id"]: row for row in map(json.loads, MAPPING.open(encoding="utf-8"))}
    for faq_id, topic in TOPIC_FIXES.items():
        rows[faq_id]["topic"] = topic
    plan = Plan(tasks=[], topic_fixes=TOPIC_FIXES)
    part_a = choose_part_a(rows, plan)
    part_b = choose_part_b(rows, part_a, plan)
    chunks = load_chunk_texts()
    plan.tasks = (part_a_tasks(rows, part_a) + part_b_tasks(rows, part_b) + part_c_tasks(rows, plan)
                  + part_d_tasks(chunks, plan))
    PLAN.write_text(json.dumps(plan_to_json(plan), ensure_ascii=False, indent=1), encoding="utf-8")
    estimate = estimate_cost(plan.tasks)
    (OUT_DIR / "plan_report.md").write_text(plan_report(plan, estimate), encoding="utf-8")
    print_sample(plan.tasks, estimate)


def usable(row: dict) -> bool:
    return row["match_type"] != "unmatched" and not row["drop_thai"] and row.get("dup_keep") is not False


def is_guide(row: dict) -> bool:
    return row["airline"] == "VJ" and "cam-nang" in row["urls"][0]


def is_faq_page(row: dict) -> bool:
    return "/faq" in row["urls"][0].lower()


def choose_part_a(rows: dict[str, dict], plan: Plan) -> list[str]:
    """Phần A của 2.1b → bỏ câu cẩm nang VJ (luật / giới hạn 25) → bỏ câu cùng đáp án (NEAR_DUP_DROPS) → cắt trang VJ
    quá giới hạn (Almaty ≤ 3, trang khác ≤ 10) → bù mỗi câu bỏ bằng câu trang FAQ VJ chính cùng topic (seed 42)."""
    rng = random.Random(SEED)
    selected = [faq_id for faq_id, row in rows.items() if row["selected_part_a"]]
    _, plan.guide_dropped = triage_guides([rows[faq_id] for faq_id in selected if is_guide(rows[faq_id])], rows,
                                          selected, rng)
    removed = list(plan.guide_dropped)
    final = [faq_id for faq_id in selected if faq_id not in {item["faq_id"] for item in removed}]
    for faq_id, reason in NEAR_DUP_DROPS.items():
        if faq_id in final:
            final.remove(faq_id)
            plan.near_dup_dropped.append(drop_record(rows[faq_id], reason))
    removed += plan.near_dup_dropped
    plan.page_cut = cap_pages(rows, final)
    cut_ids = {item["faq_id"] for item in plan.page_cut}
    final = [faq_id for faq_id in final if faq_id not in cut_ids]
    removed += plan.page_cut
    removed_ids = {item["faq_id"] for item in removed}
    for item in removed:
        replacement = pick_replacement(rows, final, removed_ids, item["topic"], rng)
        if replacement:
            final.append(replacement)
            plan.added.append({"faq_id": replacement, "topic": rows[replacement]["topic"],
                               "question": rows[replacement]["question"], "replaces": item["faq_id"],
                               "url": rows[replacement]["urls"][0]})
    plan.page_counts = dict(Counter(rows[faq_id]["urls"][0] for faq_id in final).most_common())
    return final


def page_cap(url: str) -> int:
    return ALMATY_CAP if ALMATY_PAGE.search(url) else PAGE_CAP


def cap_pages(rows: dict, chosen: list[str]) -> list[dict]:
    """Trang VJ quá giới hạn → giữ các câu khác ý nhau nhất (most_diverse), trả bản ghi câu bị cắt."""
    by_page = defaultdict(list)
    for faq_id in chosen:
        if rows[faq_id]["airline"] == "VJ":
            by_page[rows[faq_id]["urls"][0]].append(faq_id)
    cut = []
    for url, ids in sorted(by_page.items()):
        cap = page_cap(url)
        if len(ids) <= cap:
            continue
        ordered = sorted(ids)
        keep = most_diverse(ordered, [rows[faq_id]["question"] for faq_id in ordered], cap)
        reason = (f"trang trung chuyển Almaty ≤ {ALMATY_CAP} câu" if ALMATY_PAGE.search(url)
                  else f"trang có {len(ids)} câu > {PAGE_CAP}")
        cut += [drop_record(rows[faq_id], f"{reason} (giữ {', '.join(keep)})") for faq_id in ordered
                if faq_id not in keep]
    return cut


def most_diverse(ids: list[str], questions: list[str], size: int) -> list[str]:
    """Chọn tham lam: câu ít trùng từ nhất với cả nhóm trước, rồi lần lượt câu có độ trùng (Jaccard) LỚN NHẤT với các
    câu đã chọn là NHỎ NHẤT → các câu khác ý nhau nhất."""
    words = [content_words(question) for question in questions]

    def overlap(index: int, others: list[int]) -> float:
        return max((jaccard(words[index], words[other]) for other in others), default=0.0)

    remaining = list(range(len(ids)))
    first = min(remaining, key=lambda index: (sum(jaccard(words[index], words[other]) for other in remaining), index))
    chosen = [first]
    remaining.remove(first)
    while len(chosen) < size and remaining:
        best = min(remaining, key=lambda index: (overlap(index, chosen), index))
        chosen.append(best)
        remaining.remove(best)
    return [ids[index] for index in chosen]


def triage_guides(guides: list[dict], rows: dict, selected: list[str], rng: random.Random) -> tuple[list[dict], list[dict]]:
    """→ (câu cẩm nang giữ, câu bỏ kèm lý do): luật loại → trùng ý câu đã chọn → giới hạn GUIDE_MAX (visa xếp sau)."""
    dropped, kept = [], []
    non_guides = [rows[faq_id] for faq_id in selected if not is_guide(rows[faq_id])]
    for row in sorted(guides, key=lambda item: item["faq_id"]):
        reason = guide_drop_reason(row["question"])
        if reason is None:
            twin = duplicate_of(row, kept, non_guides)
            reason = f"trùng ý {twin}" if twin else None
        if reason:
            dropped.append(drop_record(row, reason))
        else:
            kept.append(row)
    flights = [row for row in kept if not GUIDE_VISA.search(row["question"])]
    visas = [row for row in kept if GUIDE_VISA.search(row["question"])]
    rng.shuffle(visas)
    ordered = flights + visas
    for row in ordered[GUIDE_MAX:]:
        dropped.append(drop_record(row, f"vượt giới hạn {GUIDE_MAX} câu cẩm nang (câu về chuyến bay / dịch vụ hãng "
                                        "ưu tiên hơn visa du lịch nước ngoài)"))
    return ordered[:GUIDE_MAX], dropped


def guide_drop_reason(question: str) -> str | None:
    for pattern, reason in GUIDE_DROP_RULES:
        if re.search(pattern, question, re.I):
            return reason
    return None


def duplicate_of(row: dict, kept: list[dict], others: list[dict]) -> str | None:
    for other in kept + others:
        if same_question(row["question"], other["question"]):
            return other["faq_id"]
    return None


def same_question(left: str, right: str) -> bool:
    """Tập từ nội dung khác nhau ≤ 1 từ và từ khác đó không phải số / tên riêng ("lấy lại hành lý" ≡ "lấy hành lý")."""
    left_words, right_words = content_words(left), content_words(right)
    differing = left_words ^ right_words
    if not left_words or len(differing) > GUIDE_DUPLICATE_MAX_DIFF:
        return False
    proper = {fold(word) for word in WORD.findall(f"{left} {right}") if word[:1].isupper() or word.isdigit()}
    return not (differing & proper)


def drop_record(row: dict, reason: str) -> dict:
    return {"faq_id": row["faq_id"], "topic": row["topic"], "question": row["question"], "reason": reason,
            "url": row["urls"][0]}


def pick_replacement(rows: dict, chosen: list[str], removed_ids: set[str], topic: str,
                     rng: random.Random) -> str | None:
    """Câu trang FAQ VJ chưa chọn, chưa từng bị bỏ, trang còn dưới giới hạn: cùng topic (nếu topic còn < 20 câu) → topic
    hay gặp → topic bất kỳ; trang FAQ chính trước, hết chỗ mới lấy trang ngách (ngoại tệ, quyền riêng tư — vẫn là dịch
    vụ của hãng; KHÔNG lấy trang Almaty). Lượt đầu (chỉ trang chính) thiếu 11 câu, còn bù lại đúng câu vừa bỏ (VJ-087)."""
    counts = Counter(rows[faq_id]["topic"] for faq_id in chosen if rows[faq_id]["airline"] == "VJ")
    pages = Counter(rows[faq_id]["urls"][0] for faq_id in chosen if rows[faq_id]["airline"] == "VJ")
    pool = sorted(faq_id for faq_id, row in rows.items()
                  if row["airline"] == "VJ" and usable(row) and is_faq_page(row) and faq_id not in chosen
                  and faq_id not in removed_ids and not row["is_heading"] and not ALMATY_PAGE.search(row["urls"][0]))
    rng.shuffle(pool)
    main_pages = [faq_id for faq_id in pool if not NICHE_PAGES.search(rows[faq_id]["urls"][0])]
    niche_pages = [faq_id for faq_id in pool if NICHE_PAGES.search(rows[faq_id]["urls"][0])]
    for candidates in (main_pages, niche_pages):
        for allowed in ({topic}, set(FREQUENT_TOPICS), None):
            for faq_id in candidates:
                row_topic, url = rows[faq_id]["topic"], rows[faq_id]["urls"][0]
                if ((allowed is None or row_topic in allowed) and counts[row_topic] < TOPIC_CAP
                        and pages[url] < page_cap(url)):
                    return faq_id
    return None


def choose_part_b(rows: dict, part_a: list[str], plan: Plan) -> list[str]:
    """Mỗi hãng: lần lượt từng nhóm hay gặp lấy 1 câu phần A khớp (ngẫu nhiên seed 42) tới đủ chỉ tiêu; thiếu → bù câu
    topic hay gặp."""
    rng = random.Random(SEED)
    chosen = []
    for airline, target in PART_B_PER_AIRLINE.items():
        candidates = sorted(faq_id for faq_id in part_a
                            if rows[faq_id]["airline"] == airline and faq_id not in PART_B_EXCLUDE
                            and not rows[faq_id]["is_heading"])
        pools = {}
        for label, pattern in PART_B_PRIORITIES:
            pool = [faq_id for faq_id in candidates if re.search(pattern, rows[faq_id]["question"], re.I)]
            rng.shuffle(pool)
            pools[label] = pool
        picked: list[str] = []
        while len(picked) < target and any(pools.values()):
            for label, pool in pools.items():
                while pool and pool[0] in picked:
                    pool.pop(0)
                if pool and len(picked) < target:
                    faq_id = pool.pop(0)
                    picked.append(faq_id)
                    plan.part_b_groups[faq_id] = label
        filler = [faq_id for faq_id in candidates if faq_id not in picked and rows[faq_id]["topic"] in FREQUENT_TOPICS]
        rng.shuffle(filler)
        for faq_id in filler[:target - len(picked)]:
            picked.append(faq_id)
            plan.part_b_groups[faq_id] = f"bù: {rows[faq_id]['topic']}"
        chosen += picked
    for faq_id, label in PART_B_GROUP_FIXES.items():
        if faq_id in plan.part_b_groups:
            plan.part_b_groups[faq_id] = f"{label} (sửa tay)"
    return chosen


def load_chunk_texts() -> list[dict]:
    """Mọi chunk (kể cả ẩn — kiểm vắng mặt phải chặt): id, hãng, chữ thường có dấu + bỏ dấu của text + tiêu đề + section."""
    client = get_client()
    chunks, offset = [], None
    while True:
        points, offset = client.scroll(COLLECTION_NAME, limit=1000, offset=offset, with_payload=True,
                                       with_vectors=False)
        for point in points:
            payload = point.payload
            text = " ".join(str(payload.get(key) or "") for key in ("title", "section", "text"))
            lowered = unicodedata.normalize("NFC", text).lower()
            chunks.append({"id": str(point.id), "airline": payload.get("airline"), "text": lowered,
                           "folded": fold(lowered)})
        if offset is None:
            break
    return chunks


def part_a_tasks(rows: dict, part_a: list[str]) -> list[Task]:
    """Kiểu viết cân theo hãng: mỗi hãng chia theo PART_A_STYLE_SHARE (làm tròn, phần dư cho co_dau), xáo seed 42."""
    rng = random.Random(SEED)
    tasks = []
    for airline in ("VJ", "VN"):
        ids = sorted(faq_id for faq_id in part_a if rows[faq_id]["airline"] == airline)
        styles = spread_styles(len(ids), rng)
        tasks += [single_task(f"A-{airline}-{index:03d}", "A", rows[faq_id], [style])
                  for index, (faq_id, style) in enumerate(zip(ids, styles), 1)]
    return tasks


def spread_styles(count: int, rng: random.Random) -> list[str]:
    numbers = {style: math.floor(count * share) for style, share in PART_A_STYLE_SHARE}
    numbers["co_dau"] += count - sum(numbers.values())
    styles = [style for style, number in numbers.items() for _ in range(number)]
    rng.shuffle(styles)
    return styles


def single_task(task_id: str, part: str, row: dict, styles: list[str]) -> Task:
    airline = row["airline"]
    return Task(task_id=task_id, part=part, airlines=[airline], topic=row["topic"], faq_ids=[row["faq_id"]],
                faq_questions=[row["question"]], styles=styles, relevant={airline: row["answer_chunk_ids"]},
                equivalent={airline: row["equivalent_chunk_ids"]})


def part_b_tasks(rows: dict, part_b: list[str]) -> list[Task]:
    return [single_task(f"B-{rows[faq_id]['airline']}-{index:03d}", "B", rows[faq_id], list(PART_B_STYLES))
            for index, faq_id in enumerate(part_b, 1)]


def part_c_tasks(rows: dict, plan: Plan) -> list[Task]:
    old_pairs = [json.loads(line) for line in OLD_PAIRS.open(encoding="utf-8")]
    kept_keys = {(vj_id, vn_id) for vj_id, vn_id, _ in C_PAIRS}
    for pair in old_pairs:
        key = (pair["vj_faq_id"], pair["vn_faq_id"])
        if key not in kept_keys:
            plan.c_dropped.append({"vj": key[0], "vn": key[1], "score": pair["score"],
                                   "vj_question": pair["vj_question"], "vn_question": pair["vn_question"],
                                   "reason": C_DROPPED.get(key, "khác ý hỏi")})
    old_scores = {(pair["vj_faq_id"], pair["vn_faq_id"]): pair["score"] for pair in old_pairs}
    tasks = []
    for index, (vj_id, vn_id, reason) in enumerate(C_PAIRS, 1):
        vj, vn = rows[vj_id], rows[vn_id]
        plan.c_kept.append({"vj": vj_id, "vn": vn_id, "score": old_scores.get((vj_id, vn_id)), "reason": reason,
                            "vj_question": vj["question"], "vn_question": vn["question"]})
        tasks.append(Task(task_id=f"C-{index:03d}", part="C", airlines=["VJ", "VN"], topic=vj["topic"],
                          faq_ids=[vj_id, vn_id], faq_questions=[vj["question"], vn["question"]],
                          styles=[PART_C_STYLES[(index - 1) % len(PART_C_STYLES)]],
                          relevant={"VJ": vj["answer_chunk_ids"], "VN": vn["answer_chunk_ids"]},
                          equivalent={"VJ": vj["equivalent_chunk_ids"], "VN": vn["equivalent_chunk_ids"]},
                          note=reason))
    return tasks


def part_d_tasks(chunks: list[dict], plan: Plan) -> list[Task]:
    """Kiểm vắng mặt mọi ứng viên; giữ câu vắng mặt theo D_TARGET (VJ / VN / hãng khác), thiếu thì bù câu vắng mặt của
    nhóm khác tới D_TOTAL; kiểu viết phân như phần A."""
    rng = random.Random(SEED)
    absent: dict[str, list] = defaultdict(list)
    for airline, question, keywords in D_CANDIDATES:
        check = absence_check(keywords, chunks)
        plan.d_checked.append({"airline": airline, "question": question, **check, "kept": False})
        if check["hits"] == 0:
            absent[d_group(airline)].append((airline, question, keywords, check))
    kept = []
    for group, target in D_TARGET.items():
        kept += absent[group][:target]
    spare = [item for group, target in D_TARGET.items() for item in absent[group][target:]]
    kept += spare[:max(D_TOTAL - len(kept), 0)]
    kept_questions = {item[1] for item in kept}
    for record in plan.d_checked:
        record["kept"] = record["question"] in kept_questions
        if record["hits"] == 0 and not record["kept"]:
            record["note"] = "vắng mặt nhưng thừa so với chỉ tiêu"
    styles = spread_styles(len(kept), rng)
    tasks = []
    for index, ((airline, question, keywords, check), style) in enumerate(zip(kept, styles), 1):
        tasks.append(Task(task_id=f"D-{index:03d}", part="D", airlines=[airline], topic="không có đáp án",
                          faq_ids=[], faq_questions=[question], styles=[style], relevant={}, equivalent={},
                          answerable=False, absence_check=check))
    return tasks


def d_group(airline: str) -> str:
    return airline if airline in ("VJ", "VN") else "other"


def absence_check(keywords: tuple[str, ...], chunks: list[dict]) -> dict:
    """Từ khoá (chữ thường, cả bản bỏ dấu) xuất hiện ở chunk nào — mọi hãng (câu hãng khác cũng không được có)."""
    hits = []
    for chunk in chunks:
        for keyword in keywords:
            if keyword in chunk["text"] or fold(keyword) in chunk["folded"]:
                hits.append({"chunk_id": chunk["id"], "airline": chunk["airline"], "keyword": keyword})
                break
    return {"keywords": list(keywords), "hits": len(hits), "hit_examples": hits[:5]}


# ── ước chi phí + prompt ──────────────────────────────────────────────────────────────────────────────────────

def batches(tasks: list[Task]) -> list[list[Task]]:
    """Lô ≤ BATCH_SIZE mục cùng phần (mỗi phần một luật nhắc hãng riêng)."""
    by_part = defaultdict(list)
    for task in tasks:
        by_part[task.part].append(task)
    return [items[start:start + BATCH_SIZE] for part in "ABCD" for items in [by_part[part]]
            for start in range(0, len(items), BATCH_SIZE)]


def system_prompt(part: str) -> str:
    rule = {"C": AIRLINE_RULE_COMMON, "D": AIRLINE_RULE_D}.get(part, AIRLINE_RULE_NAMED)
    return SYSTEM_PROMPT.format(airline_rule=rule)


def user_prompt(batch: list[Task], previous: dict[str, str] | None = None) -> str:
    """Mỗi mục 1 dòng JSON: id, hãng, câu gốc (bỏ số mục đầu câu), kiểu viết. KHÔNG có câu trả lời / chunk."""
    part = batch[0].part
    lines = [PART_INSTRUCTION[part], ""]
    for task in batch:
        item = {"id": task.task_id, "hang": " / ".join(AIRLINE_NAMES.get(code, code) for code in task.airlines)}
        if part == "C":
            item["cau_goc_vietjet"], item["cau_goc_vietnam_airlines"] = map(strip_numbering, task.faq_questions)
        else:
            item["cau_goc"] = strip_numbering(task.faq_questions[0])
        item["kieu"] = task.styles if part == "B" else task.styles[0]
        if previous and task.task_id in previous:
            item["ghi_chu"] = previous[task.task_id]          # retry_note: câu cũ + lỗi
        lines.append(json.dumps(item, ensure_ascii=False))
    return "\n".join(lines)


def strip_numbering(question: str) -> str:
    return re.sub(r"^\s*\d+(\.\d+)*\.?\s+", "", question)


def estimate_cost(tasks: list[Task]) -> dict:
    """Token vào đếm bằng tiktoken (o200k_base) trên prompt thật; token ra = số câu × OUTPUT_TOKENS_PER_QUESTION; cộng
    gọi lại cho RETRY_SHARE_ESTIMATE số câu (lô gọi lại cũng 10 mục, prompt có thêm ghi chú)."""
    import tiktoken                                 # import trong hàm: chỉ plan ước chi phí cần
    from app.core import llm_models
    encoder = tiktoken.get_encoding("o200k_base")
    all_batches = batches(tasks)
    tokens_in = sum(len(encoder.encode(system_prompt(batch[0].part))) + len(encoder.encode(user_prompt(batch)))
                    for batch in all_batches)
    questions = sum(len(task.styles) for task in tasks)
    tokens_out = questions * OUTPUT_TOKENS_PER_QUESTION
    retry_factor = 1 + RETRY_SHARE_ESTIMATE * 1.5   # trung bình 1,5 lần gọi lại / câu phải gọi lại
    total_in, total_out = round(tokens_in * retry_factor), round(tokens_out * retry_factor)
    return {"model": REWRITE_MODEL, "batches": len(all_batches), "questions": questions, "tokens_in_first": tokens_in,
            "tokens_out_first": tokens_out, "tokens_in": total_in, "tokens_out": total_out,
            "cost_usd": llm_models.cost_usd(REWRITE_MODEL, total_in, total_out),
            "price": llm_models.price_of(REWRITE_MODEL)}


def print_sample(tasks: list[Task], estimate: dict) -> None:
    sample = batches(tasks)[0]
    print("=" * 100, "\nSYSTEM PROMPT (phần A):\n", system_prompt("A"), "\n", "-" * 100,
          "\nUSER PROMPT — lô mẫu 10 câu phần A:\n", user_prompt(sample), "\n", "=" * 100, sep="")
    print("Ước chi phí:", json.dumps(estimate, ensure_ascii=False))


def plan_to_json(plan: Plan) -> dict:
    return {"created": date.today().isoformat(), "seed": SEED, "model": REWRITE_MODEL,
            **{key: value for key, value in asdict(plan).items()}}


def plan_report(plan: Plan, estimate: dict) -> str:
    counts = Counter((task.part, "+".join(task.airlines)) for task in plan.tasks)
    styles = Counter((task.part, style) for task in plan.tasks for style in task.styles)
    lines = [f"# rag_eval_v2 — bước 2.2 phần 1: chốt danh sách ({date.today():%d/%m/%Y})", "",
             "## Số câu", "", "| Phần | Hãng | Câu gốc |", "|---|---|---|"]
    lines += [f"| {part} | {airlines} | {number} |" for (part, airlines), number in sorted(counts.items())]
    lines += ["", "| Phần | Kiểu | Câu sẽ viết |", "|---|---|---|"]
    lines += [f"| {part} | {style} | {number} |" for (part, style), number in sorted(styles.items())]
    lines += ["", f"## Câu cẩm nang VJ bị loại ({len(plan.guide_dropped)})", "", "| faq_id | Topic | Câu | Lý do |",
              "|---|---|---|---|"]
    lines += [f"| {item['faq_id']} | {item['topic']} | {cell(item['question'])} | {item['reason']} |"
              for item in plan.guide_dropped]
    lines += removed_lines("Câu bỏ vì cùng đáp án", plan.near_dup_dropped)
    lines += removed_lines("Câu cắt vì trang quá giới hạn (Almaty ≤ 3, trang VJ khác ≤ 10)", plan.page_cut)
    lines += ["", f"## Câu trang FAQ VJ bù vào ({len(plan.added)})", "", "| faq_id | Topic | Câu | Thay |",
              "|---|---|---|---|"]
    lines += [f"| {item['faq_id']} | {item['topic']} | {cell(item['question'])} | {item['replaces']} |"
              for item in plan.added]
    lines += ["", "## Số câu phần A theo trang (> 5 câu)", "", "| Trang | Câu |", "|---|---|"]
    lines += [f"| {url} | {number} |" for url, number in plan.page_counts.items() if number > 5]
    lines += ["", f"## Sửa topic tay: {', '.join(f'{key} → {value}' for key, value in plan.topic_fixes.items())}", ""]
    lines += near_duplicate_lines(plan)
    lines += part_b_lines(plan)
    lines += c_lines(plan)
    lines += d_lines(plan)
    lines += ["## Ước chi phí", "", f"```\n{json.dumps(estimate, ensure_ascii=False, indent=1)}\n```", ""]
    return "\n".join(lines) + "\n"


def removed_lines(title: str, items: list[dict]) -> list[str]:
    lines = ["", f"## {title} ({len(items)})", "", "| faq_id | Topic | Câu | Lý do |", "|---|---|---|---|"]
    return lines + [f"| {item['faq_id']} | {item['topic']} | {cell(item['question'])} | {item['reason']} |"
                    for item in items]


def near_duplicate_lines(plan: Plan) -> list[str]:
    """Cặp câu phần A cùng hãng gần trùng (difflib ≥ NEAR_DUPLICATE_RATIO trên câu bỏ dấu) — người dùng quyết bỏ câu nào."""
    import difflib                                  # import trong hàm: chỉ báo cáo plan dùng
    tasks = [task for task in plan.tasks if task.part == "A"]
    lines = ["## Cặp câu gần trùng trong phần A (để duyệt — chưa bỏ câu nào)", "", "| Câu 1 | Câu 2 | Tương đồng |",
             "|---|---|---|"]
    for index, left in enumerate(tasks):
        for right in tasks[index + 1:]:
            if left.airlines != right.airlines:
                continue
            ratio = difflib.SequenceMatcher(None, fold(left.faq_questions[0]), fold(right.faq_questions[0])).ratio()
            if ratio >= NEAR_DUPLICATE_RATIO:
                lines.append(f"| {left.faq_ids[0]} {cell(left.faq_questions[0])} | {right.faq_ids[0]} "
                             f"{cell(right.faq_questions[0])} | {ratio:.2f} |")
    lines.append("")
    return lines


def part_b_lines(plan: Plan) -> list[str]:
    tasks = [task for task in plan.tasks if task.part == "B"]
    lines = [f"## Phần B ({len(tasks)} câu gốc × 4 kiểu)", "", "| id | faq_id | Nhóm | Topic | Câu gốc |",
             "|---|---|---|---|---|"]
    lines += [f"| {task.task_id} | {task.faq_ids[0]} | {plan.part_b_groups.get(task.faq_ids[0], '')} | {task.topic} | "
              f"{cell(task.faq_questions[0])} |" for task in tasks]
    lines.append("")
    return lines


def c_lines(plan: Plan) -> list[str]:
    lines = [f"## Phần C — giữ {len(plan.c_kept)} cặp", "", "| VJ | Câu VJ | VN | Câu VN | Điểm 2.1b | Lý do |",
             "|---|---|---|---|---|---|"]
    lines += [f"| {item['vj']} | {cell(item['vj_question'])} | {item['vn']} | {cell(item['vn_question'])} | "
              f"{item['score'] if item['score'] is not None else 'mới'} | {item['reason']} |" for item in plan.c_kept]
    lines += ["", f"### Cặp cũ bị loại ({len(plan.c_dropped)})", "", "| VJ | VN | Điểm | Lý do |", "|---|---|---|---|"]
    lines += [f"| {item['vj']} | {item['vn']} | {item['score']} | {item['reason']} |" for item in plan.c_dropped]
    lines.append("")
    return lines


def d_lines(plan: Plan) -> list[str]:
    lines = [f"## Phần D — kiểm vắng mặt ({sum(item['kept'] for item in plan.d_checked)} giữ / {len(plan.d_checked)})",
             "", "Tìm từ khoá (chữ thường, có dấu và bỏ dấu) trong tiêu đề + section + nội dung của mọi chunk (kể cả "
             "chunk ẩn).", "", "| Hãng | Câu | Từ khoá | Chunk chứa | Giữ |", "|---|---|---|---|---|"]
    lines += [f"| {item['airline']} | {cell(item['question'])} | {', '.join(item['keywords'])} | {item['hits']} | "
              f"{'✅' if item['kept'] else '✗ ' + item.get('note', 'có nội dung liên quan')} |" for item in plan.d_checked]
    lines.append("")
    return lines


# ── REWRITE (gọi OpenAI) ──────────────────────────────────────────────────────────────────────────────────────

class RewriteItem(BaseModel):
    id: str
    questions: list[str]


class RewriteBatch(BaseModel):
    items: list[RewriteItem]


@dataclass
class TaskResult:
    """Kết quả viết lại 1 mục: mỗi kiểu (biến thể) giữ câu ĐẠT đầu tiên; chưa đạt → câu của lần gọi gần nhất + lỗi."""
    task: Task
    questions: list[str | None]
    problems: list[list[str]]
    passed: list[bool]
    attempts: int = 0

    def failing(self) -> bool:
        return not all(self.passed)


@dataclass
class Usage:
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    parse_errors: int = 0
    stopped: bool = False

    def cost(self) -> float:
        from app.core import llm_models
        return llm_models.cost_usd(REWRITE_MODEL, self.tokens_in, self.tokens_out)


async def run_rewrite(limit_batches: int | None) -> None:
    from app.core.llm_setup import openai_chat      # import trong hàm: plan không cần dựng client OpenAI
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    tasks = [Task(**item) for item in plan["tasks"]]
    estimate = estimate_cost(tasks)
    budget = COST_GUARD * estimate["cost_usd"]
    llm = openai_chat(REWRITE_MODEL, reasoning_effort="none", timeout=REWRITE_TIMEOUT_S).with_structured_output(
        RewriteBatch, method="json_schema", strict=False, include_raw=True)
    results = {task.task_id: TaskResult(task, [None] * len(task.styles), [[] for _ in task.styles],
                                        [False] * len(task.styles)) for task in tasks}
    usage = Usage()
    semaphore = asyncio.Semaphore(CONCURRENCY)
    pending = tasks
    for attempt in range(1, MAX_RETRIES + 2):
        groups = batches(pending)
        if limit_batches and attempt == 1:
            groups = groups[:limit_batches]
        print(f"lượt {attempt}: {len(groups)} lô, {sum(len(group) for group in groups)} mục", flush=True)
        await asyncio.gather(*(call_batch(llm, group, results, attempt, usage, semaphore, budget) for group in groups))
        pending = [result.task for result in results.values() if result.attempts == attempt and result.failing()]
        if usage.stopped or not pending:
            break
    rows = draft_rows(results, attempted_only=bool(limit_batches))
    write_rewrite_outputs(rows, plan, estimate, usage)
    print(f"Xong: {len(rows)} câu, {usage.calls} lần gọi, {usage.tokens_in} token vào / {usage.tokens_out} ra, "
          f"${usage.cost():.4f} (ước tính ${estimate['cost_usd']:.4f}){' — DỪNG vì vượt ngân sách' if usage.stopped else ''}")


async def call_batch(llm, batch: list[Task], results: dict[str, TaskResult], attempt: int, usage: Usage,
                     semaphore: asyncio.Semaphore, budget: float) -> None:
    async with semaphore:
        if usage.stopped or usage.cost() > budget:
            usage.stopped = True
            return
        previous = {task.task_id: retry_note(results[task.task_id]) for task in batch if attempt > 1}
        messages = [("system", system_prompt(batch[0].part)), ("human", user_prompt(batch, previous))]
        response = await llm.ainvoke(messages)
        usage.calls += 1
        metadata = getattr(response["raw"], "usage_metadata", None) or {}
        usage.tokens_in += metadata.get("input_tokens", 0)
        usage.tokens_out += metadata.get("output_tokens", 0)
        parsed = response.get("parsed")
        if parsed is None:
            usage.parse_errors += 1
        items = {item.id: item.questions for item in parsed.items} if parsed else {}
        for task in batch:
            record(results[task.task_id], items.get(task.task_id), attempt)
        print(f"  {batch[0].task_id}… ({len(batch)} mục) lượt {attempt} — ${usage.cost():.4f}", flush=True)


def retry_note(result: TaskResult) -> str:
    """Ghi chú gọi lại: câu chưa đạt đầu tiên + lỗi của nó."""
    for index, passed in enumerate(result.passed):
        if not passed:
            problem = "; ".join(PROBLEM_TEXT[name] for name in result.problems[index]) or PROBLEM_TEXT["thieu_cau"]
            return RETRY_NOTE.format(previous=result.questions[index] or "", problem=problem)
    return ""


def record(result: TaskResult, questions: list[str] | None, attempt: int) -> None:
    """Cập nhật kết quả 1 mục sau 1 lần gọi: kiểu chưa đạt nhận câu mới + lỗi; B kiểm thêm biến thể không trùng nhau."""
    result.attempts = attempt
    task = result.task
    if not questions or len(questions) != len(task.styles):
        for index, passed in enumerate(result.passed):
            if not passed:
                result.problems[index] = ["thieu_cau"]
        return
    for index, question in enumerate(questions):
        if result.passed[index]:
            continue
        question = question.strip()
        result.questions[index] = question
        result.problems[index] = check_question(task, task.styles[index], question)
        result.passed[index] = not result.problems[index]
    if task.part == "B":
        mark_similar_variants(result)


def mark_similar_variants(result: TaskResult) -> None:
    for later in range(1, len(result.questions)):
        for earlier in range(later):
            left, right = result.questions[earlier], result.questions[later]
            if left and right and similarity(fold(left), fold(right)) >= VARIANT_SIMILAR:
                result.passed[later] = False
                if "trung_bien_the" not in result.problems[later]:
                    result.problems[later].append("trung_bien_the")


def check_question(task: Task, style: str, question: str) -> list[str]:
    if not question:
        return ["rong"]
    problems = []
    if len(question.split()) > MAX_WORDS:
        problems.append("overlap")                  # câu quá dài thường là chép lại câu gốc
    if task.part != "D" and overlap(question, task.faq_questions) > OVERLAP_MAX:
        problems.append("overlap")
    if style in ("co_dau", "sai_chinh_ta") and not has_diacritics(question):
        problems.append("co_dau_thieu_dau")          # sai chính tả "nhẹ" vẫn là câu có dấu (chạy thử: luna trả câu không dấu)
    if style == "khong_dau" and has_diacritics(question):
        problems.append("khong_dau_con_dau")
    mentioned = mentioned_airlines(question)
    if task.part in ("A", "B") and task.airlines[0] not in mentioned:
        problems.append("thieu_hang")
    if task.part == "C" and len(mentioned) == 1:
        problems.append("c_neu_mot_hang")
    return sorted(set(problems))


def overlap(question: str, originals: list[str]) -> float:
    """Tỉ lệ từ nội dung (bỏ dấu, bỏ tên hãng / từ dừng) của câu mới có trong câu gốc — lấy max nếu nhiều câu gốc."""
    words = content_words(question)
    if not words:
        return 0.0
    return max(len(words & content_words(original)) / len(words) for original in originals)


def has_diacritics(text: str) -> bool:
    return any(unicodedata.category(char) == "Mn" for char in unicodedata.normalize("NFD", text)) or "đ" in text.lower()


def mentioned_airlines(question: str) -> list[str]:
    folded = fold(question)
    return [code for code, pattern in (("VJ", VJ_MENTION), ("VN", VN_MENTION)) if pattern.search(folded)]


def similarity(left: str, right: str) -> float:
    import difflib
    return difflib.SequenceMatcher(None, left, right).ratio()


def draft_rows(results: dict[str, TaskResult], attempted_only: bool) -> list[dict]:
    rows = []
    for result in results.values():
        task = result.task
        if attempted_only and not result.attempts:
            continue
        for index, style in enumerate(task.styles):
            question = result.questions[index] or ""
            row = {"id": task.task_id if len(task.styles) == 1 else f"{task.task_id}-{index + 1}", "part": task.part,
                   "question": question, "style": style, "mentions_airline": mentioned_airlines(question),
                   "airlines": task.airlines, "topic": task.topic, "faq_ids": task.faq_ids,
                   "faq_questions": task.faq_questions, "relevant": task.relevant, "equivalent": task.equivalent,
                   "answerable": task.answerable, "heading_overlap": round(overlap(question, task.faq_questions), 3),
                   "rewrite_model": REWRITE_MODEL, "rewrite_attempts": result.attempts,
                   "needs_manual": not result.passed[index], "manual_reasons": result.problems[index],
                   "reviewed": False}
            if task.part == "D":
                row["absence_check"] = task.absence_check
            if task.note:
                row["pair_reason"] = task.note
            rows.append(row)
    return rows


def write_rewrite_outputs(rows: list[dict], plan: dict, estimate: dict, usage: Usage) -> None:
    with (OUT_DIR / "rag_eval_v2_draft.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    (OUT_DIR / "review_sample.md").write_text(review_sample(rows), encoding="utf-8")
    (OUT_DIR / "rewrite_report.md").write_text(rewrite_report(rows, plan, estimate, usage), encoding="utf-8")


def review_sample(rows: list[dict]) -> str:
    """60 câu (seed 42) rải đều 4 phần (phần ít câu lấy hết, phần dư chia lại), trong mỗi phần lần lượt từng kiểu viết."""
    rng = random.Random(SEED)
    by_part = defaultdict(list)
    for row in rows:
        by_part[row["part"]].append(row)
    quota = share_quota({part: len(items) for part, items in by_part.items()}, REVIEW_SIZE)
    chosen = []
    for part in sorted(by_part):
        by_style = defaultdict(list)
        for row in sorted(by_part[part], key=lambda item: item["id"]):
            by_style[row["style"]].append(row)
        for items in by_style.values():
            rng.shuffle(items)
        taken = []
        while len(taken) < quota[part] and any(by_style.values()):
            for style in sorted(by_style):
                if by_style[style] and len(taken) < quota[part]:
                    taken.append(by_style[style].pop())
        chosen += sorted(taken, key=lambda item: item["id"])
    lines = [f"# rag_eval_v2 — mẫu duyệt {len(chosen)} câu (seed {SEED}, {date.today():%d/%m/%Y})", "",
             "Cột **Đánh giá**: điền `đạt` / `sửa` / `loại` (sửa → ghi câu đúng vào Ghi chú).", "",
             "| # | id | Phần | Kiểu | Câu gốc | Câu mới | Overlap | Đánh giá | Ghi chú |",
             "|---|---|---|---|---|---|---|---|---|"]
    for number, row in enumerate(chosen, 1):
        original = " ‖ ".join(strip_numbering(question) for question in row["faq_questions"])
        flag = " ⚠" if row["needs_manual"] else ""
        lines.append(f"| {number} | {row['id']} | {row['part']} | {row['style']} | {cell(original)} | "
                     f"{cell(row['question'])}{flag} | {row['heading_overlap']} |  |  |")
    return "\n".join(lines) + "\n"


def share_quota(sizes: dict[str, int], total: int) -> dict[str, int]:
    """Chia đều total cho các phần; phần ít câu hơn suất đều lấy hết, phần dư chia lại cho phần còn lại."""
    quota, remaining, parts = {}, total, sorted(sizes, key=lambda part: sizes[part])
    for index, part in enumerate(parts):
        fair = remaining // (len(parts) - index)
        quota[part] = min(sizes[part], fair)
        remaining -= quota[part]
    return quota


def rewrite_report(rows: list[dict], plan: dict, estimate: dict, usage: Usage) -> str:
    lines = [f"# rag_eval_v2 — bước 2.2: viết lại câu hỏi ({date.today():%d/%m/%Y})", "",
             "## Thông tin chạy", "",
             f"- Model: **{REWRITE_MODEL}** (reasoning_effort \"none\", structured output json_schema strict=False), "
             f"ngày chạy {date.today():%d/%m/%Y}; {BATCH_SIZE} câu gốc / lần gọi; gọi lại tối đa {MAX_RETRIES} lần.",
             f"- Lần gọi: {usage.calls} (lỗi parse {usage.parse_errors}); token {usage.tokens_in:,} vào / "
             f"{usage.tokens_out:,} ra.",
             f"- **Chi phí thực ${usage.cost():.4f}** — ước tính ${estimate['cost_usd']:.4f} "
             f"(ngưỡng dừng ${COST_GUARD * estimate['cost_usd']:.4f}){'; ĐÃ DỪNG vì vượt ngưỡng' if usage.stopped else ''}.",
             "- LLM chỉ thấy câu gốc, tên hãng, kiểu viết — không thấy câu trả lời / chunk.", ""]
    lines += count_lines(rows)
    lines += overlap_lines(rows)
    lines += manual_lines(rows)
    lines += gap_lines(plan)
    lines += plan_list_lines(plan)
    return "\n".join(lines) + "\n"


def count_lines(rows: list[dict]) -> list[str]:
    by_part_airline = Counter((row["part"], "+".join(row["airlines"])) for row in rows)
    by_part_style = Counter((row["part"], row["style"]) for row in rows)
    lines = ["## Số câu", "", "| Phần | Hãng | Câu |", "|---|---|---|"]
    lines += [f"| {part} | {airlines} | {number} |" for (part, airlines), number in sorted(by_part_airline.items())]
    lines += [f"| **Tổng** | | {len(rows)} |", "", "| Phần | Kiểu | Câu |", "|---|---|---|"]
    lines += [f"| {part} | {style} | {number} |" for (part, style), number in sorted(by_part_style.items())]
    lines.append("")
    return lines


def overlap_lines(rows: list[dict]) -> list[str]:
    import statistics
    lines = ["## Overlap từ với câu gốc (trước viết lại = 1,0)", "",
             "| Phần | Câu | Trung bình | Trung vị | > 0,5 |", "|---|---|---|---|---|"]
    for part in sorted({row["part"] for row in rows}):
        values = [row["heading_overlap"] for row in rows if row["part"] == part]
        above = sum(value > OVERLAP_MAX for value in values)
        lines.append(f"| {part} | {len(values)} | {statistics.mean(values):.3f} | {statistics.median(values):.3f} | "
                     f"{above} |")
    lines += ["", "Phần D không kiểm overlap (câu gốc do Claude soạn, không có chunk đáp án).", ""]
    return lines


def manual_lines(rows: list[dict]) -> list[str]:
    manual = [row for row in rows if row["needs_manual"]]
    lines = [f"## needs_manual ({len(manual)})", "", "| id | Kiểu | Câu mới | Lỗi | Overlap |", "|---|---|---|---|---|"]
    lines += [f"| {row['id']} | {row['style']} | {cell(row['question'])} | {', '.join(row['manual_reasons'])} | "
              f"{row['heading_overlap']} |" for row in manual]
    lines.append("")
    return lines


def gap_lines(plan: dict) -> list[str]:
    vj_a = sum(1 for task in plan["tasks"] if task["part"] == "A" and task["airlines"] == ["VJ"])
    lines = ["## Khoảng trống của kho / giới hạn chọn mẫu", ""]
    lines += [f"- {gap}" for gap in KB_GAPS]
    lines += [f"- Phần A VJ có {vj_a} / {PART_A_PER_AIRLINE} câu: giới hạn ≤ {PAGE_CAP} câu / trang VJ, Almaty ≤ "
              f"{ALMATY_CAP}, ≤ {TOPIC_CAP} câu / topic, ≤ {GUIDE_MAX} câu cẩm nang — hết câu bù hợp lệ.",
              f"- Giới hạn ≤ {PAGE_CAP} câu / trang chỉ áp cho VJ: câu VN đều thuộc 1 trang FAQ (support/faq#<nhóm>, "
              "16 nhóm); ≤ 10 / nhóm chỉ còn tối đa 139 < 165 câu. Số câu VN theo nhóm: xem bảng dưới.", ""]
    return lines


def plan_list_lines(plan: dict) -> list[str]:
    lines = []
    for title, key in (("Câu cẩm nang VJ bị loại", "guide_dropped"), ("Câu bỏ vì cùng đáp án", "near_dup_dropped"),
                       ("Câu cắt vì trang quá giới hạn", "page_cut")):
        lines += removed_lines(title, plan[key])
    lines += ["", f"## Câu trang FAQ VJ bù vào ({len(plan['added'])})", "", "| faq_id | Topic | Câu | Thay |",
              "|---|---|---|---|"]
    lines += [f"| {item['faq_id']} | {item['topic']} | {cell(item['question'])} | {item['replaces']} |"
              for item in plan["added"]]
    lines += ["", "## Số câu phần A theo trang (> 5 câu)", "", "| Trang | Câu |", "|---|---|"]
    lines += [f"| {url} | {number} |" for url, number in plan["page_counts"].items() if number > 5]
    lines += ["", f"## Phần C — giữ {len(plan['c_kept'])} cặp", "", "| VJ | VN | Điểm 2.1b | Lý do |",
              "|---|---|---|---|"]
    lines += [f"| {item['vj']} | {item['vn']} | {item['score'] if item['score'] is not None else 'mới'} | "
              f"{item['reason']} |" for item in plan["c_kept"]]
    lines += ["", f"### Cặp cũ bị loại ({len(plan['c_dropped'])})", "", "| VJ | VN | Điểm | Lý do |",
              "|---|---|---|---|"]
    lines += [f"| {item['vj']} | {item['vn']} | {item['score']} | {item['reason']} |" for item in plan["c_dropped"]]
    kept = [item for item in plan["d_checked"] if item["kept"]]
    lines += ["", f"## Phần D — {len(kept)} câu (kiểm vắng mặt: từ khoá có dấu + bỏ dấu trên tiêu đề, section, nội "
                  "dung của mọi chunk)", "", f"Người dùng loại: {', '.join(D_REMOVED_BY_USER)}.", "",
              "| Hãng | Câu gốc | Từ khoá | Chunk chứa | Giữ |", "|---|---|---|---|---|"]
    lines += [f"| {item['airline']} | {cell(item['question'])} | {', '.join(item['keywords'])} | {item['hits']} | "
              f"{'✅' if item['kept'] else '✗ ' + item.get('note', 'có nội dung liên quan')} |"
              for item in plan["d_checked"]]
    groups = plan["part_b_groups"]
    lines += ["", "## Phần B — nhóm của 45 câu gốc", "", "| faq_id | Nhóm |", "|---|---|"]
    lines += [f"| {faq_id} | {label} |" for faq_id, label in groups.items()]
    lines.append("")
    return lines


# ── chung ─────────────────────────────────────────────────────────────────────────────────────────────────────

def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", unicodedata.normalize("NFC", text).lower().replace("đ", "d"))
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


def content_words(text: str) -> set[str]:
    """Từ nội dung đã bỏ dấu (so overlap / trùng ý): bỏ tên hãng, từ dừng, số mục đầu câu."""
    text = AIRLINE_WORDS.sub(" ", strip_numbering(unicodedata.normalize("NFC", text).lower()))
    stop = {fold(word) for word in STOPWORDS}
    return {word for word in WORD.findall(fold(text)) if word not in stop and len(word) > 1}


def jaccard(left: set[str], right: set[str]) -> float:
    return len(left & right) / max(len(left | right), 1)


def cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


if __name__ == "__main__":
    main()
