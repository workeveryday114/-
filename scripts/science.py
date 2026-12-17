"""Scoped, extractive checks for common research measurements."""
import re
from decimal import Decimal

ROLES = {
    "results": r"(?<![a-z])(?:results?|findings)(?![a-z])|结果|结局报告",
    "proposal": r"proposal|研究计划|提案",
    "protocol": r"protocol|研究方案|试验方案",
}


def family_match(question, docs):
    # A finding is a topic. Only a named report is a document selector.
    question = re.sub(r"(?i)\b(?:reported|empirical|study|research|main) (?:findings?|results?)(?![a-z]| (?:file|report|document)\b)|(?:研究|实证|报告的?)结果(?!报告|文件|文档)","",question)
    question = re.sub(r"(?i)\b(?:adjusted|unadjusted|observed|reported|measured|experimental|numerical) (?:results?|findings?)\b|(?:实测|观测|校正后|校正前|未校正|调整后)的?结果","",question)
    question = re.sub(r"(?:检验|优先级|测量|分析|统计|试验|实验)结果(?!报告|文件|文档|表|章节)", "", question)
    roles = [pattern for pattern in ROLES.values() if re.search(pattern, question, re.I)]
    if len(roles) != 1:
        return True
    return any(re.search(roles[0], d["name"] + " " + str(d.get("title")), re.I) for d in docs)


def changed_blocks(doc, other):
    """Keep complete changed paragraphs, splitting long text into exact spans."""
    previous = {" ".join(b["text"].split()) for b in other.get("blocks", [])}
    count = 0
    for b in doc.get("blocks", []):
        text = b["text"].strip()
        if not text or text == b.get("section") or " ".join(text.split()) in previous:
            continue
        while text and count < 10:
            stop = min(360, len(text))
            if stop < len(text):
                cut = max(text.rfind(c, 0, stop) for c in (". ", "。", ";", "\n", ", "))
                stop = cut + 1 if cut >= 55 else stop
            yield text[:stop].strip()
            text = text[stop:].strip()
            count += 1


_PLAN = r"\b(?:propos\w*|planned|plans?|target(?:ed)?(?=\s+(?:sample|enrol|recruit|size|of\s+\d|population|number|headcount|\d))|aimed|intended|supposed|expected|draft)\b|计划|拟招|预计|预定|打算|原本|提案|设想|目标样本"
_RUN = r"\b(?:actual(?:ly)?|implemented|finally|ended up|took part|in practice|in the end|ultimately|really)\b|实际|实施|最终|最后|真正|执行|到手"
_RECRUIT = r"\b(?:enrol(?:l)?(?:ed|ing)?|recruit(?:ing|ed)?|included)\b|招募|招收|入组|招到|纳入"
_PERSON = r"participants?|readers?|volunteers?|people|students?|speakers?|subjects?|learners?|listeners?|respondents?|children|adults?|patients?|individuals?"
_SIZE = (rf"(?:{_RECRUIT}|sample size|样本量|人数)(?:\s*(?:of|was|is|to|为|是|了|共|[:：=]))*\s*"
         rf"(\d+)(?![\d.,]\d)(?!\d|%|％|年|周|天|月|次|组|\s*(?:groups|sites|weeks|months|days)\b)"
         rf"|(?<![\d.,-])(\d+|[零〇一二两三四五六七八九十百千万]+)\s*(?:(?:(?:human|actual) )?(?:{_PERSON})\b|名|人|位)")


def without_topic(text):
    # Keep claims about recruitment targets. Strip introductory study names
    # only when the prefix does not itself carry a quantity or a plan.
    prefix, comma, rest = text.partition(",")
    if comma and re.search(r"(?i)^\s*(?:in|during|as part of) (?:the |our )?.{0,105}\b(?:study|task|experiment|project|cohort|session)\b", prefix):
        if not re.search(r"(?i)\d|planned (?:study|sample)|pilot|hypothetical|simulated|target (?:sample|of)|withdrawn|no evidence",prefix):
            text = rest
    return re.sub(r"(?i)\b(?:target-[a-z]+|expected (?!to\b|number\b|sample\b|count\b|enrollment\b|recruitment\b)(?=[a-z]+ (?:reliability|accuracy|judgments?|ratings?))|simulation-based)\b","topic",text)


def staged_size(q):
    """Recognize recruitment counts without confusing the plan and execution."""
    if re.search(r"per (?:arm|group)|each (?:arm|group)|每组|各组|analy[sz]|excluded|complet|dropout|retained|screened|纳入(?:了)?(?:最终)?分析|排除|有效|完成|退出|筛选|流失", q, re.I):
        return None
    if not re.search(rf"\b(?:{_PERSON})\b|{_RECRUIT}|sample size|样本量|人数|被试|几人|多少人|几名|多少名|几位|参与者", q, re.I):
        return None
    plan, actual = (bool(re.search(pattern, without_topic(q), re.I)) for pattern in (_PLAN, _RUN))
    if plan == actual:
        return None
    return ("计划样本量" if plan else "实际样本量", _SIZE)


def size_supported(label, span, question):
    if label not in ("计划样本量", "实际样本量"):
        return True
    if re.search(r"\b(?:not|never|failed to|excluded|withdrew|dropped out)\b|并未|未能|未招|排除|剔除|退出", span, re.I):
        return False
    if re.search(r"工作人员|研究人员|助理|标注员|staff|raters?|research assistants?", span, re.I):
        return False
    for action in (r"recruit\w*|招募|招收", r"enrol\w*|入组"):
        if re.search(action, question, re.I) and not re.search(action, span, re.I):
            return False
    # Do not attach a count from a second population to the first action.
    if len(list(re.finditer(_SIZE, span, re.I))) != 1:
        return False
    planned = bool(re.search(_PLAN, without_topic(span), re.I))
    if label == "计划样本量":
        if not re.search(_RECRUIT + rf"|sample size|样本量|人数|{_PERSON}|被试|参与者|读者|学生|志愿者", span, re.I):
            return False
        return planned and not re.search(_RUN, span, re.I)
    return not planned and bool(re.search(_RECRUIT + r"|took part|participated|实际参加", span, re.I))


def measurements_disagree(label, values):
    """Treat reported p-value bounds as intervals, comparing exact decimal endpoints."""
    if len(set(values)) < 2:
        return False
    if label != "p":
        return True
    low, high = Decimal(0), Decimal(1)
    open_low = open_high = False
    for value in values:
        match = re.fullmatch(r"(<=|>=|[=<>≤≥])\s*(\d*\.\d+|[01])", value)
        if not match:
            return True
        op, x = match[1], Decimal(match[2])
        if op in ("=", ">", ">=", "≥") and x >= low:
            open_low = (x == low and open_low) or op == ">"
            low = x
        if op in ("=", "<", "<=", "≤") and x <= high:
            open_high = (x == high and open_high) or op == "<"
            high = x
    return low > high or (low == high and (open_low or open_high))


_FLOW_STAGES = {
    "报名": r"报名(?:参加)?|完成报名",
    "筛选": r"screened(?: for eligibility)?|completed (?:the )?eligibility screening|assessed for eligibility|(?:接受(?:了)?)?(?:资格)?筛[查选]",
    "入组": r"enrolled|入组|纳入(?:本项|本)?研究",
    "完成随访": r"completed (?:the |all )?follow[- ]?up|完成(?:了)?(?:所有|全部|最后一次)?随访",
    "纳入分析": r"analy[sz]ed|included in (?:the )?(?:final )?analysis|(?:纳入|计入)(?:了)?(?:最终)?分析|有效样本|最终分析(?:中|纳入|阶段)|final analysis stage",
}


def flow_metric(q):
    if re.search(r"(?i)excluded|exclusion|dropout|排除|剔除|退出|未(?:能)?完成|not complete",q):
        return None
    selected = [(name,term) for name,term in _FLOW_STAGES.items() if re.search(term,q,re.I)]
    if len(selected)!=1:
        return None
    name,term = selected[0]
    count = r"(?<![\d.,-])(\d+|[零〇一二两三四五六七八九十百千万]+(?=\s*[名人位]))(?!\d|[.,]\d|%|％|年|周|天|月|次|组|\s*(?:groups|sites|weeks|months|days)\b)"
    people = rf"(?:(?:(?:actual|human|potential) )?(?:{_PERSON})\b|(?:名|人|位)?\s*(?:潜在)?(?:参与者|被试|患者|受试者|志愿者|学生|读者)|名|人|位)"
    before = rf"{count}\s*(?:{people}\s*)?(?:(?:were |was )?(?:actually |ultimately )?|被|已|的(?:数据)?被)(?:正式|实际)?(?:{term})"
    after = rf"(?:{term})\s*(?:participants|subjects|的?人数|样本量|的参与者|的只有)?\s*(?:was|为|是|了|共|[:：=])?\s*{count}"
    if name == "完成随访":
        after += rf"|随访阶段[，, ]*(?:实际)?(?:共)?有?\s*{count}\s*{people}完成(?=[。；，,;.]|$)"
    if name == "纳入分析":
        after += rf"|纳入分析阶段的(?:[一-龥]{{1,5}})?(?:参与者|被试|患者)(?:共)?有\s*{count}"
        after += rf"|in the final analysis[^,;.\d]{{0,95}},\s*{count}\s*{people} were included\b"
        after += rf"|(?:included|retained)\s+{count}\s*{people}\s+in (?:the )?(?:final )?analysis"
        after += rf"|最终分析(?:中)?(?:实际|共)?纳入\s*{count}"
    if name == "完成随访":
        after += rf"|完成随访的(?:对照|治疗|干预|实验)组人数为{count}"
    return name, before+"|"+after


def metric(q):
    # A change from baseline can itself be an outcome with one p-value.
    # Still defer genuine version comparisons and changes in the p-value.
    testing_change = re.search(r"(?i)baseline|基线|组内变化|within[- ]group",q) and not re.search(
        r"(?i)versions?|revis(?:ed|ion)|supersed|how (?:did|has).{0,50}p[- ]?value change|版本|修订|取代|p值.{0,6}(?:如何变化|变化了)",q)
    phase_value = (len(_study_stage(q)) == 1 and re.search(r"(?i)p[\s_-]*(?:value|值)",q)
                   and not re.search(r"(?i)version|compare|(?<!组间)比较|版本|p值.{0,6}变化|p-value change",q))
    if not phase_value and (re.search(r"compare|difference|差异|比较|取代|supersed", q, re.I) or (
            re.search(r"change|变化",q,re.I) and not testing_change)):
        return None
    if re.search(r"p[\s_-]*(?:value|值)", q, re.I):
        return "p", r"(?<![a-z])p\s*(?:[-_ ]?value|值)?\s*(<=|>=|[=<>≤≥]|为|是|:|：|was|is)\s*(\d*\.\d+|[01]\b)(?!\d|\.\d|[eE][+-]?\d)"
    if not re.search(r"how many|number|sample size|count|人数|多少|样本量|几名|几位|几人|参与者数量", q, re.I):
        return None
    # Prefer the requested flow stage over generic sample size, except for
    # planned recruitment and actual enrolment with a stated target.
    flow = flow_metric(q)
    if flow and (flow[0] != "入组" or _study_stage(q)) and not re.search(_PLAN,q,re.I):
        return flow
    staged = staged_size(q)
    if staged:
        return staged
    if flow:
        return flow
    groups = {
        "纳入分析": r"analy[sz]ed|included in (?:the )?analysis|纳入分析|有效样本",
        "入组": r"enrolled|入组",
        "招募": r"recruited|招募",
        "排除": r"excluded|排除",
    }
    selected = [(k, v) for k, v in groups.items() if re.search(v, q, re.I)]
    if len(selected) == 1:
        label, term = selected[0]
        return label, (rf"(\d+)\s*(?:(?:participants|subjects)\s+(?:were\s+)?|名|人)?(?:{term})"
                       rf"|(?:{term})\s*(?:participants|subjects|人数|样本量)?\s*(?:was|为|[:=])?\s*(\d+)")


def paths_in(q):
    # A Chinese path cue and the following verb may touch a Latin path.
    q = re.sub(r"路径(?=[a-zA-Z0-9_.-]+/)", "路径 ", q)
    q = re.sub(r"(?i)(\.[a-z0-9]{1,8})(?=[一-鿿])", r"\1 ", q)
    return [s.rstrip(".") for s in re.findall(r"[\w.-]+(?:/[\w.-]+)+", q.casefold()) if re.search(r"\.[a-z0-9]{1,8}\b", s)]


def named_source(q, path):
    paths = paths_in(q)
    if paths:
        return any(("/" + path.casefold()).endswith("/" + token) for token in paths)
    name = path.rsplit("/", 1)[-1].casefold()
    return bool(name and re.search(r"(?<![a-z0-9_.-])" + re.escape(name) + r"(?![a-z0-9_-])", q.casefold()))


def timepoints(text):
    text = text.replace("_", " ")
    result = {("week", int(n)) for n in re.findall(
        r"(?i)(?<![a-z0-9_-])(?:wk|w)\.?\s*(\d{1,3})(?![a-z0-9_-])", text)}
    for unit, cn in [('week', '周'), ('day', '天'), ('month', '月'), ('year', '年')]:
        for n in re.findall(rf"(?:^|[|\s])(?:访视|访问|随访|研究)?{cn}(?:次)?[:：]\s*(\d+)", text):
            result.add((unit, int(n)))
        for pair in re.findall(rf"(?i)\b{unit}s?\s*(?:is|was|[-:])?\s*(\d+)|(\d+)\s*(?:[- ]?{unit}s?\b|{cn})", text):
            result.add((unit, int(pair[0] or pair[1])))
    return result


def visit_numbers(text):
    """Visit ordinals and elapsed study weeks are independent axes."""
    text = text.replace("_", " ")
    ids = re.findall(r"(?i)\bvisit(?:\s+(?:sequence(?: number)?|number|no\.?|index|order))?\s*[:#：-]?\s*(\d{1,4})(?!\d)",text)
    ids += re.findall(r"(?:访视|访问|随访)(?:序号|编号|次数|次序)?\s*[:：#]?\s*(\d{1,4})(?!\d|\s*周)",text)
    ids += re.findall(r"第\s*(\d{1,4})\s*次?(?:访视|访问|随访)",text)
    return {int(i) for i in ids}


def endpoint(text):
    return {i for i, regex in enumerate((r"primary|主要(?!阶段|研究)|主终点|主结局", r"secondary|次要|次终点|次结局"))
            if re.search(regex, text, re.I)}


def group_labels(text):
    text = text.replace("_", " ")
    labels = set()
    for name, cn in [("control","对照组"), ("intervention","干预组"), ("placebo","安慰剂组"),
                     ("treatment","治疗组"), ("experimental","实验组")]:
        if cn in text or cn.replace("组","臂") in text or re.search(rf"(?i)(?<![a-z]){name}\s*[组臂]|\b{name}\s+(?=(?:week|day|month|year)\s*\d)|\b{name}\s+(?:group|arm)\b|\b(?:arm|group)\s*:\s*{name}\b",text):
            labels.add(name)
    labels.update(re.findall(r"([甲乙丙丁戊己庚辛壬癸A-Z])组", text))
    labels.update(re.findall(r"(?i)\b(?:arm|group)\s+(?!p[-_ ]?value\b|p\s*[<=>])([A-Z])\b", text))
    return {v.lower() for v in labels}


def sites(text):
    return {site.casefold() for site in re.findall(
        r"(?i)\b([a-z0-9-]+)\s+(?:campus|hospital|clinic|laboratory)\b", text)
        if site.casefold() not in {"the", "a", "each", "which", "per"}}


def adjustment(text):
    norm=text.casefold().replace("_"," ")
    norm=re.sub(r"\b(un)?adj\.?(?=\s*(?:p\b|p值|p[- ]?value|$))",r"\1adjusted",norm)
    norm=re.sub(r"(?:未(?:做|进行|作|经过)|没有(?:做|进行)?|不做)(?:过)?(校正|调整)",r"未\1",norm)
    tags=set()
    if re.search(r"\b(?:unadjusted|non-adjusted|not adjusted|without adjustment|before adjustment|prior to adjustment|no adjustment)\b|未(?:经)?校正|校正前|未(?:经)?调整|调整前",norm):
        tags.add("unadjusted")
    if re.search(r"(?<!not )(?<!non-)\b(?:adjusted|with adjustment|after adjustment|following adjustment)\b|(?<!未)(?<!未经)校正(?!前)|(?<!未)(?<!未经)调整(?:后|(?=[）) ，,：:值]|$))",norm):
        tags.add("adjusted")
    return tags


def endpoint_context(text, left):
    """Find a single explicit outcome named earlier in this paragraph."""
    if left <= 0 or left > 1200:
        return ""
    prefix = text[:left]
    if len(endpoint(prefix)) != 1:
        return ""
    markers = list(re.finditer(
        r"(?i)\b(?:primary|secondary)\s+(?:study\s+)?(?:outcome|endpoint|measure|end point)s?\b"
        r"|(?:主要|次要)(?:结局|终点|指标|结果|评价指标)", prefix))
    if not markers:
        return ""
    marker = markers[-1]
    prior = list(re.finditer(r"[。；;!?]|\.(?=\s|$)",prefix[:marker.start()]))
    start = max(prior[-1].end() if prior else 0, marker.start()-50)
    end = re.search(r"[。；;!?]|\.(?=\s|$)",prefix[marker.end():])
    stop = marker.end()+end.end() if end else left
    return text[start:min(stop,start+175)].strip()


def respective_p(q, text):
    """Resolve exactly two ordered results with one varying dimension."""
    requested = (group_labels(q), endpoint(q))
    if any(len(x) != 1 for x in requested):
        return
    for part in re.split(r"(?<=[。！？])|(?<=\.)\s+", text):
        part = part.strip()
        if len(part) > 175 or not re.search(r"(?i)\brespectively\b|分别", part):
            continue
        if re.search(r"(?i)planned|expected|threshold|not reported|hypothetical|计划|预期|假设|阈值|未报告", part):
            continue
        m = re.search(r"(?i)(?<![a-z])p(?:[- ]?values?\s+(?:of|were|are)|值分别为)\s*"
                      r"(0?\.\d+|1\.0+)\s*(?:and|和|与|、)\s*(0?\.\d+|1\.0+)"
                      r"(?:,?\s+respectively)?[。.]?$", part)
        if not m or not re.search(r"(?i)respectively|分别", m[0]):
            continue
        head = part[:m.start()]
        if any(f(q) and f(q) != f(head) for f in (timepoints, adjustment, sites)):
            continue
        ordered = []
        for func, pattern in [(group_labels,r"\b(?:control|intervention|treatment|placebo|experimental)\s+(?:group|arm)\b|(?:对照|干预|治疗|安慰剂|实验)[组臂]"),
                              (endpoint,r"\b(?:primary|secondary)\b|主要|次要")]:
            ordered.append([func(match[0]) for match in re.finditer(pattern, head, re.I)])
        if sorted(map(len,ordered)) != [1,2]:
            continue
        for idx, labels in enumerate(ordered):
            if len(labels) == 2 and labels[0] != labels[1] and requested[idx] in labels and ordered[1-idx][0] == requested[1-idx]:
                yield "= " + m[1+labels.index(requested[idx])], part


def shared_visit(text, left):
    """A single visit introduced before a semicolon list of parallel results."""
    if not left or text[left-1] not in ";；":
        return ""
    starts = list(re.finditer(r"[。！？!?]|\.(?=\s|$)",text[:left]))
    start = starts[-1].end() if starts else 0
    first = re.split(r"[;；]", text[start:left], maxsplit=1)[0].strip()
    if len(first) > 175 or len(timepoints(first)) != 1:
        return ""
    if re.search(r"(?i)\b(?:planned|expected|hypothetical)\b|计划|预计|假设", first):
        return ""
    if timepoints(text[start:left]) != timepoints(first):
        return ""
    # An explicit time in a different arm alone need not scope the list.
    if re.search(r"(?i)^(?:the\s+)?(?:control|intervention)\s+(?:arm|group)|^(?:对照|干预)[组臂]", first):
        return ""
    return first


_ROLE_BREAK = re.compile(
    r"(?i)[，,]|\b(?:whereas|but|while|and|versus|against|rather than|did not meet|"
    r"exceeded|below|above|compared with)\b|和|与|而非|而|但是|但|相比|未低于|低于|超过|高于|则实际")


def _p_context(clause, offset, question):
    """Narrow role detection only. Preserve the original sentence for the quote."""
    hits = list(_P_MARKER.finditer(clause))
    if len(hits) != 2:
        return clause
    first, second = hits
    cuts = list(_ROLE_BREAK.finditer(clause,first.end(),second.start()))
    if not cuts:
        return clause
    # Shared descriptors can apply to both numbers. Split the role test
    # only if one side gives a reason to exclude a measurement.
    for cut in cuts:
        before, after = clause[:cut.start()], clause[cut.end():]
        if _nonempirical_p(before, question) != _nonempirical_p(after, question):
            return before if offset == first.start() else after
    return clause


_PILOT = re.compile(r"(?i)(?<![a-z])pilot\s*(?:阶段|研究|试验)|\bpilot\b(?!s?\s+(?:license|training|flight))|preliminary (?:study|stage)|初步研究|预试(?:验)?|先导性研究|预实验|先导(?:试验|研究|阶段|实验)|试点(?:研究|阶段|试验|实验)|预研究")
_MAIN = re.compile(r"(?i)(?<![a-z])main\s*(?:阶段|研究|试验)|\(\s*main\s*\)|\bmain\s+(?:control|treatment|intervention|placebo)\b|\b(?:stage|phase)\s*:\s*main\b|\b(?:main|full.scale|definitive) (?:study|trial|experiment|phase|stage)|主阶段|主要阶段|主要研究(?!结果|发现|指标)|主体阶段|主体研究|主研究|主试验|主实验|正式(?:研究|试验|实验|阶段)")


def _study_stage(text):
    text = text.replace("_", " ")
    return {name for name, pattern in (("pilot", _PILOT), ("main", _MAIN)) if pattern.search(text)}


_P_MARKER = re.compile(metric("p-value")[1],re.I)


def study_stage_for_span(text, section, filename):
    """Prefer sentence, then section, then file label."""
    return (_study_stage(text) or _study_stage(section or "")
            or _study_stage(re.sub(r"[_-]+"," ",filename)))


def _nonempirical_p(clause, question):
    """A prespecified outcome can have an observed value. A planned value cannot."""
    wants_pilot = _PILOT.search(question)
    wants_main = _MAIN.search(question)
    if wants_main and not wants_pilot and _PILOT.search(clause):
        return True
    if wants_pilot and not wants_main and _MAIN.search(clause):
        return True
    if re.search(
            r"(?i)\b(?:hypothetical|illustrative|simulated|simulation|"
            r"threshold|cut-?off|significance level|power (?:analysis|planning|calculation)|conjectur(?:e|ed)|training guide|reviewer training|"
            r"worked example|teaching example|for illustration|under the null|"
            r"not (?:an? )?(?:actual|empirical|observed)|never (?:observed|tested))\b|"
            r"示例|教学例|演示|假设性|假想|举例|假如|若.{0,20}(?:出现|达到)|仅供|模拟|功效规划|功效分析|培训示例|"
            r"显著性水平|阈值|截断值|临界值|猜测|推测(?:值|的)?|并非.{0,8}(?:真实|实际|观测|实测)|未(?:实际)?观测到", clause):
        return True
    if re.search(r"(?i)withdrew|disowned|\btypos?\b|misprint|erroneous|retract|withdrawn|转录错误|错误转录|误录|误记|误写|误印|笔误|撤回|有误",clause):
        return True
    if re.search(r"(?i)\b(?:observed|actually measured|empirical|obtained|yielded|corrected)\b|"
                 r"实际(?:观测|测得|观察|检验)|实测|观测到|更正为|校正后",clause):
        return False
    return bool(re.search(
        r"(?i)\b(?:assumed|anticipated|expected|predicted|targeted|estimated for planning)\b|"
        r"(?:prespecified|pre-specified|planned)\s+(?:a )?p[- ]?(?:value|[<>=])|"
        r"预期|预计|假定|预设.{0,4}[pP](?:值|\s*[=<>≤≥])|计划达到|预想|预测值|假设.{0,3}为",clause))


def count_context(text, start, end):
    """Limit a count qualifier to its side of a contrast."""
    if len(re.findall(r"\d+",text))<2:
        return text
    left, right = 0,len(text)
    for cut in re.finditer(r"(?i)\b(?:but|whereas|while|however|instead|although|contrasts? with|and(?=\s+(?:\d|(?:in|for) the|the (?:control|treatment))))\b|但(?:是)?|而(?:非|且)?|然而|实际上|[,，](?=\s*(?:only|仅|实际|最终|正式|主研究|对照组|治疗组|干预组|实验组|\d+人进入|the main|the actual|the corrected))",text):
        if cut.end() <= start:
            left = cut.end()
        elif cut.start() >= end:
            right = cut.start()
            break
    return text[left:right].strip()


def unreliable_count(context):
    # A task or construct can have a name that resembles a planning cue.
    context = re.sub(
        r"(?i)\b(?:prime[- ]target|target (?:language|detection|audience|word|stimulus|object)|"
        r"simulation(?:-based)? (?:task|training|learning|exercise)|planning (?:ability|skill)|"
        r"expected (?:value|utility)|planned behavio[u]?r|rumou?r recognition|training example recall)\b",
        "topic",without_topic(context))

    return bool(re.search(
        r"(?i)\b(?:planned|planning|target(?:ed)?|projected|expected|never|anticipated|hypothetical|predicted|assumed|"
        r"no evidence|not supported|initially reported|incorrect value|incorrectly|false(?:ly)?|erroneous(?:ly)?|"
        r"rumou?red|rumou?r|withdrawn|retracted|training example|simulation|simulated|did not reach)\b"
        r"|撤回|作废|培训示例|模拟人数|并未达到|未获证实|没有证据|未经证实|误报|传闻|传言|模拟计数|模拟给出|预期|预测|假设|计划|目标(?:人数|入组|招募)|预计",context))


def scoped_span(q, b, match, *, is_p=False, filename=""):
    text = b["text"]
    section = str(b.get("section") or "")
    # Split clauses at punctuation, keeping decimals intact.
    breaks = [0] + [m.end() for m in re.finditer(r"[。；;!?]|\.(?=\s|$)", text)] + [len(text)]
    if b.get("kind") == "table_row":
        # Column labels can contain abbreviations, e.g. "Adj. p".
        breaks = [x for x in breaks if not re.search(r"(?i)\b(?:un)?adj\.$",text[:x])]
    left = max(x for x in breaks if x <= match.start())
    right = min(x for x in breaks if x >= match.end())
    clause = text[left:right]
    # Bind a short anaphoric continuation to its immediate antecedent only.
    if left and re.match(r"(?i)\s*(?:its\b|this (?:outcome|endpoint)|该指标|其[Pp值])", clause):
        prior = max(x for x in breaks if x < left)
        antecedent = text[prior:left]
        if len(endpoint(antecedent)) == 1 and len(text[prior:right]) <= 175:
            left = prior
            clause = text[left:right]
    column_context = ""
    if not is_p and not re.search(_PLAN,q,re.I) and re.search(r"(?i)(?:not|never|planned|expected|targeted|拟|计划|预计|未能|未)\s*$",text[left:match.start()]):
        return None
    if not is_p and not re.search(_PLAN,q,re.I):
        context = count_context(clause,match.start()-left,match.end()-left)
        if unreliable_count(context):
            return None
        if re.search(r"(?i)\bbaseline\b|基线",q) and re.search(r"(?i)follow[- ]?up|随访",clause) and not re.search(r"(?i)\bbaseline\b|基线",clause):
            return None
        if _study_stage(q)=={"main"} and "pilot" in study_stage_for_span(context,section,filename):
            return None
    if is_p and b.get("kind") == "table_row":
        # Columns may share row dimensions, never another p column's qualifiers.
        cells = text.split("|")
        target = text.count("|", 0, match.start())
        statistical = {j for j,cell in enumerate(cells)
                       if re.search(r"(?i)(?<![a-z])p(?![a-z])",cell.split(":",1)[0])}
        if target in statistical and len(statistical)>1:
            column_context = " | ".join(cell for j,cell in enumerate(cells)
                                        if j==target or j not in statistical)
            for labels in (endpoint, adjustment, group_labels, timepoints):
                wanted = labels(q)
                if wanted and labels(text) and labels(column_context) != wanted:
                    return None
    if is_p:
        observed = re.search(r"(?i)observed|measured|actual|实测|实际|观测",q)
        cutoff = re.search(r"(?i)threshold|significance level|cutoff|显著性水平|阈值",q)
        context = column_context or _p_context(clause,match.start()-left,q)
        requested = _study_stage(q)
        if len(requested)==1:
            # The nearest explicit phase takes precedence over a file name.
            actual = study_stage_for_span(context,section,filename)
            if not actual and context != clause and _study_stage(clause) == requested:
                actual = requested
            if actual and actual != requested:
                return None
            if not actual and ("pilot" in requested or len(list(_P_MARKER.finditer(text))) > 1):
                return None
        if (observed or not cutoff) and _nonempirical_p(context,q):
            return None
    def aligned(labels):
        """Keep shared context but bind a varying label to its own value."""
        if b.get("kind") == "table_row" and labels is endpoint:
            cell = text[text.rfind("|",0,match.start())+1:match.start()]
            if endpoint(cell):
                return endpoint(cell)
        if not is_p and labels is group_labels and len(labels(clause))>1:
            return labels(count_context(clause,match.start()-left,match.end()-left))
        all_labels = labels(clause)
        if len(all_labels) <= 1:
            return all_labels or labels(section)
        # Never take a time point or arm introduced for the following value.
        before = text[left:match.start()]
        value_pattern = r"(?i)(?<![a-z])p\s*(?:[-_ ]?value|值)?\s*(?:<=|>=|[=<>≤≥]|为|是|:|：|was|is)\s*(?:\d+(?:\.\d+)?|\.\d+)"
        values = list(re.finditer(value_pattern, clause))
        if len(values) > 1 and not labels(clause[:values[0].start()]):
            # In "p=... at week 4 and p=... at week 8" both labels follow.
            # Accept only consistent suffixes, never borrow the previous visit.
            for j, val in enumerate(values):
                if val.start() == match.start()-left:
                    end = values[j+1].start() if j+1 < len(values) else len(clause)
                    suffix = clause[val.end():end]
                    if labels in (group_labels, endpoint):
                        target_pattern = (
                            r"(?:(?:control|intervention|experimental|treatment|placebo)\s+(?:group|arm)\b"
                            r"|(?:对照|干预|治疗|实验|安慰剂)[组臂])" if labels is group_labels else
                            r"(?:(?:primary|secondary)\s+(?:outcome|endpoint|measure)\b|(?:主要|次要)(?:结局|终点|指标))")
                        suffix_pattern = re.compile(
                            r"(?i)^\s*(?:[（(]\s*)?(?:(?:was|is)\s+(?:observed|reported|recorded)\s+)?"
                            r"(?:(?:for|in|among)\s+(?:the\s+)?)?" + target_pattern)
                        pieces = [clause[v.end():values[t+1].start() if t+1<len(values) else len(clause)]
                                  for t,v in enumerate(values)]
                        if all(suffix_pattern.match(x) and len(labels(x)) == 1 for x in pieces):
                            return labels(suffix)
                        return set()
                    if labels is timepoints and re.match(
                            r"(?i)^\s*(?:\(?\s*(?:at|on|in)\s+(?:week|wk|day|month|year)|[（(]?\s*第\s*\d+\s*[周天月年])", suffix):
                        return labels(suffix)
                    return set()
            return set()
        prior_values = [val for val in values if val.end() <= len(before)]
        if prior_values:
            before = before[prior_values[-1].end():]
        return labels(before)

    for labels in (group_labels, adjustment, sites):
        wanted = labels(q)
        if not wanted:
            continue
        if b.get("kind") == "table_row" and labels is adjustment:
            # Select the analysis column before inspecting the remaining row.
            cell = text[text.rfind("|",0,match.start())+1:match.start()]
            if adjustment(cell):
                if adjustment(cell)!=wanted:
                    return None
                continue
        if b.get("kind") == "table_row" and labels is group_labels:
            cell = text[text.rfind("|", 0, match.start())+1:match.start()]
            column = re.search(r"(?i)\b(control|intervention|treatment|placebo|experimental)[_ -]$",cell)
            if column:
                if {column[1].lower()} != wanted:
                    return None
                continue
        if wanted != aligned(labels):
            return None
    requested_visits = visit_numbers(q)
    if requested_visits and requested_visits != (visit_numbers(column_context or clause) or visit_numbers(section)):
        return None
    when = timepoints(q)
    visit = ""
    if when and when != aligned(timepoints):
        if timepoints(clause) or timepoints(section):
            return None
        visit = shared_visit(text, left)
        if not visit or timepoints(visit) != when:
            return None
    want = endpoint(q)
    found = endpoint(clause) or endpoint(section)
    context = ""
    if want and not found and b.get("kind") != "table_row":
        context = endpoint_context(text, left)
        found = endpoint(context)
        if not found and endpoint(text[:left]):
            return None
    if want and found and not want.intersection(found):
        return None
    if want == {1} and not found:
        return None
    if len(found) > 1 and len(want) == 1 and aligned(endpoint) != want:
        return None
    if visit:
        if context and context != visit:
            return None
        context = visit
    if right-left <= 175:
        return text[left:right].strip(), context
    start = max(left, match.start()-85)
    if start > left:
        boundary = re.search(r"\s+", text[start:match.start()])
        if boundary:
            start += boundary.end()
    return text[start:min(right, start+175)].strip(), context


def explicit_projects(text):
    """Extract delimited project names. Avoid using a known prefix as the whole ID."""
    marker = r"(?:(?i:\bproject\b)|项目)"
    quoted = r"""[“‘"「']([^“”‘’"「」'\n]{1,70})[”’"」']"""
    names = set()
    for pattern in [marker + r"\s*[:：]?\s*" + quoted, quoted + r"\s*" + marker]:
        names.update(s.casefold().strip() for s in re.findall(pattern, text))
    # Require explicit ID syntax or initial capitals for unquoted Latin names.
    token = r"(?:[A-Z][a-zA-Z0-9]*(?:[_.-][A-Za-z0-9]+)*|\d+)"
    name = rf"({token}(?:[ \t]+{token}){{0,4}})"
    for pattern in [marker + r"\s*" + name + r"(?=$|[?？!。，,;；:：\s'’]|[.](?![a-zA-Z0-9])|的|中|在|下)",
                    r"(?<![a-zA-Z0-9_.-])" + name + r"\s*" + marker]:
        for raw in re.findall(pattern,text):
            raw = re.sub(r"^(?:For|In|From|The|Under|Regarding|Within|On|According To)\s+", "", raw)
            if raw.casefold() not in {"id","name","code","the","which","what","this","that","your","our","for","in","each","a"}:
                names.add(raw.casefold())
    # Suffixes in CJK project names are significant even without word breaks.
    for pattern in [r"(?:\bproject\s+|项目\s*)([一-鿿A-Za-z0-9]{2,24}?)(?=[，,。?？\s]|的(?:干预|对照|主要|次要|第\d+周)|$)",
                    r"([一-鿿A-Za-z0-9]{2,24})\s*(?:项目|\bproject\b)"]:
        for raw in re.findall(pattern,text,re.I):
            if not re.search("[一-鿿]",raw):
                continue
            raw = re.sub(r"^(?:请问|请查|关于|针对|对于|根据|围绕|在|就)+","",raw)
            raw = re.split(r"第\d+(?:周|月|天)|[的在中里下]|干预[组臂]|对照[组臂]",raw,maxsplit=1)[0]
            if raw:
                names.add(raw.casefold())
    return names


def project_scope(question, docs):
    """Bind a named project using extracted metadata, with token boundaries for IDs."""
    projects={}
    for doc in docs:
        name=str((doc.get("metadata_flat") or {}).get("project") or "").strip().casefold()
        if name and (len(name)>=2 or re.search(r"(?i)project\s+"+re.escape(name)+r"\b",question)):
            projects.setdefault(name,[]).append(doc)
    matches=[]
    for name in projects:
        pattern=(r"(?<![a-z0-9_-])" if name[0].isascii() else "")+re.escape(name)
        if name[-1].isascii():
            pattern+=r"(?![a-z0-9_-])"
        for match in re.finditer(pattern,question.casefold()):
            matches.append((match.start(),match.end(),name))
    chosen={name for left,right,name in matches if not any(
        lo<=left and hi>=right and hi-lo>right-left for lo,hi,_ in matches)}
    if projects and all((d.get("metadata_flat") or {}).get("project")
                        for d in docs if d.get("role", "document") == "document"):
        named = explicit_projects(question)
        if named and not named.intersection(projects):
            if not chosen and re.search(r"""(?:项目|\bproject\b)\s*[:：]?\s*[“‘"「']|[”’"」']\s*(?:项目|\bproject\b)""", question, re.I):
                return []
            for name in named:
                if not chosen and (re.search(r"[a-z]",name) or re.search(r"期$",name)):
                    return []
                if any(name.startswith(key) and len(name)>len(key) and
                       not re.match(r"^(?:的|中|在|里|下|报告|从v[0-9]|最新版本|当前版本|现行版本|第\d+周)",name[len(key):]) for key in chosen):
                    return []
    if chosen:
        return [doc for doc in docs if any(doc is item for name in chosen for item in projects[name])]
    return docs


def sheet_labels(question):
    labels=set()
    for pattern in (r"""[“‘"'‘「《]([^”’"'」》]{1,31})[”’"'」》]\s*(?:work)?sheet\b""",
                    r"""[“‘"'「《]([^”’"'」》]{1,31})[”’"'」》]\s*(?:的\s*)?工作表""",
                    r"""(?:(?:work)?sheet\b|工作表)\s*(?:(?:named|called)\s+|名为\s*)?[:：]?\s*[“‘"'「《]([^”’"'」》]{1,31})[”’"'」》]"""):
        labels.update(x.strip().casefold() for x in re.findall(pattern,question,re.I))
    # Unquoted single-token names at the end of a question or before a
    # Chinese predicate. Do not infer a sheet from ordinary prose.
    for name in re.findall(r"(?i)(?:\bworksheet\s+|工作表\s*)([a-z][a-z0-9_-]{0,30})(?=\s*(?:[?.？。]?$|被|中|内|上|是否))",question.strip()):
        labels.add(name.casefold())
    return labels


# Only allow known statistical qualifiers after the p-value header.
# Yield matches against the original row so all quotation offsets stay valid.
_TABLE_NUMBER = re.compile(r"([:：])\s*(\d*\.\d+|[01]\b)(?!\d|\.\d|[eE][+-]?\d)")
_TABLE_SUFFIX = re.compile(
    r"(?i)p(?:[-_ ]?value|值)(?P<scope>[^:：|]{1,85})$")

def shared_group_counts(text, label):
    """Read coordinated groups only when a single stage governs the sentence."""
    for sentence in re.finditer(r"[^。.!?；;\n]+",text):
        body = sentence[0]
        if not group_labels(body):
            continue
        stages = {k for k,v in _FLOW_STAGES.items() if re.search(v,body,re.I)}
        if re.search(r"(?i)final analysis|最终分析",body) and re.search(r"(?i)included|纳入",body):
            stages.add("纳入分析")
        if re.search(r"本研究共纳入|纳入本研究",body) and "最终分析" not in body:
            stages.add("入组")
        if re.search(r"(?i)screening for eligibility",body) and re.search(r"(?i)were assessed",body):
            stages.add("筛选")
        if re.search(r"进入(?:对照|治疗|干预|实验)组",body):
            stages.add("入组")
        if stages != {label} or re.search(r"(?i)excluded|did not|not included|dropped out|withdrew|declined|refused|never|未纳入|未入组|未进入|排除|退出|失访",body):
            continue
        # Keep the group modifier attached; ignore bare numbers and percentages.
        number = r"(?<![\d.,-])(\d+)(?![\d%％]|[.,]\d)"
        group = r"(?:control|treatment|intervention|placebo|experimental) (?:arm|group)"
        pattern = (rf"{number}(?=\s+(?:(?:participants|people|subjects)\s+)?"
                   rf"(?:were included )?in (?:the )?{group})"
                   rf"|{number}(?=\s*[人名位]进入(?:对照|治疗|干预|实验|安慰剂)组)"
                   rf"|(?:对照|治疗|干预|实验|安慰剂)组(?:纳入|有)?\s*{number}(?=\s*[人名位])")
        yield from re.compile(pattern,re.I).finditer(text,sentence.start(),sentence.end())


def measurement_matches(pattern, text, table_p):
    yield from re.finditer(pattern, text, re.I)
    if not table_p:
        return
    for m in _TABLE_NUMBER.finditer(text):
        head = text[text.rfind("|",0,m.start())+1:m.start()].strip()
        suffix = _TABLE_SUFFIX.fullmatch(head)
        if not suffix:
            continue
        scope = suffix["scope"]
        if not (endpoint(scope) or adjustment(scope)):
            continue
        rest = re.sub(r"(?i)primary|secondary|outcome|endpoint|unadjusted|adjusted|"
                      r"主要|次要|结局|终点|指标|[未已]?(?:校正|调整)[前后]?","",scope)
        if re.fullmatch(r"[\s,，()（）_–—-]*",rest):
            yield m


def measurements(q, docs, spec, versions, superseded, *, include_context=False):
    sheets=sheet_labels(q)
    label, pattern = spec
    explicit = [d for d in docs if named_source(q, d["path"])]
    names = re.findall(r"(?i)[\w.-]+\.(?:md|txt|pdf|csv|docx|xlsx|html|tsv|json)\b", q)
    if not explicit and names and not paths_in(q):
        keys = {re.sub(r"[\s_-]+", "", name.rsplit(".", 1)[0].casefold()) for name in names}
        explicit = [d for d in docs if keys.intersection(d.get("aliases") or [])]
    if not explicit and (names or paths_in(q)):
        return []
    scoped = project_scope(q,docs)
    hits = {}
    for d in scoped:
        if explicit and d not in explicit:
            continue
        if d.get("role") != "document" or d.get("duplicate_of") or d.get("permission", {}).get("restricted"):
            continue
        if not explicit and label != "计划样本量" and not family_match(q, [d]):
            continue
        if versions:
            if not any(re.fullmatch(r"(?:v(?:ersion)?\s*)?" + re.escape(v), str(d.get("version_label") or d.get("version")), re.I) for v in versions):
                continue
        elif not explicit and (d["doc_id"] in superseded or (
                re.search(r"(?i)\b(?:latest|current|final version)\b|当前版本|最新|现行|终稿|定稿", q)
                and d.get("is_current") is False)):
            continue
        for b in d.get("blocks", []):
            text = b["text"]
            if sheets and str((b.get("locator") or {}).get("sheet","")).casefold() not in sheets:
                continue
            context = str(b.get("section") or "") + " " + text
            if re.search(r"changed from|变化前|原先", text, re.I):
                continue
            if label == "p" and b.get("kind") != "table_row":
                for value, span in respective_p(q, text):
                    hits.setdefault((value,d["doc_id"]), ((False,False,False),d,span,b,""))
            matches = measurement_matches(pattern, text, label == "p" and b.get("kind") == "table_row")
            if label in _FLOW_STAGES and group_labels(q) and b.get("kind") != "table_row":
                matches = [*matches, *shared_group_counts(text,label)]
            for m in matches:
                value = "".join(x for x in m.groups() if x)
                if label == "p":
                    # A lone marker followed by two bare values does not tell
                    # us which measurement the first one describes.
                    if re.match(r"(?i)^\s*(?:和|与|及|、|and\b)\s*(?:0?\.\d+|1\.0+)", text[m.end():]):
                        continue
                    op = m[1] if m[1] in ("=", "<", ">", "≤", "≥", "<=", ">=") else "="
                    x = Decimal(m[2])
                    if x > 1 or (op == ">" and x == 1) or (op == "<" and x == 0):
                        continue
                    value = op + " " + m[2]
                pair = scoped_span(q, b, m, is_p=label == "p", filename=d.get("name",""))
                if not pair:
                    continue
                span, context_quote = pair
                if not span or not size_supported(label, span, q):
                    continue
                priority = (bool(re.search(ROLES["results"], d["name"], re.I)),
                            bool(re.search(r"primary|主要", context, re.I)), bool(d.get("is_current")))
                # Keep distinct sources even when their numerical findings agree.
                # A duplicate document was already excluded at inventory time.
                key=(value,d["doc_id"])
                if key not in hits or hits[key][0] < priority:
                    hits[key] = (priority, d, span, b, context_quote)
    if label == "p" and len(_study_stage(q)) == 1 and len(hits) > 1:
        # Two unlabelled findings cannot be assigned to different phases by order.
        def marked(hit):
            _, doc, span, block, _ = hit
            return study_stage_for_span(span,block.get("section"),doc.get("name",""))
        hits = {key:hit for key,hit in hits.items() if marked(hit)}
    return [(v, d, span, b, anchor) if include_context else (v, d, span, b) for (v,_), (_, d, span, b, anchor) in hits.items()]


# Research methods: match the requested facet, not a title repeating the project.
_METHOD_TERMS = (
    (r"recording (?:device|equipment|instrument)|audio recorder|(?:what|which) recorder|录音设备|录音器材|录音机|设备.{0,5}录音|录音.{0,8}设备",
     r"\brecorder\b|录音机|录音笔|录音器|录音装置"),
    (r"language task|linguistic task|语言任务|语言学任务",
     r"(?:naming|decision|retelling|judg[e]?ment|completion|reading|repetition|production) task|picture[- ]naming|self-paced reading paradigm|图片命名|自控步速阅读|判断任务|复述任务|命名任务|半结构化访谈|补全任务|图片描述任务"),
    (r"audio capture frequency|sampling (?:rate|frequency)|sample rate|采样频率|采样率",
     r"\d\s*(?:kHz|千赫)|(?:sampl|采样).{0,30}\d\s*Hz"),
    (r"annotation (?:tool|software|platform)|标注工具|标注软件|软件.{0,6}标注|标注.{0,10}软件|platform.{0,30}label",
     r"(?:annotat|labeling|labelling|标注|注释).{0,70}(?:ELAN|Praat|tool|software|软件|工具)|(?:ELAN|Praat|软件|工具).{0,55}(?:annotat|label|标注)"),
    (r"scoring (?:rubric|method|scheme|scale)|proficiency scor|评分标准|评分方法|评分量表",
     r"\brubric\b|(?:score[ds]?|rated).{0,50}(?:scale|point|criterion)|评分.{0,30}(?:分制|量表|等级|维度)|整体评分法|(?:量表|分制).{0,20}评分"),
    (r"inclusion criteri(?:a|on)|纳入标准|入选标准|年龄.{0,6}要求|who qualified|eligible to|eligible for",
     r"eligib(?:le|ility)|to be included|inclusion required|were included if|participants were required to be|only .{1,115}(?:were enrolled|were recruited|were admitted|were allowed|were included|could participate)|仅纳入|仅招募|参与者必须|被试须为|方可参加|纳入条件|入选条件"),
    (r"exclusion criteri(?:a|on)|排除标准|排除.{0,9}标准|排除.{0,6}参与者|参与者.{0,5}被排除|kept out of|criteria.{0,45}removed",
     r"were excluded|excluded if|excluded anyone|excluded participants|exclusion applied|ineligible|被排除|予以排除|排除条件|不纳入|排除了|不符合入组"),
    (r"elicitation (?:method|technique)|诱发方法|引出方法|方式引出|samples elicited|researchers get the language|诱导方法",
     r"to elicit|used .{0,55} to prompt|诱发.{0,15}样本|elicit(?:ed|ation) (?:by|using|through|via|with)|通过.{1,35}(?:诱发|引出|诱导)"),
    (r"transcription (?:tool|software)|转写工具|转写软件|转录软件|转[写录].{0,14}软件|program.{0,15}transcri",
     r"(?:transcri|转写|转录).{0,65}(?:ELAN|Praat|software|软件|工具)|(?:ELAN|Praat|软件|Transcriber\w*).{0,40}(?:transcri|转录|转写)"),
)


# Each pair identifies a direct question and its candidate evidence.
_METHOD_LOOKUPS = (
    # Coding software
    (
        r"coding (?:software|tool|platform)|编码.{0,18}(?:软件|工具|平台)",
        r"编码(?:工作|处理)?(?:使用|采用|改用)[一-鿿]{2,18}\d+\.\d+|编码(?:工作|处理)?(?:使用|采用|改用|借助)\s*[“「a-z]|(?:使用|采用|改用|借助)\s*[“「a-z].{1,36}(?:进行|完成)编码|"
        r"\bcod(?:ed|ing)\b.{0,70}\b(?:using|with|software|tool|in)\b|"
        r"\b(?:used|relied on|using|with|adopted|selected)\b.{0,55}\b(?:to code|for coding)\b|"
        r"编码.{0,18}(?:软件|工具|平台)",
    ),
    # Instrument model
    (
        r"(?:instrument|microphone|loudspeaker|sensor|camera|recorder|spectrometer) model|"
        r"哪(?:款|种|台|一款)(?:照度计|测量仪|温度计|声级计|传声器|光谱仪|[一-鿿]{1,6}计型号)|"
        r"型号.{0,6}(?:仪器|乐器|分析仪|传声器|传感器|照度计|光谱仪|钢琴)|(?:仪器|乐器|分析仪|传声器|传感器|照度计|光谱仪|钢琴).{0,14}型号",
        r"instrument model|(?:relied on|using|used)\s+(?:the |a )?[a-z]+(?:\s+[a-z]+){1,4}\s+mic(?:rophone)?\b|\b[a-z]{2,}(?:-[a-z]+){1,3}\s+(?:meter|sensor|camera)\b|"
        r"\b\d{2,5}[a-z]{0,3}\b.{0,22}\b(?:tracker|microphone|[a-z]*meter|sensor)\b|"
        r"(?:使用|改用|采用)(?:的是)?[a-z\s&]{1,30}[a-z]{1,5}(?:-[a-z0-9]{1,6}){1,3}(?:型|.{0,10}模块)|"
        r"\b(?:piano|grand)\b.{0,42}\b(?:using|with)\s+\w+\s+[a-z]{2,6}\b|"
        r"(?:[a-z]{2,6}|[a-z]{1,6}-?\d+)(?:三角|立式)?钢琴|\b[a-z]+\s+\d+\s+\w*(?:meter|scope|sensor|camera)\b|"
        r"model\s+(?:[a-z]+-?)?\d|\d+[a-z]{0,3}\s*型|(?:仪器|传感器|设备|记录仪|钢琴|测量仪|型号).{0,35}[a-z]+[ -]?\d|"
        r"(?:recorded|measured|captured|tracked|used|using|instrument|sensor|camera|recorder|spectrometer)(?:(?!\b(?:participant|subject|sample|record|ID|code|version|revision)\b).){0,65}\b(?!v\d)[a-z]{1,6}-?\d|"
        r"\b[a-z]{1,6}-?\d[\w-]*.{0,25}(?:meter|sensor|camera|recorder|piano|instrument|microphone|loudspeaker|analy[sz]er)",
    ),
    # Sampling interval
    (
        r"sampling interval|(?:抽样|采样)间隔",
        r"sampling interval|\bintervals?\b|\bevery\s+\w+\s+(?:seconds?|minutes?|hours?|days?)|"
        r"(?:抽样|采样)间隔|每.{1,10}(?:秒|分钟|小时|天)(?:为|作为)间隔|每隔.{1,10}(?:秒|分钟|小时|天)",
    ),
    # Transcription tool
    (
        r"transcription (?:tool|software)|(?:工具|软件).{0,8}转[写录]|"
        r"转[写录].{0,16}(?:工具|软件)",
        r"\btranscripts? (?:was |were )?(?:generated|produced|created) (?:with|using|via)\b|\btranscription (?:was |is )?(?:performed|completed|done|conducted) (?:with|using|via|in)\b|"
        r"转[写录](?:工作|处理)?(?:使用|采用|改用|借助)\s*[“「a-z]|transcrib\w*.{0,60}(?:using|with|via|in)\b|"
        r"transcription (?:tool|software)|\b(?:switched to|used|adopted|selected)\s+.{1,45}\bfor transcrib\w+|"
        r"转[录写].{0,10}借助[“「].{1,20}[”」]|(?:使用|采用|改用).{1,20}(?:速录|转写|转录).{0,10}(?:转录|转写)|"
        r"转[录写](?:器|系统|助手|引擎)|转[写录](?:工作)?(?:使用|改用).{1,18}(?:录器|转写台|转录台|整理台)|转[写录].{0,30}(?:软件|工具)|(?:软件|工具).{0,40}转[写录]",
    ),
    # Data archive
    (
        r"data archive|数据(?:档案|存档|归档|存放.{0,10}库)",
        r"\b(?:archive|corpus|repository|data vault|(?:drawn|obtained|sourced).{0,18}from .{2,45}(?:bank|vault|library|collections)|archived|deposited)\b|"
        r"存档|归档|资料中心.{0,14}(?:收录|保存|存储)|资料[馆库]|典藏库|数据(?:取自|来源).{1,24}库|数据来源.{0,20}(?:文献库|档案中心)|(?:使用|采用|选用)(?:的是|了)?[^。，]{2,22}登记档案|数据中心.{0,20}档案|档案[馆库]|数据档案|记录库",
    ),
    # Observation site
    (
        r"observation site|观[测察](?:点|地点|站点)|观[测察]的地点",
        r"observation site|\bcounts? (?:were |was )?taken from the (?!data|file|table|archive)|"
        r"实地考察(?:地点|工作.{0,8}在.{1,24}完成)|实地观察法[，,]\s*在[^。；，]{2,30}(?:设置|对|进行|开展)|在[^。；，]{2,24}(?:进行|开展)[^。；，]{0,12}观[测察]|观[测察]在.{2,22}(?:进行|开展)|"
        r"(?:observations?|recorded|observed|data were collected).{1,85}\b(?:at|in)\s+(?!(?:version|revision|v\d|the (?:morning|afternoon|evening)|\d))\w+|"
        r"观[测察](?:点|地点|站点)",
    ),
)

def direct_method_lookup(facet):
    return any(facet == pattern for _,pattern in _METHOD_LOOKUPS)


def archive_detail(question):
    if re.search(r"(?i)数据档案|data archive",question):
        if re.search(r"(?i)字段.{0,15}(?:编排|排列|顺序)|field order",question):
            return r"字段.{0,24}(?:依次|排列|编排|顺序|第一列)|(?:依次|顺序|第一列).{0,24}字段|field order|(?:fields|columns).{0,35}\border(?:ed)?\b|order of (?:the )?(?:columns|fields)"
        if re.search(r"(?i)口径|如何界定|定义|definition of",question):
            if re.search(r"(?i)登记年份|registration year",question):
                return (r"登记年份.{0,15}(?:定义|指|界定|是|按|为准|取自|依据|采用)|"
                        r"(?:定义|界定).{0,16}登记年份|(?:definition of (?:the )?registration year|"
                        r"registration year.{0,85}\b(?:means|refers to|denotes|is|records|represents|indicates|defined)\b|"
                        r"defines? (?:the )?registration year)")
            return r"统计口径|界定|定义|标准|指的是|为准|defined|criteria"

def method_facet(question):
    detail = archive_detail(question)
    if detail:
        return detail
    if re.search(r"(?i)\bcompare|differences?|supersed|replac|changes?|versus|\bvs\b|比较|变化|区别|差异|取代",question):
        return None
    if re.search(r"(?i)\b(?:which|what|where)\b|哪|什么|多少|多久|何处|多长时间|何种",question):
        matches=[b for a,b in _METHOD_LOOKUPS if re.search(a,question,re.I)]
        if len(matches)==2 and all(_METHOD_LOOKUPS[k][1] in matches for k in (0,3)):
            # Transcripts may be the input to coding, not the requested tool.
            if re.search(r"编码(?:任务)?的?(?:软件|工具|平台)",question) and not re.search(
                    r"转[写录]的?(?:工具|软件)",question):
                return _METHOD_LOOKUPS[0][1]
        if len(matches)==1:
            return matches[0]
    hits=[(a,b) for a,b in _METHOD_TERMS if re.search(a,question,re.I)]
    # The name of a task is context when the question asks how it was scored.
    if len(hits)==2 and _METHOD_TERMS[1] in hits:
        hits.remove(_METHOD_TERMS[1])
    return "|".join(hits[0]) if len(hits)==1 else fieldwork_rule(question) if not hits else None

def fieldwork_rule(question):
    """Differentiate an annotation instruction from a rule to exclude material."""
    if re.search(r"(?i)\b(?:why|reason|cause[ds]?)\b|原因|为什么|为何",question) and not re.search(
            r"(?i)\b(?:excluded|excluding|discarded|removed|dropped|exclusion|dropping|omitted)\b|排除|剔除|舍弃|弃用",question):
        return None
    if re.search(r"(?i)\b(?:why|what|which|how)\b|什么|原因|为何|为什么|如何|哪",question) and re.search(
            r"(?i)\b(?:excluded|excluding|discarded|removed|dropped|exclusion|dropping|omitted)\b|排除|剔除|舍弃|弃用",question):
        if not re.search(r"(?i)exact (?:age|date|time|number)|specific (?:detail|effect)|具体年龄|确切时间|具体日期",question):
            return (r"(?i)\b(?:excluded|discarded|removed|dropped|omitted|left out|exclusion)\b|排除|剔除|舍弃|弃用|未纳入")
    if re.search(r"(?i)\b(?:annotators?|coders?|coded|tagged|coding rule|coding guideline|classify|classified|labelled|labeled|coding manual)\b|编码员|标注员|如何标注|标注规则|编码规则|如何编码|如何判定",question):
        return (r"(?i)\b(?:annotators?|coders?|coded|tagged|coding|classify|classified|annotated|labelled|labeled|mark as)\b|编码员|标注员|标注规范|标注规则|编码规则|标为|标记为|标注为|编码为|归为|判定为|视为")
    return None


def without_project_names(text,documents):
    """Ignore literal project identifiers when classifying the requested operation."""
    names={str((doc.get("metadata_flat") or {}).get("project") or "").strip() for doc in documents}
    for name in sorted(names,key=lambda v:(-len(v),v)):
        if len(name)<2:
            continue
        if len(name)<5 and not re.search(r"[一-鿿]",name):
            if not re.search(r'''(?i)(?:project\s+|["'“‘])'''+re.escape(name),text):
                continue
        pattern=(r"(?<![a-z0-9_-])" if name[0].isascii() else "")+re.escape(name)
        if name[-1].isascii():
            pattern+=r"(?![a-z0-9_-])"
        text=re.sub(pattern," ",text,flags=re.I)
    return text
