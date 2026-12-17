"""Review a small, authorized library using only stable extractive references."""
import re
from answer import relation_question, supports_relation, decision_id, disposition, exclusion_id, supports_exclusion, asks_for_reason, _abstain, _claim_from_sentence, _compose_answer, _coverage, mentioned_versions, _relevant_restricted
from common import split_sentences, sha256_text, json_dumps
from science import sheet_labels, _study_stage, study_stage_for_span, family_match, named_source, paths_in, project_scope


def make_sheet(case,state):
    """Prefer complete coverage, narrowing only with explicit, complete project metadata."""
    full,entries=_collect_sheet(case,state,state["documents"])
    if full:
        return full,entries
    docs=[d for d in state["documents"] if d.get("role")=="document" and not d.get("duplicate_of")
          and not d.get("permission",{}).get("restricted") and d.get("text_status") in {"ok","ocr"}]
    if not docs or any(not (d.get("metadata_flat") or {}).get("project") for d in docs):
        return None,{}
    selected=set()
    per_question={}
    for q in case.questions:
        if q.get("scope"):
            return None,{}
        relevant=project_scope(q["question"],docs)
        if not relevant or len(relevant)==len(docs):
            return None,{}
        projects=sorted({str(d["metadata_flat"]["project"]) for d in relevant})
        per_question[q["question_id"]]=projects
        selected.update(d["doc_id"] for d in relevant)
    subset=[d for d in docs if d["doc_id"] in selected]
    if len(subset)>=len(docs):
        return None,{}
    sheet,entries=_collect_sheet(case,state,subset)
    if sheet:
        sheet["scope"]={"kind":"named_projects","projects":per_question,
                        "included":len(subset),"available":len(docs)}
        sheet["signature"]=sha256_text(json_dumps([sheet["signature"],sheet["scope"],
            [(d["path"],d["metadata_flat"]["project"]) for d in docs]]))
    return sheet,entries


def _is_comparison(text):
    return not asks_for_reason(text) and bool(re.search(
        r"(?i)chang|differ|compar|shift|alter|evol|modif|contrast|versus|\bvs\b|"
        r"转变|变化|差异|变动|不同|改变|改动|调整|变更|区别|对比|比较",text))


def _comparison_views(case, state, sources):
    """Suggest a pair only when both revisions have unique, readable sources."""
    available = {s["path"] for s in sources}
    views = {}
    docs = [d for d in state["documents"] if d.get("path") in available]
    by_id = {d["doc_id"]: d for d in docs}
    for q in case.questions:
        text = q["question"]
        versions = list(dict.fromkeys(mentioned_versions(text)))
        if (len(versions) != 2 or "final" in versions or q.get("scope") or
                paths_in(text) or not _is_comparison(text) or _relevant_restricted(text,state["library"]) or
                any(named_source(text,d["path"]) for d in docs)):
            continue
        allowed = {d["doc_id"] for d in project_scope(text,docs)}
        matches = []
        for chain in state["library"].get("version_chains",[]):
            members = [by_id[x] for x in chain["members"] if x in by_id and x in allowed]
            if not family_match(text, members):
                continue
            grouped = [[d["path"] for d in members if re.fullmatch(
                        r"(?:v(?:ersion)?\s*)?" + re.escape(v), str(d.get("version")), re.I)]
                       for v in versions]
            if all(grouped):
                matches.append(grouped)
        if len(matches) == 1 and all(len(group)==1 for group in matches[0]):
            views[q["question_id"]] = [group[0] for group in matches[0]]
    return views


def _collect_sheet(case,state,documents):
    sources, entries, size = [], {}, 0
    for doc in documents:
        if (doc.get("role") != "document" or doc.get("permission", {}).get("restricted")
                or doc.get("duplicate_of") or doc.get("text_status") not in {"ok","ocr"}):
            continue
        sentences = {}
        for block in doc.get("blocks", []):
            text = block.get("text", "")
            if len(text) > 24000:
                return None, {}
            for s in split_sentences(text):
                # Preserve full sentences. Oversized blocks need the normal retrieval path.
                size += len(s["text"])
                if len(s["text"]) > 420 or size > 24000 or len(entries) >= 240:
                    return None, {}
                key = "S" + str(1 + len(entries))
                entries[key] = (doc, s, block)
                sentences[key] = s["text"]
        if sentences:
            sources.append(dict(path=doc["path"],version=doc.get("version"),current=doc.get("is_current"),
                                project=(doc.get("metadata_flat") or {}).get("project"),sentences=sentences))
    if not sources:
        return None, {}
    sheet = dict(questions={q["question_id"]:q["question"] for q in case.questions},sources=sources)
    views = _comparison_views(case,state,sources)
    if views:
        sheet["comparison_sources"] = views
    sheet["signature"] = sha256_text(json_dumps([case.case_id,case.questions,sources,views,
        [(d["path"],d.get("sha256")) for d in state["documents"]]]))
    return sheet,entries


def resolve_quotes(decision,entries):
    """Resolve ordered [relative file, exact sentence] pairs, preserving original text."""
    if isinstance(decision,dict):
        # The optional answer is an untrusted draft. Only selected spans are published.
        decision=decision.get("evidence")
    if not isinstance(decision,list) or not decision or all(isinstance(x,str) and x in entries for x in decision):
        return decision
    if len(decision)==2 and all(isinstance(x,str) for x in decision):
        decision=[decision]
    if len(decision)==1 and isinstance(decision[0],list) and len(decision[0])==2:
        name,quote=decision[0]
        if isinstance(name,str) and isinstance(quote,str) and quote.strip().lower() in {"[]","[missing]"}:
            sources=[(d,s) for d,s,b in entries.values() if name==d["path"]]
            if sources and not any(quote.strip() in s["text"] for d,s in sources):
                return []
    if len(decision)>8:
        return None
    keys=[]
    for pair in decision:
        if not isinstance(pair,list) or len(pair)!=2 or not all(isinstance(x,str) and x.strip() for x in pair):
            return None
        name,quote=pair
        if len(quote)>3360:
            return None
        # A quoted passage can contain several consecutive sentences in one block.
        # Match the exact original slice so omitted intervening words cannot pass.
        choices=[]
        items=list(entries.items())
        for i,(key,(doc,first,block)) in enumerate(items):
            if name not in (doc["path"],doc["name"],doc.get("library_path")):
                continue
            group=[]
            for k,(other,last,part) in items[i:i+8]:
                if other is not doc or part is not block:
                    break
                group.append(k)
                original=block["text"][first["start"]:last["end"]].strip()
                stripped=re.sub(r"^(?:附录|主文|正文|评审备忘录?|appendix|main text|review memo)\s*[:：]\s*","",original,flags=re.I)
                if quote.strip() in (original,stripped):
                    choices.append(group.copy())
                if len(stripped)>len(quote.strip()):
                    break
        if len(choices)!=1:
            return None
        keys.extend(choices[0])
    return keys


def apply_choices(case,state,review):
    sheet,entries = make_sheet(case,state)
    if not sheet or not isinstance(review,dict) or sheet["signature"] != review.get("signature"):
        raise ValueError("Missing or stale source sheet")
    decisions = review.get("decisions")
    if isinstance(decisions,dict) and list(decisions)==["questions"] and isinstance(decisions["questions"],dict):
        decisions=decisions["questions"]
    if not isinstance(decisions,dict) or not set(decisions).issubset(sheet["questions"]):
        raise ValueError("Invalid question list")
    pool,docs,library = state["pool"],state["documents"],state["library"]
    original = {a["question_id"]:a for a in state["answers_result"]["answers"]}
    answers,warnings = [],[]
    for q in case.questions:
        qid,text = q["question_id"],q["question"]
        base = original[qid]
        answers.append(base)
        if qid not in decisions:
            continue
        def reject(reason):
            warnings.append(dict(question_id=qid,issue=reason,action="kept baseline answer"))
        selected = resolve_quotes(decisions[qid],entries)
        if (not isinstance(selected,list) or len(selected)>8 or
                any(not isinstance(s,str) or s not in entries for s in selected)
                or len(set(selected))!=len(selected)):
            reject("unknown_or_duplicate_span")
            continue
        catalog = bool(re.search(r"(?i)\b(?:files?|director(?:y|ies)|folders?|version chains?|sha256|hashes|inventory|file types?)\b|文件|文件夹|目录|清单|哈希|版本链",text))
        if (base.get("conflicts") or base["uncertainty"]["level"] in {"permission_limited","unreadable"}
                or _relevant_restricted(text,library) or q.get("scope")
                or base.get("intent") in {"measurement","file_types","metadata_fields"}
                or (catalog and base.get("intent") in {"inventory","directory","count","version","permission","permissions","duplicate","duplicates"})):
            reject("preserved_scoped_or_structured_result")
            continue
        if not selected:
            if any(not r.get("readable") or r.get("text_status") in {"no_text_layer","denied"} for r in library.get("files",[]) if r.get("role")=="document"):
                reject("cannot_rule_out_unavailable_material")
                continue
            answers[-1]=_abstain(q,library,docs,state["index"],"review_no_direct_evidence")
            answers[-1]["uncertainty"]["missing"].append(dict(kind="requested_fact",detail=text))
            continue
        explicit = {d["path"] for d in docs if named_source(text,d["path"])}
        requested = [v for v in mentioned_versions(text) if v!="final"]
        allowed={d["path"] for d in project_scope(text,docs)}
        def permitted(doc):
            if doc["path"] not in allowed:
                return False
            if explicit and doc["path"] not in explicit:
                return False
            if not explicit and (paths_in(text) or re.search(r"(?i)\.(md|txt|pdf|csv|xlsx|docx)\b",text)):
                return False
            if requested:
                return any(re.fullmatch(r"(?:v(?:ersion)?\s*)?"+re.escape(v),str(doc.get("version_label") or doc.get("version")),re.I) for v in requested)
            return doc.get("is_current") is not False or doc["path"] in explicit
        if any(not permitted(entries[k][0]) for k in selected):
            reject("outside_requested_scope")
            continue
        sheets = sheet_labels(text)
        if sheets and any(str((entries[key][2].get("locator") or {}).get("sheet","")).casefold()
                          not in sheets for key in selected):
            reject("outside_requested_sheet")
            continue
        if relation_question(text) and any(not supports_relation(text,entries[k][1]["text"]) for k in selected):
            reject("unsupported_relation")
            continue
        decision = decision_id(text)
        if decision and any(entries[key][2].get("kind")=="table_row" or
                            entries[key][2].get("locator",{}).get("json_pointer") or
                            not disposition(decision,entries[key][1]["text"],text) for key in selected):
            reject("unsupported_record_decision")
            continue
        record = exclusion_id(text)
        if record and any(entries[key][2].get("kind")=="table_row" or entries[key][2].get("kind")=="record" and
                          entries[key][2].get("locator",{}).get("json_pointer") for key in selected):
            reject("preserved_structured_record_fields")
            continue
        if record and any(not supports_exclusion(record,entries[key][1]["text"],entries[key][2].get("section"),entries[key][2].get("kind")) for key in selected):
            reject("unsupported_exclusion_reason")
            continue
        phase = _study_stage(text)
        if len(phase) == 1 and re.search(r"(?i)p[\s_-]*(?:value|值)",text):
            if any(study_stage_for_span(sentence["text"],block.get("section"),doc["name"]) != phase
                   for doc,sentence,block in (entries[key] for key in selected)):
                reject("outside_requested_study_stage")
                continue
        # A row quotation alone cannot establish the requested visit, arm
        # and analysis column when structured extraction found no match.
        if base.get("intent") == "no_direct_measurement" and any(
                entries[key][2].get("kind") == "table_row" for key in selected):
            reject("unverified_table_measurement")
            continue
        if explicit - {entries[k][0]["path"] for k in selected}:
            reject("missing_named_source")
            continue
        # A comparison needs evidence for both endpoints. A rationale may
        # legitimately be documented in the newer version alone.
        if len(set(requested)) == 2 and _is_comparison(text):
            chosen = [entries[k][0] for k in selected]
            if not all(family_match(text,[doc]) for doc in chosen):
                reject("outside_requested_document_family")
                continue
            labels = {re.sub(r"(?i)^v(?:ersion)?\s*", "",
                      str(d.get("version_label") or d.get("version"))) for d in chosen}
            if labels != set(requested):
                reject("missing_comparison_endpoint")
                continue
        claims=[]
        for key in selected:
            doc,s,block=entries[key]
            claims.append(_claim_from_sentence(pool,doc,s,block,qid,confidence=0.75))
        ids=[c["evidence_ids"][0] for c in claims]
        answers[-1]=dict(question_id=qid,question=text,intent="reviewed_extraction",
            answer=_compose_answer(claims,pool),answer_short=claims[0]["text"],claims=claims,
            citations=ids,evidence=[pool.by_id[k] for k in ids],abstained=False,
            uncertainty=dict(level="sufficient",score=0.75,reasons=["agent_selected_source_sentences"],missing=[],next_steps=[]),
            conflicts=[],coverage=_coverage(library,docs,text),historical_evidence=base.get("historical_evidence",[]),
            search_log=base.get("search_log",[])+[dict(kind="sentence_review",query=text,hit_count=len(ids),spans=selected)])
    referenced={eid for a in answers for eid in a["citations"]}
    evidence=[e for e in pool.records if e["evidence_id"] in referenced]
    links={eid:set() for eid in referenced}
    for a in answers:
        for claim in a.get("claims",[]):
            for eid in claim["evidence_ids"]:
                if eid in links:
                    links[eid].add(claim["claim_id"])
    for e in evidence:
        e["claim_ids"]=sorted(links[e["evidence_id"]])
    return dict(answers=answers,evidence=evidence,warnings=warnings)
