"""Render the search result as a standalone, offline screening report."""

from html import escape
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote

from records import source_fingerprint


STYLE = """
:root{color-scheme:light;--ink:#182d33;--muted:#435c62;--line:#cbd8d6;--paper:#f1f5f3;--accent:#075f55}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.6 system-ui,sans-serif}
main{max-width:920px;margin:auto;padding:2.5rem clamp(1rem,5vw,3rem) 4rem}
header{border-top:5px solid var(--accent);border-bottom:1px solid var(--line);padding:1.3rem 0}
h1,h2,h3,p{margin:.2em 0 .55em}
h1{font-family:Georgia,"Noto Serif CJK SC",serif;font-size:clamp(1.85rem,5vw,2.8rem);line-height:1.2}
h2{margin-top:1.55em;font-size:1.35rem}
h3{font-size:1.07rem;line-height:1.45}
nav{display:flex;flex-wrap:wrap;gap:.45rem 1rem;margin-top:1rem}
a{color:var(--accent);text-underline-offset:.2em}
article,.panel{background:white;border:1px solid var(--line);padding:1rem clamp(.8rem,3vw,1.4rem);margin:.75rem 0;border-radius:.35rem}
.pending article{border-left:4px solid #91621c}
small,.meta{color:var(--muted)}
code,pre{overflow-wrap:anywhere;white-space:pre-wrap}
mark{background:#f5e6b9;color:inherit}
summary{cursor:pointer;color:var(--accent);font-weight:600;padding:.35rem 0}
blockquote{margin:.45rem 0 .65rem;padding:.4rem .75rem;border-left:3px solid var(--line);overflow-wrap:anywhere}
label{display:block;margin:.55rem 0}
input,select,textarea,button{font:inherit;padding:.35rem;max-width:100%}
input[type=text],textarea{width:100%}
button{background:var(--accent);color:white;border:0;border-radius:.25rem;padding:.55rem .9rem;cursor:pointer}
:focus-visible{outline:3px solid #91621c;outline-offset:3px}
@media print{nav,form,.export{display:none}body{background:white}article{break-inside:avoid}}
"""
CLIENT = """
const output = document.getElementById('review-message');
function exportReviews() {
  const result = [];
  for (const form of document.querySelectorAll('form[data-record]')) {
    const values = new FormData(form);
    if (!values.get('decision')) continue;
    const reason = values.get('reason').trim();
    const quote = values.get('quote').trim();
    if (!reason || quote.length < 12) {
      output.textContent = '请填写判断理由，并逐字复制至少 12 个字符的原文。';
      form.elements[!reason ? 'reason' : 'quote'].focus();
      return;
    }
    const key = values.get('location');
    const evidence = JSON.parse(key);
    evidence.quote = quote;
    if (values.get('confirms')) evidence.confirms = values.get('confirms');
    const review = {record_id: form.dataset.record, decision: values.get('decision'), reason, evidence: [evidence]};
    if (review.decision === 'supporting') {
      review.decision = 'include';
      review.role = 'supporting';
    }
    result.push(review);
  }
  if (!result.length) {
    output.textContent = '请先记录至少一条复核判断。';
    return;
  }
  const caseId = JSON.parse(document.getElementById('case-id').textContent);
  const file = new Blob([JSON.stringify({case_id: caseId, screening_reviews: result}, null, 2) + '\\n'], {type:'application/json'});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(file);
  link.download = 'screening-reviews.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  output.textContent = '已导出 ' + result.length + ' 条判断。重跑时用 --reviews 读取并验真。';
}
document.querySelectorAll('form[data-record]').forEach(form => form.addEventListener('submit', event => event.preventDefault()));
document.getElementById('export-reviews').addEventListener('click', exportReviews);
"""

STATUS = {"complete": "已完成", "partial": "部分完成", "empty": "结果为空", "error": "运行失败",
          "needs_extraction": "材料待提取"}
DECISIONS = {"include": "纳入", "context": "作为背景", "exclude": "排除"}
REASONS = {
    "required_concepts_unconfirmed": "必选概念证据不足",
    "required_passage_unconfirmed": "指定方法或样本证据不足",
    "cross_sentence_only": "近邻词项跨句，需要判断上下文",
    "required_terms_not_co_located": "要求的词项未出现在同一证据范围",
    "retained_retraction_or_withdrawal": "留存来源记录撤回或撤稿",
    "reviewed_context": "人工复核后保留为背景",
    "reviewed_exclude": "人工复核后排除",
    "requested_count_underfilled": "候选数量低于要求",
    "scope_passage_unconfirmed": "有候选仍待确认必选证据",
    "metadata_conflicts": "书目来源存在冲突",
    "source_windows_incomplete": "实际提供的来源页不完整",
    "outside_reference_scope": "超出指定引文路径",
}


def e(value):
    return escape(str(value)) if value is not None else ""


def label(code):
    return REASONS.get(code, str(code).replace("_", " "))


def locator_text(source):
    return " · ".join(str(value) for value in (
        source.get("provider"), source.get("path"), source.get("field_pointer", source.get("pointer"))
    ) if value)


def list_html(items):
    return "<ul>" + "".join(f"<li>{item}</li>" for item in items) + "</ul>"


def highlighted_excerpt(hit):
    excerpt = hit.get("excerpt") or hit.get("match")
    match = hit.get("match")
    if excerpt and match and match in excerpt:
        before, _, after = excerpt.partition(match)
        return f"{e(before)}<mark>{e(match)}</mark>{e(after)}"
    return e(excerpt)


def screening_form(row):
    picks = []
    for source in row.get("sources", []):
        for field in ("abstract", "title", "method_evidence"):
            pointer = source.get("field_pointers", {}).get(field)
            if pointer and source.get("path"):
                anchor = {"source_path": source["path"], "source_pointer": pointer, "field": field}
                label = source.get("method_locator", {}).get("section", field) if field == "method_evidence" else field
                text = f"{label} · {Path(source['path']).name} · {pointer}"
                picks.append(f'<option value="{e(json.dumps(anchor, ensure_ascii=False))}">{e(text)}</option>')
    if not picks:
        return ""
    confirmations = "".join(f'<option value="{e(name)}">{e(name)}</option>'
                            for name in row.get("unconfirmed_concepts", []))
    confirms = (f'<label>原文支持的必选概念 <select name="confirms"><option value="">不声明</option>{confirmations}</select></label>'
                if confirmations else "")
    return f"""<details><summary>记录人工判断</summary><form data-record="{e(row['record_id'])}">
<label>判断 <select name="decision"><option value="">待复核</option><option value="include">纳入</option>
<option value="supporting">纳入为辅助研究</option><option value="context">作为背景</option>
<option value="exclude">排除</option></select></label>
<label>原文位置 <select name="location">{''.join(picks)}</select></label>
{confirms}<label>逐字复制的原文 <textarea name="quote" rows="2"></textarea></label>
<label>判断理由 <input name="reason" type="text"></label></form></details>"""


ROLE_LABELS = {
    "primary_evidence": "摘要有原始样本或测量线索",
    "protocol_or_review": "流程或综述线索",
    "secondary_or_modeling": "复用数据或模型复现线索",
    "undetermined": "研究角色待核实",
}


def evidence_card(row):
    parts = []
    assessment = row.get("screening_assessment") or {}
    role = ROLE_LABELS.get(assessment.get("role"))
    role_hint = f"<p><strong>{e(role)}</strong></p>" if role else ""
    if assessment.get("unconfirmed_condition") == "original_data_collection":
        role_hint += "<p>尚未核实本研究实际采集了原始数据。</p>"
    if role and not assessment.get("abstract_available"):
        role_hint += "<p>留存材料缺少可用于复核的摘要。</p>"
    focus = row.get("question_focus") or {}
    conflicts = {label: gap["evidence"] for label, gap in focus.get("gaps", {}).items() if gap.get("evidence")}
    question_hits = next((item["match_evidence"][:3] for item in row.get("queries", [])
                          if item.get("origin") == "current_question"), [])
    prefixes = (("范围冲突", conflicts),
                ("研究设计线索", assessment.get("evidence", {})),
                ("纳入依据", focus.get("evidence", {})),
                ("结果指标", focus.get("requested_outcomes", {})),
                ("本次问题", {item["term"]: item for item in question_hits}),
                ("方法或样本", row.get("required_evidence_passages", row.get("confirmed_passages", {}))),
                ("边界片段", row.get("passage_gaps", {})),
                ("主题匹配", row.get("concept_matches", {})))
    seen = set()
    for category, collection in prefixes:
        for name, info in collection.items():
            hit = passage_hit(info)
            if not isinstance(hit, dict):
                continue
            excerpt = hit.get("excerpt") or hit.get("match")
            location = locator_text(hit.get("source", {}))
            if excerpt and (location, excerpt) not in seen:
                seen.add((location, excerpt))
                parts.append(f"<p><strong>{category} · {e(name)}</strong></p>"
                             f"<blockquote>{highlighted_excerpt(hit)}</blockquote><small>{e(location)}</small>")
    if not parts:
        for path in row.get("citation_paths", [])[:2]:
            parts.append(f"<p>引文路径 <code>{e(json.dumps(path, ensure_ascii=False))}</code></p>")
    if not parts:
        for query in row.get("queries", [])[:2]:
            evidence = query.get("match_evidence") or query.get("recorded_response") or []
            if evidence:
                hit = evidence[0]
                parts.append(f"<p>查询 {e(query['query_id'])} · {e(locator_text(hit.get('source', hit)))}</p>"
                             f"<blockquote>{highlighted_excerpt(hit)}</blockquote>")
    if not parts:
        parts.append("<p>请从下方保留来源核对相关性。</p>")
    material = []
    for source in row.get("sources", []):
        fields = ", ".join(f"{key} {value}" for key, value in source.get("field_pointers", {}).items())
        material.append(f"<code>{e(locator_text(source))}</code><br><small>{e(fields)}</small>")
    reasons = [f"未确认问题条件 · {name}" for name in focus.get("gaps", {})]
    reasons.extend(label(code) for code in row.get("reason_codes", []))
    reasons.extend(f"范围待确认 · {label(code)}" for code in row.get("unresolved_constraints", []))
    reasons.extend(f"书目字段缺失 · {label(code)}" for code in row.get("missing_metadata", []))
    for key, value in row.get("metadata_conflicts", {}).items():
        reasons.append(f"{key} 来源冲突 · {json.dumps(value, ensure_ascii=False)}")
    for change in (*row.get("editorial_statuses", []), *row.get("editorial_updates", [])):
        reasons.append(label(change.get("kind")))
    flags = f"<p><strong>待核事项</strong> · {e('、'.join(reasons))}</p>" if reasons else ""
    gaps = [f"{name} · {label(item.get('reason'))}" for name, item in row.get("passage_gaps", {}).items()]
    if gaps:
        flags += "<p>" + e("；".join(gaps)) + "</p>"
    reviewed = row.get("screening_review") or {}
    decision = (f"<p>人工判断 · {e(DECISIONS.get(reviewed['decision']))} · {e(reviewed['reason'])}</p>"
                if reviewed else "")
    title = e(row["title"])
    rank = f"{e(row['rank'])}. " if row.get("rank") else ""
    doi = row.get("doi")
    if doi:
        url = "https://doi.org/" + quote(doi, safe="/")
        title = f'<a href="{e(url)}">{title}</a>'
    meta = " · ".join(str(field) for field in (", ".join(row.get("authors", [])), row.get("year"),
                                              row.get("venue"), row["record_id"]) if field)
    sources = f"<details><summary>全部来源位置</summary>{list_html(material)}</details>" if material else ""
    extra = ("<details><summary>更多相关性证据</summary>" + "".join(parts[1:]) + "</details>"
             if len(parts) > 1 else "")
    return (f"<article><h3>{rank}{title}</h3><p class=meta>{e(meta)}</p>{decision}{role_hint}{flags}{parts[0]}"
            f"{extra}{sources}{screening_form(row)}</article>")



def passage_hit(info):
    return info.get("passage") or info.get("cross_sentence_window", {}).get("passage") or info


def pending_records(coverage):
    focus = coverage.get("screening_focus", {})
    rows = {row["record_id"]: row for row in focus.get("records", [])}
    for row in coverage.get("review_queue", []):
        rows.setdefault(row["record_id"], row)
    return list(rows.values())


def conflict_examples(coverage, limit=3):
    examples = []
    for row in coverage.get("question_focus_gaps", []):
        for name, gap in row["gaps"].items():
            if "evidence" in gap:
                examples.append({"record_id": row["record_id"], "title": row["title"],
                                 "required": name, "evidence": gap["evidence"]})
                break
        if len(examples) >= limit:
            break
    return examples


def review_focus(result):
    """Bound the Agent's first read while preserving the complete canonical result."""
    coverage = result["coverage"]

    def compact(row):
        evidence = []
        assessment = row.get("screening_assessment") or {}
        focus = row.get("question_focus") or {}
        conflicts = {label: gap["evidence"] for label, gap in focus.get("gaps", {}).items() if gap.get("evidence")}
        for collection in (conflicts, assessment.get("evidence", {}), focus.get("evidence", {}), row.get("required_evidence_passages", {}),
                           row.get("passage_gaps", {}), row.get("concept_matches", {})):
            for name, info in collection.items():
                hit = passage_hit(info)
                if hit.get("excerpt"):
                    source = hit["source"]
                    evidence.append({"label": name, "field": hit["field"], "excerpt": hit["excerpt"],
                                     "path": source["path"], "field_pointer": source.get("field_pointer")})
        return {"record_id": row["record_id"], "title": row["title"], "rank": row.get("rank"),
                "flags": row.get("reason_codes", []) + row.get("unresolved_constraints", []),
                "study_role": assessment.get("role"),
                **({"unconfirmed_study_condition": assessment["unconfirmed_condition"]}
                   if assessment.get("unconfirmed_condition") else {}),
                "unconfirmed_question_focus": list(focus.get("gaps", {})),
                "metadata_conflicts": sorted(row.get("metadata_conflicts", {})),
                "unconfirmed_concepts": row.get("unconfirmed_concepts", []),
                "unconfirmed_passages": row.get("unconfirmed_passages", []),
                "evidence": evidence[:2], "source": locator_text(next(iter(row.get("sources", [])), {}))}

    pending = pending_records(coverage)
    followup = [item for query in result["query_plan"] for item in query.get("abbreviation_followup", [])]
    return {"status": result["status"], "candidate_count": len(result["candidates"]),
            "requested": coverage.get("requested_k"), "pending_in_view": len(pending),
            "pending_total_at_least": max(len(pending), coverage.get("review_pending_count", 0),
                                          coverage.get("screening_focus", {}).get("eligible_for_review", 0)),
            "top_candidates": [compact(row) for row in result["candidates"][:3]],
            "background_examples": [compact(row) for row in coverage.get("background_evidence", [])[:2]],
            "scope_conflicts": conflict_examples(coverage),
            "first_pending": [compact(row) for row in pending[:5]],
            **({"abbreviation_followup": followup[:3]} if followup else {}),
            "source_failures": [row for row in result["errors"][:5]]}

def render_review(result, diagnostics):
    coverage = result["coverage"]
    total = len(result["candidates"])
    focus = coverage.get("screening_focus", {})
    pending = pending_records(coverage)
    actions = []
    if not diagnostics.get("compatible"):
        actions.append("先检查输出契约诊断，补齐必需字段或修正字段映射。")
    if result["errors"]:
        actions.append("先核对失败来源及权限，再处理可验证的候选。")
    if pending:
        actions.append("先核对待复核文献的指定字段，记录判断理由及逐字引文。")
    if any(row.get("metadata_conflicts") for row in result["candidates"]):
        actions.append("核对候选的冲突字段及适用的出版日期口径。")
    if not actions and total:
        actions.append("核对排序靠前文献的相关性和书目，再使用或导出。")
    query_counts = coverage.get("query_contributions", {}).get("rounds", [])
    query_stats = {row["query_id"]: row for row in query_counts}
    queries = []
    for row in result["query_plan"]:
        stats = query_stats.get(row["query_id"], {})
        counts = (f"本地命中 {stats['local_match_count']} · 留存命中 {stats['retained_response_count']}"
                  f" · 新增记录 {len(stats['new_record_ids'])} · 新增入选 {len(stats['new_selected_ids'])}"
                  if stats else "")
        text = " · ".join(filter(None, (row["query_id"], row["text"], row.get("local_status"), counts)))
        queries.append(e(text))
    issues = []
    for row in (*result["errors"], *result["uncertainty"]):
        if isinstance(row, dict):
            details = {key: value for key, value in row.items() if key != "kind"}
            issues.append(f"{e(label(row.get('kind')))} <code>{e(json.dumps(details, ensure_ascii=False))}</code>")
        else:
            issues.append(e(row))
    status = STATUS.get(result["status"], result["status"])
    target = coverage.get("requested_k")
    count = f"{total} / {target}" if target is not None else str(total)
    case_id_json = json.dumps(result["case_id"], ensure_ascii=False).replace("<", "\\u003c")
    cards = "".join(evidence_card(row) for row in result["candidates"])
    backlog = "".join(evidence_card(row) for row in pending)
    remaining = max(0, focus.get("eligible_for_review", 0) - len(focus.get("records", [])))
    if remaining:
        backlog += f"<p>另有 {remaining} 条边界记录，完整筛选记录见证据 JSON。</p>"
    reviewed = coverage.get("reviewed_decisions", {})
    decisions = "".join(f"<li>{e(record_id)} · {e(DECISIONS.get(decision, decision))}</li>"
                        for record_id, decision in reviewed.items())
    decision_panel = (f'<section id="reviewed"><h2>已应用的人工判断</h2><ul>{decisions}</ul></section>'
                      if decisions else "")
    assessed = [f"{e(STATUS.get(item.get('status'), item.get('status')))} · {e(item.get('query', ''))} · <code>{e(item.get('path'))}</code>"
                for item in coverage.get("source_assessment", [])]
    background = "".join(evidence_card(row) for row in coverage.get("background_evidence", [])[:5])
    conflicts = "".join(f"<li>{e(row['title'])} · 未确认 {e(row['required'])}"
                        f"<blockquote>{highlighted_excerpt(row['evidence'])}</blockquote>"
                        f"<small>{e(locator_text(row['evidence']['source']))}</small></li>"
                        for row in conflict_examples(coverage))
    conflict_panel = (f'<section><h2>范围冲突</h2><ul>{conflicts}</ul></section>' if conflicts else "")
    background_panel = (f'<section id="background"><h2>背景文献</h2>{background}</section>' if background else "")
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>文献筛选简报</title><style>{STYLE}</style>
<main><header><h1>文献筛选简报</h1><p>{e(result['research_question'])}</p>
<p class="meta">案例 {e(result['case_id'])} · {e(status)} · 候选 {e(count)} · 范围限于本次提供的材料</p>
<nav aria-label="简报章节"><a href="#candidates">候选</a><a href="#pending">待复核</a>
<a href="#queries">查询与来源</a><a href="#limits">缺口与限制</a></nav></header>
<section id="candidates"><h2>候选文献</h2>{cards or '<p>本次没有可交付的候选。</p>'}</section>
<section id="pending" class="pending"><h2>待复核文献</h2>
{list_html(actions) if actions else ''}{backlog or '<p>当前没有单列的待复核文献。</p>'}</section>
{decision_panel}
{background_panel}
{conflict_panel}
<section id="queries"><h2>查询与来源</h2>{list_html(queries + assessed) if queries or assessed else '<p>没有可列出的查询或已留存的数据库响应。</p>'}</section>
<section id="limits"><h2>缺口与限制</h2>{list_html(issues) if issues else '<p>运行器未记录异常。</p>'}</section>
{('<section class="panel export"><h2>导出人工判断</h2><p>只导出已选择的判断。重跑将核对原文位置，再应用通过校验的判断。</p><button type="button" id="export-reviews">下载复核 JSON</button><p id="review-message" role="status"></p></section>') if 'data-record=' in cards + backlog + background else ''}
</main><script type="application/json" id="case-id">{case_id_json}</script>
{f'<script>{CLIENT}</script>' if 'data-record=' in cards + backlog + background else ''}</html>
"""


def write_review(path, result, diagnostics):
    report = render_review(result, diagnostics)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(report)
            stream.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return {"format": "html", "role": "screening review report", **source_fingerprint(path)}
