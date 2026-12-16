"""Compile an Agent-selected field/action list into a blank plan without inventing evidence."""
import argparse
import json
from pathlib import Path
from task_plan import OPS
from contract import extract_contract


def template(case, bindings, required=(), require_layout=False):
    tasks = []
    ids=set()
    for binding in bindings:
        field, sep, action = binding.partition("=")
        if not sep or action not in OPS or not field.strip() or field in ids:
            raise ValueError("每项须为唯一字段名=有效动作，收到 "+binding)
        ids.add(field)
        task=dict(id=field,op=action,source="task.md",quote=None)
        for key in sorted(OPS[action]):
            task[key]=None
        if action=="review":
            task["citations"]=[dict(path=None,line="auto",text=None)]
        tasks.append(task)
    if not tasks:
        raise ValueError("先阅读任务，选择字段和动作")
    missing = sorted(set(required) - ids)
    if missing:
        raise ValueError("缺少任务字段 " + ", ".join(missing))
    count = sum(t["op"] == "layout" for t in tasks)
    if count > 1 or (require_layout and not count):
        raise ValueError("目录规则 layout 数量不符，当前为 " + str(count))
    return dict(case_id=case.get("case_id") or case.get("id") or case.get("task_id") or "unknown-case",tasks=tasks)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--case",default="/input/case.json")
    p.add_argument("bindings",nargs="*")
    p.add_argument("--require-id", action="append", default=[], help="必须规划的任务字段，可重复")
    p.add_argument("--require-layout", action="store_true", help="检查是否规划了一套目录规则")
    args=p.parse_intermixed_args()
    case=json.loads(Path(args.case).read_text(encoding="utf-8-sig"))
    if not (args.bindings or args.require_id or args.require_layout):
        print(json.dumps(dict(contract=extract_contract(case),ops=sorted(OPS)),ensure_ascii=False,indent=2))
    else:
        try:
            print(json.dumps(template(case,args.bindings,args.require_id,args.require_layout),ensure_ascii=False,indent=2))
        except ValueError as e:
            p.error(str(e))
