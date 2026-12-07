"""
scripts/knowledge_base/extract_dry_run_reports/report_locked_dry_run.py — báo cáo chạy thử extract D1g (chốt D1f; gọi từ scripts/knowledge_base/05_dry_run_extract run / report).

summary.md: mọi trang khác d1f_dryrun (thay đổi được duyệt DUY NHẤT: ticket-purchase-contact IMAGE_ONLY → HUB), trạng
thái hãng × tầng, nhóm trùng, hàng đợi đọc ảnh. Đọc: d1f_dryrun/pages. Không DB, không LLM.
"""
from pathlib import Path

from scripts.knowledge_base.extract_dry_run_reports import report_pages_and_repeats, report_title_and_table_changes, report_approved_changes

APPROVED = {"ticket-purchase-contact": ("IMAGE_ONLY", "HUB")}


def write_all(results: list, d1f_pages: Path, out: Path, faq_report: dict) -> None:
    report_pages_and_repeats._write_pages(results, out / "pages")
    before = report_title_and_table_changes.read_d1_pages(d1f_pages)
    changes = []
    for result in results:
        old = before.get(result.url)
        if old is None:
            changes.append((result.url, "trang mới", False))
            continue
        for name, was, now in (("lý do bỏ", old["reason"], result.reason), ("tiêu đề", old["title"], result.title),
                               ("chữ", old["text"], result.text)):
            if was != now:
                approved = name == "lý do bỏ" and APPROVED.get(result.url.split("/vi/")[-1]) == (was, now)
                detail = f"{name}: {was} → {now}" if name != "chữ" else "chữ"
                changes.append((result.url, detail, approved))
    changes += [(url, "mất trang", False) for url in set(before) - {result.url for result in results}]
    outside = [change for change in changes if not change[2]]
    lines = [f"- {url.split('/vi/')[-1]}: {detail} — {'đã duyệt' if approved else 'NGOÀI PHẦN ĐÃ DUYỆT'}"
             for url, detail, approved in changes] or ["(không có)"]
    sections = [f"## Thay đổi so với d1f_dryrun ({len(changes)}; ngoài phần đã duyệt: {len(outside)})\n\n" + "\n".join(lines),
                report_approved_changes._status_section(results), report_approved_changes._duplicates_section(results),
                report_approved_changes._image_queue_section(results)]
    (out / "summary.md").write_text("# Chạy thử extract D1g (27/11/2026)\n\n" + "\n\n".join(sections) + "\n",
                                    encoding="utf-8")
    print(f"{len(results)} trang → {out}; thay đổi ngoài phần đã duyệt: {len(outside)}")
