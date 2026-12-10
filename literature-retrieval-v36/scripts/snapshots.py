"""Report retained query outcomes from fields present in provider responses."""

from records import escape, plain, query_binding, response_failure


def archived_responses(value, pointer=""):
    if isinstance(value, list):
        for index, observed in enumerate(value):
            yield from archived_responses(observed, f"{pointer}/{index}")
        return
    if not isinstance(value, dict) or value.get("source_catalog") is False:
        return
    binding = {} if any(key in value for key in ("case_id", "caseId", "output_contract")) else query_binding(value, pointer)
    query_fields = {"query": None, **binding}
    provider = plain(value.get("provider") or value.get("database") or value.get("backend")) or None
    if observed := response_failure(value):
        key, detail = observed
        yield {"status": "error", "pointer": f"{pointer}/{key}", **query_fields,
               "provider": provider, **detail}
        return
    message = value.get("message")
    if isinstance(message, dict) and value.get("message-type") == "work-list":
        total = message.get("total-results")
        items = message.get("items")
        if isinstance(items, list):
            if type(total) is int and total >= 0:
                yield {"status": "empty" if total == 0 and not items else "available",
                       "pointer": f"{pointer}/message/items", **query_fields, "provider": "Crossref",
                       "captured_count": len(items), "reported_total": total}
            elif items:
                yield {"status": "available", "pointer": f"{pointer}/message/items", **query_fields, "provider": "Crossref",
                       "captured_count": len(items)}
    total = value.get("hitCount")
    group = value.get("resultList")
    if type(total) is int and total >= 0 and isinstance(group, dict):
        items = group.get("result")
        if isinstance(items, list):
            yield {"status": "empty" if total == 0 and not items else "available",
                   "pointer": f"{pointer}/resultList/result", **query_fields, "provider": "Europe PMC",
                   "captured_count": len(items), "reported_total": total}
    if value.get("pdf_metadata") in ("unreadable", "unconfirmed_title"):
        yield {"status": "needs_extraction", "pointer": "/pdf_metadata", "query": None,
               "provider": "Publisher PDF", "reported_state": value["pdf_metadata"]}
    if value.get("publisher_metadata") == "missing":
        yield {"status": "needs_extraction", "pointer": "/", "query": None, "provider": "Publisher HTML"}
    for key in ("response", "payload", "body", "responses", "searches", "snapshots", "database_responses",
                "retained_sources", "input", "inputs"):
        if key in value:
            for child in archived_responses(value[key], f"{pointer}/{escape(key)}"):
                yield {**child, **({} if child.get("query") else binding),
                       "provider": child.get("provider") or provider}
