"""Compare retained bibliography with a local prior snapshot without applying changes."""
from collections import defaultdict
from pathlib import Path

from case_input import WRAPPERS
from graph import path_record
from rank import as_list
from records import biomedical_accession, citation_id, doi, folded, metadata_fields, metadata_pointer, plain


IMPORT_FIELDS = ("title", "authors", "year", "venue")


def snapshot_for(setting, documents, faults, field, case, manifest, case_path, manifest_path):
    if setting is None:
        return None
    if isinstance(setting, dict) and "path" in setting:
        reference = Path(setting["path"])
        matches = [(data, path, "") for path, data in documents if Path(path) == reference
                   or (not reference.is_absolute() and path.endswith("/" + str(reference)))]
        if len(matches) == 1 and isinstance(matches[0][0], (dict, list)):
            return matches[0]
        faults.append({"kind": "unresolved_" + field + "_snapshot", "path": str(reference)})
        return None

    if field in manifest:
        return setting, str(manifest_path), "/" + field
    owner = next((wrapper for wrapper in reversed(WRAPPERS)
                  if isinstance(case.get(wrapper), dict) and field in case[wrapper]), "")
    return setting, str(case_path), ("/" + owner if owner else "") + "/" + field


def snapshot_entries(snapshot, fields):
    if snapshot is None:
        return
    data, location, pointer = snapshot
    if isinstance(data, dict):
        present = [field for field in fields if field in data]
        for field in present:
            base = f"{pointer}/{field}"
            for index, row in enumerate(as_list(data[field])):
                yield row, location, f"{base}/{index}" if isinstance(data[field], list) else base
        if not present and data:
            yield data, location, pointer
    else:
        for index, row in enumerate(as_list(data)):
            yield row, location, f"{pointer}/{index}" if isinstance(data, list) else pointer


def import_identity(raw, identifiers):
    if not isinstance(raw, dict):
        original = citation_id(raw)
        return original, identifiers.get(biomedical_accession(original) or original, original), False

    canonical = doi(raw.get("doi") or raw.get("DOI"))
    accessions = [biomedical_accession(f"{namespace}:{plain(raw.get(key))}")
                  for namespace, key in (("MED", "pmid"), ("PMC", "pmcid"))]
    references = list(filter(None, [canonical, *accessions, path_record(raw),
                                    citation_id(raw.get("record_id"))]))
    known = {identifiers[reference] for original in references
             if (reference := biomedical_accession(original) or original) in identifiers}
    if canonical:
        known.add(canonical)
    conflict = len(known) > 1
    original = references[0] if references else ""
    key = next(iter(known)) if len(known) == 1 else original
    return original, key, conflict


def normalized_key(field, value):
    if field == "authors":
        return tuple(folded(author) for author in value)
    if field == "year":
        return value
    return folded(value)


def prior_index(snapshot, identifiers):
    index = defaultdict(list)
    pending = []
    for raw, location, pointer in snapshot_entries(snapshot, ("existing", "records", "known_ids")):
        original, key, conflicted = import_identity(raw, identifiers)
        if not key or conflicted:
            pending.append({"record_id": original or None, "path": location, "pointer": pointer,
                            "reason": "conflicting prior identifiers" if conflicted else "missing prior identifier"})
            continue
        fields = metadata_fields(raw) if isinstance(raw, dict) else {}
        index[key].append((location, pointer, fields))
    return index, pending


def changes_for(row, observations):
    prior_fields = defaultdict(dict)
    for location, pointer, fields in observations:
        for field in IMPORT_FIELDS:
            if field in fields:
                value, raw_field = fields[field]
                source = {"path": location, "pointer": metadata_pointer(pointer, raw_field), "record_pointer": pointer}
                _, evidence = prior_fields[field].setdefault(normalized_key(field, value), (value, []))
                evidence.append(source)
    changes = {}
    conflicts = {}
    has_prior_metadata = bool(prior_fields)
    for field in IMPORT_FIELDS:
        versions = prior_fields.get(field, {})
        if len(versions) > 1:
            conflicts[field] = [{"value": value, "sources": evidence} for value, evidence in versions.values()]
            continue
        if not row.get(field) or (not versions and not has_prior_metadata):
            continue
        before, evidence = next(iter(versions.values()), (None, []))
        after = row[field]
        if before is not None and normalized_key(field, before) == normalized_key(field, after):
            continue
        changes[field] = {"before": before, "after": after, "prior_evidence": evidence,
                          "new_source": row["metadata_evidence"][field]}
    return changes, conflicts


def imports_from(prior, candidates, identifiers, batch, records):
    if prior is None and batch is None:
        return None
    existing, pending_prior = prior_index(prior, identifiers)
    pending = []
    if batch is None:
        selected = candidates
    else:
        by_id = {row["record_id"]: row for row in records}
        selected_by_id = {}
        for index, (raw, location, pointer) in enumerate(snapshot_entries(batch, ("record_ids", "records", "items"))):
            original, key, conflicted = import_identity(raw, identifiers)
            if not conflicted and key in by_id:
                selected_by_id[key] = by_id[key]
            else:
                pending.append({"record_id": original or None, "input_index": index, "proposed_action": "needs_review",
                                "batch_evidence": {"path": location, "pointer": pointer},
                                "reason": "no unambiguous retained record"})
        selected = list(selected_by_id.values())

    events = []
    for row in selected:
        key = row["record_id"]
        old = existing.get(key, [])
        changes, conflicts = changes_for(row, old)
        disputed_fields = set(row["metadata_conflicts"]).intersection(IMPORT_FIELDS)
        if conflicts or disputed_fields or row["identity_conflicts"]:
            action = "review_conflict"
        elif not old:
            action = "new" if row.get("doi") and not pending_prior else "needs_review"
        else:
            action = "update" if changes else "unchanged"
        events.append({"record_id": key, "proposed_action": action, "fields": list(changes),
                       "changes": changes, "prior_conflicts": conflicts, "current_disputed_fields": sorted(disputed_fields),
                       "prior_observations": len(old), "sources": row["sources"]})
    events.extend(pending)
    return {"status": "proposed", "scope": "organizer-local import state",
            "batch_scope": "ranked candidates" if batch is None else "explicit import batch",
            "events": events, "prior_records": len(existing), "changes_applied": 0,
            "prior_state_records_pending": pending_prior,
            "unresolved_records": len(pending_prior) + sum(event["proposed_action"] in {"needs_review", "review_conflict"}
                                                          for event in events)}
