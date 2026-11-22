"""
build_final_prompt(plan) → (system_template, module_names) — ghép system prompt final-v2 cho 1 lượt.

Chọn module theo ContextTag của các phần cần LLM (plan.llm_parts của graph/response_templates); MULTI khi có từ 2 loại
nội dung trở lên (ASKED_FLIGHT đi kèm chính sách, không tính là 1 loại riêng). Context chính sách có từ 2 mục
"▶ HÃNG" → thêm POLICY_BY_AIRLINE (khuôn chia mục theo hãng). Thứ tự cố định:
FINAL_BASE → các module (theo thứ tự MODULES) → DATA_BLOCK (dữ liệu lượt này, đặt cuối).
system_template còn các biến {lang} {known_info} {prewritten} {context} {history} — final_response_node điền.
"""
from app.ai_orchestrator.graph.prompts.final.base import DATA_BLOCK, FINAL_BASE
from app.ai_orchestrator.graph.prompts.final.modules import MODULES
from app.ai_orchestrator.rag import retrieval
from app.core.constants import ContextTag

GREETING_PREFIX = "[HỆ THỐNG]"           # response_templates.GREETING_HINT
MODULE_TAGS = (                          # (đầu phần node_results, module)
    (ContextTag.POLICY_INFO, "POLICY"),
    (retrieval.POLICY_NOT_FOUND, "POLICY"),
    (ContextTag.ASKED_FLIGHT, "ASKED_FLIGHT"),
    (ContextTag.PROMO_INFO, "PROMO"),
    (retrieval.PROMO_NOT_FOUND_PREFIX, "PROMO"),
    (ContextTag.FLIGHT_ANALYSIS, "FLIGHT_ANALYSIS"),
    (ContextTag.OUT_OF_SCOPE, "OUT_OF_SCOPE"),
    (GREETING_PREFIX, "GREETING"),
)
# luôn đi cùng chính sách → không làm lượt thành "nhiều yêu cầu"
ADD_ON_MODULES = frozenset({"ASKED_FLIGHT", "POLICY_BY_AIRLINE"})
MULTI_MIN_KINDS = 2
AIRLINE_SECTION = "▶ HÃNG "              # retrieval._policy_context: mỗi hãng có chunk 1 mục
BY_AIRLINE_MIN = 2


def build_final_prompt(plan) -> tuple[str, list[str]]:
    """plan: response_templates.ResponsePlan (hoặc vật có .llm_parts)."""
    return build_final_prompt_for_parts(plan.llm_parts)


def build_final_prompt_for_parts(parts: list[str]) -> tuple[str, list[str]]:
    """Như build_final_prompt nhưng nhận thẳng danh sách phần dữ liệu (playground: chỉ có 1 context chính sách)."""
    names = select_modules(parts)
    sections = [FINAL_BASE]
    if names:
        sections.append("# Hướng dẫn theo loại dữ liệu trong <du_lieu>")
        sections += [MODULES[name] for name in names]
    sections.append(DATA_BLOCK)
    return "\n\n".join(sections), names


def select_modules(parts: list[str]) -> list[str]:
    found: set[str] = set()
    for part in parts:
        for prefix, name in MODULE_TAGS:
            if part.startswith(prefix):
                found.add(name)
        if part.startswith(ContextTag.POLICY_INFO) and part.count(AIRLINE_SECTION) >= BY_AIRLINE_MIN:
            found.add("POLICY_BY_AIRLINE")
    if len(found - ADD_ON_MODULES) >= MULTI_MIN_KINDS:
        found.add("MULTI")
    return [name for name in MODULES if name in found]
