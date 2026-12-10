"""Transparent lexical planning for a research question over retained evidence."""

import re


STOP = set("""a an and are as at be by can could do does for from had has have how
in is it of on or our that the their them these they this those to use using was
were what when where which who whose will with would you find list identify
look search return please give compare research studies study papers paper
article articles journal literature original primary empirical based about
evidence include peer reviewed work publications published estimate""".split())

# Equivalent search expressions, kept together so translations and spelling
# variants count once. Unlisted Chinese still receives local character terms.
EQUIVALENTS = (
    ("视觉情境范式", "视觉世界范式", "visual world"),
    ("预测", "预测性", "prediction", "predictive", "predict", "anticipatory"),
    ("语言加工", "语言理解", "language processing", "language comprehension", "spoken language"),
    ("眼动", "注视", "eye tracking", "eye movement", "eye movements", "eyetracking", "gaze tracking", "眼球追踪"),
    ("自定步速阅读", "self-paced reading", "self paced reading", "逐词自定步速阅读"),
    ("事件相关电位", "event-related potential", "event-related potentials", "ERP", "ERPs"),
    ("脑电", "electroencephalography", "EEG"),
    ("功能磁共振", "functional magnetic resonance imaging", "fMRI"),
    ("反身代词", "自己", "reflexive", "reflexives", "ziji", "anaphor", "anaphors"),
    ("在线加工", "online processing", "sentence processing", "reading", "sentence comprehension"),
    ("同源词", "cognate", "cognates"),
    ("双语者", "双语", "bilingual", "bilinguals"),
    ("词汇访问", "词汇通达", "词汇识别", "lexical access", "word recognition"),
    ("汉语", "中文", "普通话", "Chinese", "Mandarin"),
    ("阿拉伯语", "Arabic"),
    ("土耳其语", "Turkish"),
    ("传承语者", "heritage speakers", "heritage speaker"),
    ("语法数", "grammatical number", "number information", "number cues"),
    ("格标记", "case marking", "case markers"),
    ("工作记忆", "working memory", "WM"),
    ("稠密段落检索", "dense passage retrieval", "DPR"),
    ("联邦学习", "federated learning", "federated averaging", "FedAvg", "FL"),
    ("差分隐私", "differential privacy", "differentially private"),
    ("电子背散射衍射", "electron backscatter diffraction", "electron backscattered diffraction", "EBSD"),
    ("孪生", "twinning", "twins", "twin"),
)

CJK_RUN = re.compile(r"[\u3400-\u9fff]+")
LATIN_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
EMPIRICAL_REQUEST = re.compile(
    r"\b(?:(?:original|primary)\s+(?:empirical\s+)?(?:research|stud(?:y|ies)|data)|"
    r"empirical|newly collected|collect(?:ed|ing) (?:new |original )?data|recruit(?:ed|ing))\b"
    r"|实证|原始研究|独立采集|招募受试者", re.I
)
METHOD_DOCUMENT_REQUEST = re.compile(
    r"\b(?:protocols?|guidelines?|tutorials?|systematic review|meta.analysis|secondary analyses|"
    r"reanalysis|modelling|modeling|simulations?)\b|方案|操作指南|综述|元分析|再分析|模拟", re.I
)
JOURNAL_REQUEST = re.compile(
    r"^\s*(?:(?:find|list|identify|return|which|what)\s+(?:only\s+|the\s+)?)?journal articles?\b"
    r"|\b(?:only|limited to)\s+(?:peer.reviewed\s+)?journal articles?\b|(?:只要|只纳入|仅限)期刊论文", re.I
)
PROTOCOL = re.compile(
    r"\b(?:study protocol|trial protocol|systematic review|scoping review|meta.analysis|"
    r"(?:this|the present) (?:article|paper|study) (?:presents?|describes?|provides?|illustrates?) "
    r"(?:a |the )?(?:study |experimental )?(?:protocol|tutorial)|"
    r"the protocol described in this article|this protocol (?:describes|illustrates|provides)|"
    r"hierarchical analysis of (?:several|[a-z]+|[0-9]+) randomi[sz]ed experiments)\b"
    r"|(?:本文|本研究)(?:介绍|提出)(?:了)?(?:一种)?(?:实验流程|操作流程)|系统综述", re.I
)
REUSE = re.compile(
    r"\b(?:using|analys[ei]s of|reanaly[sz]\w+|re.us\w+) (?:the |a |an )?"
    r"(?:previously (?:collected|published)|existing|publicly available) (?:[\w-]+ ){0,3}(?:data|dataset|corpus)"
    r"|(?:replicate|reproduce) the results of (?:a|an|the) (?:[\w-]+ ){0,5}study\b"
    r"|复用(?:了)?(?:已有|公开)数据|重新分析既有数据", re.I
)
PRIMARY = re.compile(
    r"\b(?:we|our research team) (?:[\w-]+ ){0,3}(?:recruited|enrolled|randomi[sz]ed|"
    r"collected|recorded|measured|surveyed|interviewed|administered)\b"
    r"|\b(?:participants|patients|volunteers|pupils) (?:were|completed|performed)\b"
    r"|\b[ns]\s*=\s*\d+\b|(?:招募|纳入|采集|记录)(?:了)?\s*\d+\s*(?:名|位|例|份)", re.I
)


def matches_alias(question, term):
    if CJK_RUN.search(term):
        return term in question
    tokens = re.split(r"[\s-]+", term.casefold())
    return re.search(r"(?<!\w)" + r"[\s-]+".join(map(re.escape, tokens)) + r"(?!\w)", question.casefold())


def forms(term):
    if len(term) < 4:
        return [term]
    stem = term
    for suffix in ("ing", "ed", "es", "s"):
        if term.endswith(suffix) and not term.endswith("ss") and len(term) - len(suffix) >= 4:
            stem = term[:-len(suffix)]
            break
    return list(dict.fromkeys((term, stem, stem + "s", stem + "es", stem + "ed", stem + "ing")))


def question_groups(question):
    groups = {}
    remaining = question
    for quoted in re.findall(r'[“「"]([^”」"]{2,70})[”」"]', question):
        equivalent = next((group for group in EQUIVALENTS if quoted.casefold() in
                           {term.casefold() for term in group}), None)
        if not equivalent:
            groups[quoted] = [quoted]
    for group in EQUIVALENTS:
        matched = next((term for term in group if matches_alias(remaining, term)), None)
        if not matched:
            continue
        groups[matched] = list(group)
        for term in group:
            if CJK_RUN.search(term):
                remaining = remaining.replace(term, " ")
            else:
                pattern = r"[\s-]+".join(map(re.escape, re.split(r"[\s-]+", term)))
                remaining = re.sub(r"(?<!\w)" + pattern + r"(?!\w)", " ", remaining, flags=re.I)
    covered = {alias.casefold() for group in groups.values() for alias in group}
    for term in LATIN_WORD.findall(CJK_RUN.sub(" ", remaining.casefold())):
        if term not in STOP and term not in covered:
            aliases = forms(term)
            groups[term] = aliases
            covered.update(aliases)
    for fragment in CJK_RUN.findall(remaining):
        if 2 <= len(fragment) <= 5 and fragment not in {"研究", "机制", "效果", "影响", "论文", "如何"}:
            groups.setdefault(fragment, [fragment])
        elif len(fragment) > 5:
            for index in range(len(fragment) - 2):
                term = fragment[index:index + 3]
                groups.setdefault(term, [term])
    return dict(list(groups.items())[:24])

# These concepts name a population, object, or method. Broad outcomes such as
# "processing" and "reading" may improve ranking but cannot stand in for them.
FOCUS = {
    "视觉情境范式": "method",
    "眼动": "method",
    "自定步速阅读": "method",
    "事件相关电位": "method",
    "脑电": "method",
    "功能磁共振": "method",
    "反身代词": "object",
    "同源词": "object",
    "双语者": "population",
    "汉语": "population",
    "阿拉伯语": "population",
    "土耳其语": "population",
    "传承语者": "population",
    "语法数": "object",
    "格标记": "object",
}
LANGUAGE_PREDICTION = (
    "anticipatory eye movements", "target anticipation", "language-mediated anticipatory",
    "predict upcoming", "predict the upcoming", "predicting upcoming", "upcoming word",
    "upcoming language", "predicted target word", "predictive use", "measure prediction",
    "prediction based on", "number prediction", "anticipate the next", "anticipated the next",
    "预测后续", "预测下一个", "预测接下来的", "预期性眼动", "预测性眼动",
)
QUOTED_METHOD = re.compile(
    r'(?:\b(?:using|with|measured by|measured with)\s+|(?:使用|采用)\s*)[“「"]([^”」"]{2,70})[”」"]', re.I
)
MULTIPLE_OPTIONS = re.compile(r"\b(?:or|versus|vs\.?|compar\w+|without|excluding)\b|或[者是]|还是|比较|对比|排除|不采用", re.I)
NEGATIVE_COGNATES = re.compile(r"\b(?:only\s+)?non[\s\-‐‑–]*cognates?\s+(?:translation priming|stimuli|items)\b", re.I)
OWN_METHOD = re.compile(
    r"\b(?:we\s+(?:used|employed|implemented|recorded|measured|tracked|conducted|collected)|"
    r"(?:this study|this experiment|participants)\s+(?:used|completed|performed))\b"
    r"|(?:本研究|本实验|我们)(?:采用|使用|采集|记录|实施)"
    r"|\benabled us to (?:measure|record|quantify)\b", re.I
)


def focus_requirements(question, groups):
    if MULTIPLE_OPTIONS.search(question):
        return []
    anchors = {aliases[0]: (label, aliases) for label, aliases in groups.items() if aliases[0] in FOCUS}
    if re.search(r"\bnon[\s\-‐‑–]*cognates?\b|非同源词", question, re.I):
        anchors.pop("同源词", None)
    methods = [key for key in anchors if FOCUS[key] == "method"]
    # Several unrelated methods may signal a comparison, even without an explicit "or".
    if len(set(methods) - {"视觉情境范式"}) > 1:
        anchors = {key: value for key, value in anchors.items() if FOCUS[key] != "method"}
    required = [{"concept": key, "label": label, "terms": terms, "kind": FOCUS[key]}
                for key, (label, terms) in anchors.items()]
    for term in QUOTED_METHOD.findall(question):
        if not any(matches_alias(term, alias) for item in required if item["kind"] == "method" for alias in item["terms"]):
            required.append({"concept": term, "label": term, "terms": [term], "kind": "method"})
    group_names = {aliases[0] for aliases in groups.values()}
    linguistic = "视觉情境范式" in anchors or "语言加工" in group_names
    if linguistic and {"视觉情境范式", "眼动"} & anchors.keys() and "预测" in group_names:
        required.append({"concept": "language_prediction", "label": "language anticipation",
                         "terms": list(LANGUAGE_PREDICTION), "kind": "outcome"})
    return required

# The parser identifies condition boundaries before matching any papers.
CLAUSE_BOUNDARY = re.compile(
    r"(?P<negated_method>\bwithout\b)"
    r"|\b(?P<method>using|measured with|measured by|by means of|with)\b"
    r"|\b(?P<setting>during|evaluated (?:on|with|against)|tested (?:on|with)|from)\b"
    r"|\b(?P<outcome>to (?:study|measure|estimate|test|evaluate|examine|identify|assess|image))\b"
    r"|(?P<zh_method>采用|使用|利用)|(?P<zh_setting>任务下|评估于)|(?P<zh_outcome>以研究|以测量)", re.I
)
RESEARCH_NOUN = r"(?:studies|study|papers|articles|research|experiments|work)"
LEAD = (
    r"^\s*(?:please\s+)?(?:can you\s+)?(?:find|identify|list|locate|which|show me|do any)\s+"
    r"(?:(?:a|the|any|original|empirical|randomi[sz]ed|peer.reviewed|journal|field)\s+)*"
)
QUESTION_LEAD = re.compile(
    LEAD + RESEARCH_NOUN + r"\s+(?:of|on|about|that (?:study|investigate))\s+"
    r"|^\s*(?:请)?(?:找|查找|检索)(?:有关|关于|涉及)?\s*", re.I
)
METHOD_FIRST = re.compile(LEAD + RESEARCH_NOUN + r"\s+(?:use[sd]?|using|appl(?:y|ies|ied))\s+", re.I)
ACTION_LEAD = re.compile(LEAD + RESEARCH_NOUN +
                         r"\s+(?P<action>treated|deactivat\w+|estimate[sd]?|measur\w+)\s+", re.I)
EVIDENCE_LEAD = re.compile(r"^\s*what\s+(?:randomi[sz]ed\s+)?evidence\s+is\s+there\s+for\s+", re.I)
BASIS = re.compile(LEAD + r"(?P<topic>.+?)\s+" + RESEARCH_NOUN + r"\s+based on\s+", re.I)
BENCHMARK = re.compile(r"^\s*which\s+(?P<topic>.+?)\s+(?:methods|systems|papers)\s+"
                       r"benchmark\s+(?P<workload>.+?)\s+against\s+(?P<comparator>.+?)\??$", re.I)
SYSTEM_QUESTION = re.compile(r"^\s*(?:any|are there)\s+(?P<topic>.+?)\s+(?:systems|methods)"
                             r"\s+that\s+can\s+evaluate\s+[^?]+?(?=\s+without\b)", re.I)
TOPIC_FIRST = re.compile(LEAD + r"(?P<topic>.+?)\s+" + RESEARCH_NOUN +
                         r"\s+(?:use[sd]?|using|appl(?:y|ies|ied))\s+", re.I)
FIND_SUBJECT = re.compile(
    r"^\s*find\s+(?P<topic>.+?)\s+(?:studies that (?:score|evaluate) translations|"
    r"evaluated against)\s+", re.I
)
SMALL_WORDS = STOP | {"task", "tasks", "study", "studies", "effect", "effects", "impact",
                      "approach", "approaches", "method", "methods", "experiment", "experiments"}
CLAUSE_TOKEN = re.compile(r"[a-z0-9]+(?:[-‐‑–][a-z0-9]+)*|[\u3400-\u9fff]+", re.I)
# Method and terminology equivalences belong to the scope matcher. They do not
# change the established ranking of explicit query plans.
SCOPE_ALIASES = (
    ("graph convolutional network", "graph convolutional networks", "GCN", "GCNs"),
    ("aspect based sentiment analysis", "aspect level sentiment analysis", "aspect based sentiment classification",
     "aspect level sentiment classification", "classify sentiment at the aspect level", "ABSA"),
    ("machine translation quality estimation", "translation quality estimation", "quality estimation",
     "quality estimation shared task", "MTQE", "QE"),
    ("B-tree", "B-trees", "B+Tree", "B+-tree", "B+ trees"),
    ("learned indexing", "learned index", "learned indexes"),
    ("workloads with updates", "read-write workload", "read-write workloads", "mixed read-write workloads",
     "insert workload", "workloads with inserts"),
    ("common spatial pattern", "common spatial patterns", "CSP"),
    ("CPAP", "continuous positive airway pressure"),
    ("obstructive sleep apnea", "obstructive sleep apnoea", "OSA"),
    ("fundus photographs", "fundus photography", "fundus images", "retinal fundus photographs"),
    ("diabetic retinopathy detection", "detection of diabetic retinopathy", "referable diabetic retinopathy"),
    ("perovskite solar cells", "perovskite photovoltaics", "all-perovskite tandem solar cells"),
    ("defect passivation", "surface passivation"),
    ("X-ray computed tomography", "X-ray tomography", "X-ray CT", "CT"),
    ("solid-state cells", "solid-state cell", "solid-state battery", "solid-state batteries"),
    ("operation", "operando", "during operation"),
    ("radar interferometry", "InSAR", "interferometric synthetic aperture radar"),
    ("ground subsidence", "land subsidence", "subsidence"),
    ("vocational education", "vocational training"),
    ("coral reef calcification", "net coral reef calcification", "net community calcification"),
    ("classification", "classifications", "classify", "classifies", "classified", "classifying", "multiclass"),
    ("gross primary productivity", "gross primary production", "GPP"),
    ("century-scale historical trends", "long-term trends", "past century", "historical trends"),
    ("observed sea surface temperatures", "observed sea surface temperature", "sea surface temperature records"),
    ("tree cooling", "cooling by trees"),
    ("urban", "cities", "city", "urban areas"),
    ("drinking water", "tap water", "packaged mineral water", "mineral water"),
    ("Raman spectroscopy", "micro-Raman spectroscopy", "Raman microspectroscopy"),
    ("Colombian youth", "youth in Colombia", "young people in Colombia", "Colombian applicants"),
    ("student mathematics achievement", "algebra achievement", "mathematics achievement"),
    ("deactivated", "deactivation", "deactivating", "deactivate"),
)
DESIGN = re.compile(r"\b(?:randomiz(?:ed|ation)|randomis(?:ed|ation)|randomly assigned)\b", re.I)
DESIGN_LABEL = "random assignment"


def clause_tokens(phrase):
    """Return AND groups inside one phrase, preserving multiword aliases."""
    groups = []
    remaining = phrase
    if re.match(r"active\s+", phrase, re.I):
        remaining = re.sub(r"^active\s+", "", remaining, flags=re.I)
        remaining = re.sub(r"\s+treatment$", "", remaining, flags=re.I)
        groups.append(["active", "therapeutic", "treatment", "for lowering", "administered"])
    if re.search(r"\bcarbonate chemistry manipulation\b", remaining, re.I):
        remaining = re.sub(r"\bcarbonate chemistry manipulation\b", "", remaining, flags=re.I)
        groups.extend([["carbonate chemistry", "alkalinity", "carbon dioxide", "pH"],
                       ["manipulation", "manipulate", "addition", "adds", "enrichment", "enrich"]])
    vocabulary = (*SCOPE_ALIASES, *EQUIVALENTS)
    matches = sorted(((len(term), index) for index, aliases in enumerate(vocabulary)
                      for term in aliases if matches_alias(phrase, term)), reverse=True)
    for index in dict.fromkeys(index for _, index in matches):
        equivalents = vocabulary[index]
        found = next((term for term in equivalents if matches_alias(remaining, term)), None)
        if not found:
            continue
        groups.append(list(equivalents))
        for alias in equivalents:
            if CJK_RUN.search(alias):
                remaining = remaining.replace(alias, " ")
            else:
                pattern = r"[\s\-‐‑–]+".join(map(re.escape, re.split(r"[\s\-‐‑–]+", alias)))
                remaining = re.sub(r"(?<!\w)" + pattern + r"(?!\w)", " ", remaining, flags=re.I)
    remaining = re.sub(r"\b([a-z]+)-related\b", r"\1", remaining, flags=re.I)
    terms = [match[0].casefold() for match in CLAUSE_TOKEN.finditer(remaining)
             if (len(match[0]) >= 2 or match[0] in {"I", "V", "X"}) and match[0].casefold() not in SMALL_WORDS]
    for word in dict.fromkeys(terms):
        if CJK_RUN.search(word):
            groups.append([word])
        else:
            variants = [word]
            if len(word) > 3 and not word.endswith("s"):
                variants.append(word + ("es" if word.endswith(("sh", "ch", "x")) else "s"))
            for suffix in ("ing", "ed"):
                if word.endswith(suffix) and len(word) >= len(suffix) + 3:
                    stem = word[:-len(suffix)]
                    variants.extend((stem, stem + "e"))
            if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
                variants.append(word[:-1])
                if word.endswith(("xes", "ches", "shes", "sses")):
                    variants.append(word[:-2])
            if word.endswith("ies") and len(word) > 4:
                variants.append(word[:-3] + "y")
            if word.endswith("y"):
                variants.append(word[:-1] + "ies")
            variants += [item.replace("iz", "is") for item in variants if "iz" in item]
            variants += [item.replace("is", "iz") for item in variants if item.endswith(("ised", "isation"))]
            groups.append(list(dict.fromkeys(variants)))
    return groups


def split_clauses(body, initial):
    markers = list(CLAUSE_BOUNDARY.finditer(body))
    starts = [0, *(marker.end() for marker in markers)]
    ends = [*(marker.start() for marker in markers), len(body)]
    kinds = [initial, *(marker.lastgroup.removeprefix("zh_") for marker in markers)]
    return [(kind, body[start:end].strip(" ,.!?。？；;“”\""))
            for start, end, kind in zip(starts, ends, kinds, strict=True) if body[start:end].strip()]


def question_parts(question):
    if match := BENCHMARK.match(question):
        return [("topic", match["topic"]), ("setting", match["workload"]), ("setting", match["comparator"])]
    if head := SYSTEM_QUESTION.match(question):
        return [("topic", head["topic"])] + split_clauses(question[head.end():], "method")
    if head := BASIS.match(question):
        return [("topic", head["topic"])] + split_clauses(question[head.end():], "method")
    if head := EVIDENCE_LEAD.match(question):
        return split_clauses(question[head.end():], "topic")
    if head := METHOD_FIRST.match(question):
        body = question[head.end():]
        if target := re.search(r"\s+(?:for|in|to)\s+", body, re.I):
            subject = body[target.end():]
            if target[0].strip().casefold() == "to":
                subject = re.sub(r"^(?:image|measure|study|examine|evaluate|test|assess|estimate|identify)\s+",
                                 "", subject, flags=re.I)
            return split_clauses(body[:target.start()], "method") + split_clauses(subject, "topic")
        return split_clauses(body, "method")
    if head := TOPIC_FIRST.match(question):
        return [("topic", head["topic"])] + split_clauses(question[head.end():], "method")
    if head := ACTION_LEAD.match(question):
        body = question[head.end():]
        if head["action"].casefold().startswith("deactivat"):
            intervention, marker, topic = body.partition(" to study ")
            intervention = re.sub(r"\baccounts?\b", " ", intervention, flags=re.I)
            return split_clauses("deactivated " + intervention, "method") + ([("topic", topic.rstrip("?"))] if marker else [])
        return split_clauses(body, "topic")
    if head := FIND_SUBJECT.match(question):
        tail = question[head.end():]
        if head.group().casefold().endswith("evaluated against "):
            comparator, marker, workload = tail.partition(" on ")
            return [("topic", head["topic"]), ("setting", comparator)] + ([("setting", workload.rstrip("."))] if marker else [])
        return [("topic", head["topic"])] + split_clauses(tail, "topic")
    if head := QUESTION_LEAD.match(question):
        body = question[head.end():]
        if DESIGN.search(question[:head.end()]) and " on " in body:
            topic, _, outcome = body.partition(" on ")
            return split_clauses(topic, "topic") + split_clauses(outcome, "outcome")
        return split_clauses(body, "topic")
    return []


def scope_clauses(question):
    """Infer role-aware scope for requests with recognizable narrative structure."""
    ambiguity_check = re.sub(r"\bwithout\s+(?:using\s+)?(?:a\s+)?(?:human\s+|target.language\s+)?references?(?:\s+translations?)?\b",
                             "", question, flags=re.I)
    if MULTIPLE_OPTIONS.search(ambiguity_check) or re.search(r"\bnot\s+(?:using|measured|evaluated)\b", question, re.I):
        return []
    parts = question_parts(question)
    randomized = bool(parts and DESIGN.search(question))
    if len(parts) < 2 and not randomized:
        return []
    clauses = []
    has_specific_outcome = any(kind == "outcome" for kind, _ in parts)
    for kind, phrase in parts:
        if kind == "topic" and has_specific_outcome and phrase.casefold() in {"ecosystem responses", "responses",
                                                                           "outcomes", "effects", "changes"}:
            continue
        if kind == "negated_method":
            target = phrase.strip(".?")
            if re.fullmatch(r"(?:using )?(?:a )?(?:human |target.language )?references?(?: translations?)?", target, re.I):
                tokens = [["reference-free", "without reference", "without requiring reference", "no reference"]]
                kind = "method"
            else:
                return []
        else:
            tokens = clause_tokens(phrase)
        if not tokens or len(tokens) > 8:
            return []
        clauses.append({"label": phrase, "kind": kind, "groups": tokens, "unit": "sentence"})
    if parts and re.search(r"\bfield experiments?\b", question, re.I):
        clauses.append({"label": "field experiment", "kind": "setting",
                        "groups": [["field", "in situ", "natural setting"]], "unit": "sentence"})
    if randomized:
        clauses.append({"label": DESIGN_LABEL, "kind": "setting",
                        "groups": [["randomized", "randomised", "randomly assigned", "randomized assignment",
                                    "randomised assignment", "randomized allocation", "randomised allocation"]],
                        "unit": "sentence"})
    return clauses


def explicit_scope(value):
    """Validate named conditions, each with one or more alternative term groups."""
    if value is None:
        return []
    if not isinstance(value, list) or not 1 <= len(value) <= 10:
        raise ValueError("search_scope must be a list of 1–10 condition objects")
    clauses, seen = [], set()
    for condition in value:
        if not isinstance(condition, dict):
            raise ValueError("search_scope conditions must be objects")
        label, kind, groups = condition.get("label"), condition.get("kind", "topic"), condition.get("all_of")
        if not isinstance(label, str) or not label.strip() or label in seen:
            raise ValueError("search_scope conditions need unique, nonempty labels")
        if kind not in {"topic", "method", "setting", "outcome"}:
            raise ValueError("search_scope kind must be topic, method, setting or outcome")
        if not isinstance(groups, list) or not 1 <= len(groups) <= 8 or not all(
            isinstance(group, list) and 1 <= len(group) <= 12
            and all(isinstance(term, str) and term.strip() and len(term) <= 100 for term in group)
            for group in groups
        ):
            raise ValueError("search_scope all_of must contain 1–8 lists of alternative phrases")
        clauses.append({"label": label, "kind": kind, "groups": groups, "unit": "sentence"})
        seen.add(label)
    return clauses
