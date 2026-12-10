"""Evidence cues for separating completed research, protocols, and synthesis."""

import re

from question import PROTOCOL, REUSE


PRIMARY_REQUEST = re.compile(
    r"\b(?:original|primary)\s+(?:empirical\s+(?:research|stud(?:y|ies)|evidence)|(?:research )?data)"
    r"|\b(?:newly collected|new data collected|collect(?:ing|ed)? (?:new|original) data)\b"
    r"|原始实证|原始数据|新采集|独立采集|实际招募", re.I
)
MIXED_STUDY_ROLES = re.compile(
    r"\b(?:compare [^.?;]{0,120} (?:with|and|versus|vs\.?)|both [^.?;]{0,120} and) (?:systematic |scoping )?"
    r"(?:reviews?|meta.analys(?:is|es)|protocols?)\b|(?:比较|对照)[^。；]{0,70}(?:和|与|及)(?:综述|元分析)", re.I
)


def requires_original_data(question):
    return bool(PRIMARY_REQUEST.search(question) and not MIXED_STUDY_ROLES.search(question))


PROTOCOL_TITLE = re.compile(
    r"\b(?:rationale and (?:study )?design|design and rationale|protocol (?:for|of) (?:a|an|the))\b", re.I
)
CURRENT_SYNTHESIS = re.compile(
    r"\b(?:this (?:article |paper )?(?:systematic |scoping )?review|"
    r"this meta.analysis|we (?:performed|conducted|undertook|present|provide) (?:a |an |the )?"
    r"(?:systematic review|scoping review|meta.analysis)|"
    r"(?:this|the present) (?:article|paper|study) (?:presents?|describes?|provides?) "
    r"(?:a |the )?(?:study |experimental |clinical trial )?protocol|"
    r"this (?:study |trial )?protocol (?:describes|illustrates|provides|outlines))\b"
    r"|(?:本研究|本文)(?:为|开展|进行了)(?:一项)?(?:系统综述|荟萃分析)", re.I
)
PLANNED_METHOD = re.compile(
    r"\b(?:we (?:will|plan to) (?:recruit|enroll|collect|randomi[sz]e|record|measure)|"
    r"will be (?:conducted|performed|carried out)|"
    r"will be (?:randomly )?(?:recruited|enrolled|assigned|allocated|randomi[sz]ed|measured|recorded)|"
    r"will (?:recruit|enroll) (?:a total of |up to )?\d+)\b|(?:将|拟)(?:招募|随机分配|采集)", re.I
)
PAST_WORK = re.compile(
    r"\b(?:(?:published|previous|earlier|prior) (?:[\w'’-]+ ){0,2}(?:study|studies|trial|trials|work|data|results|review)"
    r"|(?:another|other) (?:researchers|authors|studies|trial|trials))\b|既往研究|其他研究|前人研究", re.I
)
LOCAL_ACTION = re.compile(
    r"\b(?:we|our team|our research team)\s+(?:(?:directly|prospectively|independently|successfully)\s+)?"
    r"(?:recruited|enrolled|randomi[sz]ed|collected|recorded|measured|surveyed|interviewed|administered|assigned)\b"
    r"|(?:本研究|我们)(?:招募|纳入|采集|记录)(?:了)?", re.I
)
OBSERVED_DESIGN = re.compile(
    r"\b(?:randomly (?:assigned|allocated|divided into)|randomi[sz]ed to|"
    r"(?:were|was) (?:randomly )?(?:recruited|enrolled|assigned|allocated|randomi[sz]ed|"
    r"assessed|surveyed|interviewed|measured|recorded)|"
    r"(?:participants|patients|volunteers|pupils|students|adults|children) "
    r"(?:who )?(?:were |had )?(?:completed|underwent|participated|received|performed)|"
    r"(?:experiments?|measurements?|field trials?|interviews?) (?:was|were) "
    r"(?:conducted|performed|carried out)|"
    r"(?:we|this study) (?:conducted|carried out|performed) (?:a |an |the )?"
    r"(?:[\w-]+ ){0,5}(?:trial|experiment|survey)|\d+ (?:[\w-]+ ){0,2}"
    r"(?:participants|patients|volunteers|students|adults|children) (?:completed|underwent|participated|received))\b"
    r"|(?:随机分配|实际完成|招募|纳入|采集|记录)(?:了)?\s*\d+\s*(?:名|位|例|份)", re.I
)
NEGATED_MEASUREMENT = re.compile(
    r"\b(?:no (?:new |original )?data (?:were|was) (?:collected|recorded)|"
    r"not (?:recruited|recorded|measured|collected|randomi[sz]ed))\b|(?:未|没有)(?:招募|采集|测量)", re.I
)



def sentence_signals(sentence):
    """Identify what the current authors report in a particular abstract sentence."""
    stated = []
    own = LOCAL_ACTION.search(sentence)
    prior = PAST_WORK.search(sentence)
    future = PLANNED_METHOD.search(sentence)
    reuse = REUSE.search(sentence)
    foreground = not prior or (own and own.start() > prior.end())
    if CURRENT_SYNTHESIS.search(sentence):
        stated.append("protocol_or_review")
    if future and foreground:
        stated.append("planned_collection")
    if reuse and foreground:
        stated.append("data_reuse")
    if foreground and not (future or reuse or NEGATED_MEASUREMENT.search(sentence)):
        if own or OBSERVED_DESIGN.search(sentence):
            stated.append("original_measurement")

    return stated


def title_signals(text):
    if PROTOCOL.search(text) or PROTOCOL_TITLE.search(text):
        return ["protocol_or_review"]
    if REUSE.search(text):
        return ["data_reuse"]
    return []
