"""
app/ai_orchestrator/graph/prompts/final/ — system prompt LẮP GHÉP của bước soạn câu trả lời (final-v2).

  base.py      FINAL_BASE: vai trò, giọng văn, nguồn sự thật (<du_lieu> / <trang_thai> / <lich_su>), luật chung.
  modules.py   MODULES: mỗi loại dữ liệu cần LLM (chính sách, chuyến khách hỏi, khuyến mãi, so sánh chuyến, ngoài phạm
               vi, chào hỏi, nhiều yêu cầu) 1 khối tự chứa quy tắc độ dài + mẫu định dạng.
  compose.py   build_final_prompt(plan) → (system_template, module_names): chỉ ghép module của lượt này.
Vì sao lắp ghép: prompt v1 một khối (mọi quy tắc cho mọi chế độ) dài, LLM hay áp nhầm quy tắc của phần khác (vd luật
bảng so sánh chuyến vào câu chính sách) và tốn token cho phần không dùng.
"""
