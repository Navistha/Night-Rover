"""python -m workers.sandbox --target targets/x.yaml --work .np-work --job ID [--import module ...]

Prepares a clean worktree for the job, then imports each module from it and prints JSON.
"""
import argparse
import importlib
import json

from workers.sandbox import activate, prepare


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m workers.sandbox")
    ap.add_argument("--target", required=True, help="target yaml, e.g. targets/quant-assistant.yaml")
    ap.add_argument("--work", required=True, help="work dir for the clone, worktrees and stubs")
    ap.add_argument("--job", required=True, help="job id; one worktree per job")
    ap.add_argument("--import", dest="imports", action="append", default=[], help="module to import from the worktree")
    args = ap.parse_args()

    wt, stubs = prepare(args.target, args.work, args.job)
    activate(wt, stubs)
    imported = {}
    for name in args.imports:
        module = importlib.import_module(name)
        imported[name] = sorted(n for n in vars(module) if not n.startswith("_"))
    print(json.dumps({"worktree": str(wt), "stubs": str(stubs), "imported": imported}, indent=2))


if __name__ == "__main__":
    main()
