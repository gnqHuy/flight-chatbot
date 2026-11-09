"""
Dựng report.html (1 file, mở bằng trình duyệt, không cần mạng) từ thư mục log của một lần chạy.

Tự chạy ở cuối mỗi lệnh `kb.run`. Dựng lại cho thư mục cũ:
    python -m app.services.data_pipeline.kb.stage_report crawler_logs/kb_runs/20261109_144127_2989cfc0
"""
import json
import os
import sys


def _jsonl(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _json(path: str, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _read(path: str) -> str | None:
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        text = f.read()
    # bỏ 2 dòng tiêu đề "# URL: ..." do stage_log ghi thêm
    lines = text.split("\n")
    while lines and lines[0].startswith("# "):
        lines.pop(0)
    return "\n".join(lines).lstrip("\n")


def collect(run_dir: str) -> dict:
    sample = _json(os.path.join(run_dir, "00_sample.json"), {}) or {}
    stats = _json(os.path.join(run_dir, "00_stats.json"), {}) or {}
    fetch = {r["url_id"]: r for r in _jsonl(os.path.join(run_dir, "02_fetch.jsonl"))}
    extract = {r["url_id"]: r for r in _jsonl(os.path.join(run_dir, "03_extract.jsonl"))}
    fmt = {r["url_id"]: r for r in _jsonl(os.path.join(run_dir, "04_format.jsonl"))}
    chunks: dict[int, list] = {}
    for c in _jsonl(os.path.join(run_dir, "05_chunk.jsonl")):
        chunks.setdefault(c["url_id"], []).append(c)
    points: dict[int, list] = {}
    for p in _jsonl(os.path.join(run_dir, "06_index.jsonl")):
        points.setdefault(p["url_id"], []).append(p)
    ipages = {r["url_id"]: r for r in _jsonl(os.path.join(run_dir, "06_index_pages.jsonl"))}
    promos = {p["url_id"]: p for p in _jsonl(os.path.join(run_dir, "05_promotions.jsonl"))}
    picked = {r["url_id"]: r for r in sample.get("picked", [])}

    ids = list(picked) + [i for src in (fetch, extract, fmt, chunks) for i in src if i not in picked]
    seen, rows = set(), []
    for uid in ids:
        if uid in seen:
            continue
        seen.add(uid)
        base = {**(fmt.get(uid) or {}), **(extract.get(uid) or {}), **(fetch.get(uid) or {}), **(picked.get(uid) or {})}
        f_json = _json(os.path.join(run_dir, "04_format", f"{uid}.json"), {}) or {}
        rows.append({
            "id": uid, "url": base.get("url") or (chunks.get(uid) or [{}])[0].get("metadata", {}).get("source_url"),
            "tier": base.get("tier") or (chunks.get(uid) or [{}])[0].get("tier"),
            "title": base.get("title") or "", "tier_rule": base.get("tier_rule") or "",
            "airline": base.get("airline") or (chunks.get(uid) or [{}])[0].get("metadata", {}).get("airline")
            or "", "sample": picked.get(uid), "fetch": fetch.get(uid), "extract": extract.get(uid),
            "text": _read(os.path.join(run_dir, "03_extract", f"{uid}.txt")),
            "format": fmt.get(uid), "doc": f_json.get("formatted"), "chunks": chunks.get(uid, []),
            "points": points.get(uid, []), "index": ipages.get(uid), "promo": promos.get(uid),
        })
    return {"run": os.path.basename(os.path.normpath(run_dir)), "sample": {k: v for k, v in sample.items()
                                                                           if k != "picked"},
            "stats": stats, "rows": rows}


def build(run_dir: str) -> str:
    data = json.dumps(collect(run_dir), ensure_ascii=False, default=str).replace("</", "<\\/")
    out = os.path.join(run_dir, "report.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(TEMPLATE.replace("__DATA__", data))
    return out


TEMPLATE = r"""<!DOCTYPE html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Pipeline report</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1d2433;--mute:#6b7385;--line:#e4e7ec;--ok:#1f9d55;--okbg:#e6f6ec;
--skip:#6b7385;--skipbg:#eef0f3;--warn:#b7791f;--warnbg:#fdf3e1;--err:#c53030;--errbg:#fdeaea;--acc:#2f5bd3;--accbg:#eaf0fd}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
header{padding:20px 28px 8px}h1{font-size:20px;margin:0 0 4px}.sub{color:var(--mute);font-size:13px}
main{padding:8px 28px 40px;max-width:1400px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin:12px 0}
.card h2{font-size:14px;margin:0 0 12px;color:var(--mute);font-weight:600;text-transform:uppercase;letter-spacing:.04em}
.funnel{display:grid;grid-template-columns:repeat(6,1fr);gap:10px}
.fstep{border:1px solid var(--line);border-radius:8px;padding:10px 12px;position:relative;overflow:hidden}
.fstep .bar{position:absolute;left:0;bottom:0;height:4px;background:var(--acc)}
.fstep .n{font-size:24px;font-weight:650}.fstep .l{color:var(--mute);font-size:12px}
.fstep .x{font-size:12px;color:var(--mute);margin-top:4px;min-height:18px}
.toolbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
.chip{border:1px solid var(--line);background:#fff;border-radius:999px;padding:4px 12px;cursor:pointer;font-size:13px}
.chip.on{background:var(--ink);color:#fff;border-color:var(--ink)}
input[type=search]{border:1px solid var(--line);border-radius:8px;padding:6px 10px;min-width:260px;font:inherit}
table{width:100%;border-collapse:collapse}th{text-align:left;font-size:12px;color:var(--mute);font-weight:600;padding:6px 8px;border-bottom:1px solid var(--line)}
td{padding:8px;border-bottom:1px solid var(--line);vertical-align:top}tr.row{cursor:pointer}tr.row:hover td{background:#fafbfc}
tr.row.open td{background:var(--accbg)}
.url{font-size:12px;color:var(--mute);word-break:break-all}.title{font-weight:550}
.pill{display:inline-block;border-radius:6px;padding:2px 7px;font-size:12px;white-space:nowrap}
.ok{background:var(--okbg);color:var(--ok)}.skip{background:var(--skipbg);color:var(--skip)}
.warn{background:var(--warnbg);color:var(--warn)}.err{background:var(--errbg);color:var(--err)}.none{color:#c0c5cf}
.tag{display:inline-block;background:var(--skipbg);border-radius:4px;padding:1px 6px;font-size:12px;margin:0 4px 4px 0}
.detail td{background:#fbfcfe;padding:0}.dwrap{padding:14px 18px 18px}
.tabs{display:flex;gap:4px;border-bottom:1px solid var(--line);margin-bottom:12px}
.tab{padding:6px 12px;cursor:pointer;border-bottom:2px solid transparent;color:var(--mute)}.tab.on{color:var(--ink);border-color:var(--acc);font-weight:600}
pre{white-space:pre-wrap;word-break:break-word;background:#fff;border:1px solid var(--line);border-radius:8px;padding:12px;margin:0;
font:12.5px/1.55 ui-monospace,SFMono-Regular,Consolas,monospace;max-height:520px;overflow:auto}
.kv{display:grid;grid-template-columns:180px 1fr;gap:4px 14px;font-size:13px}.kv div:nth-child(odd){color:var(--mute)}
.sec{border:1px solid var(--line);border-radius:8px;background:#fff;margin-bottom:8px}
.sec .h{padding:6px 10px;border-bottom:1px solid var(--line);font-size:12px;color:var(--mute);display:flex;justify-content:space-between;gap:8px}
.sec .b{padding:8px 10px;font-size:13px}.pw{white-space:pre-wrap}
.two{display:grid;grid-template-columns:1fr 1fr;gap:12px}
details summary{cursor:pointer;color:var(--acc);font-size:12px;margin:6px 0}
.why{background:var(--accbg);border-radius:8px;padding:8px 12px;margin-bottom:12px;font-size:13px}
.empty{color:var(--mute);font-style:italic}
mark{background:#ffe08a;border-radius:3px;padding:0 2px}
</style></head><body>
<header><h1>Kết quả pipeline kho tri thức</h1><div class="sub" id="sub"></div></header>
<main>
<div class="card"><h2>Phễu qua các bước</h2><div class="funnel" id="funnel"></div></div>
<div class="card" id="samplecard" style="display:none"><h2>Cách chọn mẫu</h2><div id="sampletext"></div></div>
<div class="card"><h2>Từng URL — bấm một dòng để xem chi tiết</h2>
<div class="toolbar" id="chips"></div>
<table><thead><tr><th>#</th><th>Hãng</th><th>Tầng</th><th>Trang</th><th>Tải</th><th>Trích</th><th>LLM</th><th>Chunk</th><th>Qdrant</th></tr></thead>
<tbody id="tb"></tbody></table></div>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>
const D=JSON.parse(document.getElementById('data').textContent);
const esc=s=>(s==null?'':String(s)).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const P=(cls,t)=>`<span class="pill ${cls}">${esc(t)}</span>`;
function st(r,stage){
  if(stage==='fetch'){const f=r.fetch;if(!f)return P('none','—');return f.status==='ERROR'?P('err','lỗi'):P('ok',`${f.method} ${f.http}`)}
  if(stage==='extract'){const e=r.extract;if(!e)return P('none','—');
    if(e.status==='EXTRACTED')return P('ok',`${(e.text_len||0).toLocaleString()} ký tự`);
    if(e.status==='SKIPPED')return P('skip',`bỏ: ${e.skip_reason}`);return P('err',e.status)}
  if(stage==='format'){const f=r.format;if(!f)return P('none','—');
    if(f.status==='FORMATTED')return P('ok',`${f.n_sections} mục`);
    if(f.status==='NEEDS_REVIEW')return P('warn','cần xem: '+((f.validation||{}).issues||[]).join(', '));
    if(f.status==='SKIPPED')return P('skip',`bỏ: ${f.skip_reason}`);return P('err',f.status)}
  if(stage==='chunk'){return r.chunks.length?P('ok',`${r.chunks.length} chunk`):P('none','—')}
  if(stage==='index'){if(r.points.length)return P('ok',`${r.points.length} point`);
    if(r.index&&r.index.status==='SKIPPED')return P('skip',`bỏ: ${r.index.skip_reason}`);return P('none','—')}
}
function outcome(r){
  if(r.points.length)return 'indexed';
  if((r.fetch&&r.fetch.status==='ERROR')||(r.format&&r.format.status==='ERROR'))return 'error';
  if(r.format&&r.format.status==='NEEDS_REVIEW')return 'review';
  if((r.extract&&r.extract.status==='SKIPPED')||(r.format&&r.format.status==='SKIPPED')||(r.index&&r.index.status==='SKIPPED'))return 'skipped';
  return 'other';
}
// tiêu đề
const R=D.rows, tok=R.reduce((a,r)=>a+((r.format||{}).tokens||0),0);
document.getElementById('sub').innerHTML=`Lần chạy <b>${esc(D.run)}</b> · ${R.length} URL · ${tok.toLocaleString()} token LLM`;
// phễu
const steps=[['URL đầu vào',R.length,''],
 ['Tải được',R.filter(r=>r.fetch&&r.fetch.status!=='ERROR').length,cnt(R.filter(r=>r.fetch&&r.fetch.status==='ERROR').length,'lỗi tải')],
 ['Có nội dung',R.filter(r=>r.extract&&r.extract.status==='EXTRACTED').length,reasons(R.map(r=>r.extract).filter(e=>e&&e.status==='SKIPPED').map(e=>e.skip_reason))],
 ['LLM đạt',R.filter(r=>r.format&&r.format.status==='FORMATTED').length,cnt(R.filter(r=>r.format&&r.format.status==='NEEDS_REVIEW').length,'cần xem tay')],
 ['Có chunk',R.filter(r=>r.chunks.length).length,`${R.reduce((a,r)=>a+r.chunks.length,0)} chunk`],
 ['Vào Qdrant',R.filter(r=>r.points.length).length,`${R.reduce((a,r)=>a+r.points.length,0)} point`+(R.filter(r=>r.index&&r.index.status==='SKIPPED').length?` · ${R.filter(r=>r.index&&r.index.status==='SKIPPED').length} hết hạn`:'')]];
function cnt(n,l){return n?`${n} ${l}`:''}
function reasons(a){const m={};a.forEach(x=>m[x]=(m[x]||0)+1);return Object.entries(m).map(([k,v])=>`${v} ${k}`).join(' · ')}
const max=Math.max(1,R.length);
document.getElementById('funnel').innerHTML=steps.map(([l,n,x])=>`<div class="fstep"><div class="n">${n}</div><div class="l">${l}</div><div class="x">${esc(x)}</div><div class="bar" style="width:${100*n/max}%"></div></div>`).join('');
// mẫu
if(D.sample&&D.sample.n){document.getElementById('samplecard').style.display='';
 document.getElementById('sampletext').innerHTML=`<p style="margin:0 0 6px">--sample ${D.sample.n} (seed ${D.sample.seed}). Lấy các URL đang bật, thuộc tầng được xử lý và <b>chưa tải</b>; chia nhóm theo (hãng, tầng); xáo ngẫu nhiên trong nhóm; rồi xoay vòng <b>hãng → tầng</b> để mẫu có đủ hãng và nhiều tầng. Chạy lại cùng seed ra cùng mẫu (bỏ những URL đã tải); đổi <code>--seed</code> để lấy mẫu khác.</p>
 <div class="sub">Số URL chưa tải theo nhóm: ${Object.entries(D.sample.group_sizes||{}).map(([k,v])=>`<span class="tag">${esc(k)}: ${v}</span>`).join('')}</div>`}
// lọc
const F=[['all','Tất cả'],['indexed','Đã vào Qdrant'],['skipped','Bị bỏ'],['review','Cần xem tay'],['error','Lỗi']];
let cur='all',q='',open=null;
document.getElementById('chips').innerHTML=F.map(([k,l])=>`<span class="chip${k==='all'?' on':''}" data-k="${k}">${l} (${k==='all'?R.length:R.filter(r=>outcome(r)===k).length})</span>`).join('')+'<input type="search" id="q" placeholder="Tìm URL, tiêu đề, nội dung…">';
document.querySelectorAll('.chip').forEach(c=>c.onclick=()=>{cur=c.dataset.k;document.querySelectorAll('.chip').forEach(x=>x.classList.toggle('on',x===c));render()});
document.getElementById('q').oninput=e=>{q=e.target.value.toLowerCase();render()};
function title(r){return (r.doc&&r.doc.title)||r.title||''}
function render(){
  const tb=document.getElementById('tb');let h='';
  R.forEach((r,i)=>{
    if(cur!=='all'&&outcome(r)!==cur)return;
    if(q&&!((r.url||'')+title(r)+(r.text||'')).toLowerCase().includes(q))return;
    h+=`<tr class="row${open===r.id?' open':''}" data-id="${r.id}"><td>${i+1}</td><td>${esc(r.airline)}</td><td><span class="tag">${esc(r.tier)}</span></td>
    <td><div class="title">${esc(title(r))||'<span class=empty>(không có tiêu đề)</span>'}</div><div class="url">${esc(r.url)}</div></td>
    <td>${st(r,'fetch')}</td><td>${st(r,'extract')}</td><td>${st(r,'format')}</td><td>${st(r,'chunk')}</td><td>${st(r,'index')}</td></tr>`;
    if(open===r.id)h+=`<tr class="detail"><td colspan="9"><div class="dwrap">${detail(r)}</div></td></tr>`;
  });
  tb.innerHTML=h||'<tr><td colspan="9" class="empty">Không có URL nào khớp.</td></tr>';
  tb.querySelectorAll('tr.row').forEach(tr=>tr.onclick=()=>{const id=+tr.dataset.id;open=open===id?null:id;render()});
  tb.querySelectorAll('.tab').forEach(t=>t.onclick=e=>{e.stopPropagation();const w=t.closest('.dwrap');
    w.querySelectorAll('.tab').forEach(x=>x.classList.toggle('on',x===t));
    w.querySelectorAll('.pane').forEach(p=>p.style.display=p.dataset.p===t.dataset.p?'':'none')});
}
function detail(r){
  const tabs=[['ov','Tổng quan'],['tx','Văn bản trích'],['llm','LLM'],['ch',`Chunk (${r.chunks.length})`],['qd',`Qdrant (${r.points.length})`]];
  const f=r.fetch||{},e=r.extract||{},fm=r.format||{},v=fm.validation||{};
  let ov=`${r.sample?`<div class="why">Vì sao được chọn: ${esc(r.sample.why)}</div>`:''}<div class="kv">
  <div>URL</div><div><a href="${esc(r.url)}" target="_blank">${esc(r.url)}</a></div>
  <div>Tầng / luật</div><div>${esc(r.tier)} · ${esc(r.tier_rule)}</div>
  <div>Tải</div><div>${esc(f.method||'—')} · HTTP ${esc(f.http||'—')} · ${f.gz_bytes?(f.gz_bytes/1024).toFixed(1)+' KB nén':''} ${f.error?'<span class="pill err">'+esc(f.error)+'</span>':''}</div>
  <div>File gốc</div><div class="url">${esc(f.file||'—')}</div>
  <div>Trích</div><div>${esc(e.status||'—')} ${e.skip_reason?P('skip',e.skip_reason):''} · ${e.text_len||0} ký tự · mật độ link ${e.link_density??'—'} · ${e.n_sentences??'—'} câu · ${e.n_images??'—'} ảnh ${e.duplicate_of_url_id?'· trùng với #'+e.duplicate_of_url_id:''}</div>
  <div>LLM</div><div>${esc(fm.status||'—')} · ${fm.tokens||0} token · ${esc(fm.model||'')}</div>
  <div>Kiểm tra</div><div>tỉ lệ độ dài <b>${v.length_ratio??'—'}</b> (cho phép 0.2–2.5) · số không có trong nguồn: ${(v.missing_numbers||[]).length?(v.missing_numbers.map(n=>'<mark>'+esc(n)+'</mark>').join(' ')):'không'}</div>
  </div>`;
  const tx=r.text?`<pre>${esc(r.text)}</pre>`:'<div class="empty">Không có văn bản (trang bị bỏ trước bước trích hoặc rỗng).</div>';
  let llm='<div class="empty">Chưa qua LLM.</div>';
  if(r.doc){const d=r.doc;
    llm=`<div class="kv" style="margin-bottom:10px"><div>Tiêu đề</div><div><b>${esc(d.title)}</b></div><div>Tóm tắt</div><div>${esc(d.summary)}</div>
    <div>Phạm vi</div><div>${esc(d.scope)}</div><div>Hiệu lực</div><div>${esc(d.effective_date||'—')} → ${esc(d.valid_until||'không ghi')}</div></div>`;
    if(d.promo)llm+=`<div class="sec"><div class="h"><span>Khối khuyến mãi (→ flight_promotions)</span></div><div class="b"><pre style="border:0;padding:0">${esc(JSON.stringify(d.promo,null,2))}</pre></div></div>`;
    llm+=(d.sections||[]).map(s=>`<div class="sec"><div class="h"><span>${esc((s.path||[]).join(' › '))}</span><span>${(s.text||'').length} ký tự</span></div><div class="b pw">${esc(s.text)}</div></div>`).join('');
    llm=`<div class="two"><div>${llm}</div><div><div class="sub" style="margin-bottom:6px">Văn bản gốc để so</div>${tx}</div></div>`;}
  const ch=r.chunks.length?r.chunks.map(c=>`<div class="sec"><div class="h"><span>#${c.chunk_index} · ${esc(c.section||'(đầu trang)')}</span><span>${c.tokens} token${c.valid_until?' · hết hạn '+esc(c.valid_until):''}${c.metadata&&c.metadata.is_faq?' · FAQ':''}</span></div>
    <div class="b"><div class="pw">${esc(c.text)}</div><details><summary>embed_text — thứ được embed</summary><pre>${esc(c.embed_text)}</pre></details>
    ${c.parent_text?`<details><summary>parent_text — ngữ cảnh đưa cho LLM khi trả lời</summary><pre>${esc(c.parent_text)}</pre></details>`:''}
    <details><summary>metadata</summary><pre>${esc(JSON.stringify(c.metadata,null,2))}</pre></details></div></div>`).join('')
    :'<div class="empty">Không có chunk.</div>';
  const qd=r.points.length?`<table><thead><tr><th>point id</th><th>mục</th><th>scope</th><th>hạn</th><th>dense</th><th>sparse (số token)</th></tr></thead><tbody>${
    r.points.map(p=>`<tr><td class="url">${esc(p.point_id)}</td><td>${esc(p.section||'—')}</td><td>${esc(p.scope)}</td><td>${p.valid_until_int===99991231?'không':esc(p.valid_until_int)}</td><td>${p.dense_dim} chiều</td><td>${p.sparse_nnz}</td></tr>`).join('')}</tbody></table>`
    :'<div class="empty">Chưa nạp Qdrant.</div>';
  const panes={ov,tx,llm,ch,qd};
  return `<div class="tabs">${tabs.map(([k,l],i)=>`<div class="tab${i?'':' on'}" data-p="${k}">${l}</div>`).join('')}</div>`+
    tabs.map(([k],i)=>`<div class="pane" data-p="${k}" style="${i?'display:none':''}">${panes[k]}</div>`).join('');
}
render();
</script></body></html>"""


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    print(build(sys.argv[1]))