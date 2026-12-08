#!/usr/bin/env python3
"""Preview every worksheet (first rows/columns) for the DSH panel. No model."""
import json, sys
try:
    import openpyxl
    wb = openpyxl.load_workbook(sys.argv[1], data_only=True, read_only=True)
    tables = {}
    for name in wb.sheetnames:
        ws = wb[name]
        rows = list(ws.iter_rows(min_row=1, max_row=6, values_only=True))
        if not rows:
            tables[name] = {"columns": [], "preview": [], "rows": 0}
            continue
        columns = [str(x) if x is not None else "" for x in rows[0]]
        tables[name] = {"columns": columns, "preview": [[str(x) if x is not None else "" for x in r] for r in rows[1:]], "rows": max(0, ws.max_row - 1)}
    first = wb.sheetnames[0]
    out = {"sheets": wb.sheetnames, "tables": tables, "sheet": first, "columns": tables[first]["columns"], "preview": tables[first]["preview"], "rows": tables[first]["rows"]}
    print(json.dumps(out, ensure_ascii=False))
except Exception as e:
    print(json.dumps({"error": str(e)})); sys.exit(1)
