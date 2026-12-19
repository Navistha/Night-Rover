"""Prover worker: attack one property with Hypothesis for one round (contracts/worker-io.schema.json).

The property's strategy and check run in a clean worktree of the target with heavy imports stubbed.
The Hypothesis example database lives in the work dir, so later rounds start from what earlier ones found.
"""
import _thread
import math
import multiprocessing
import os
import re
import threading
import time
import traceback
from pathlib import Path

from hypothesis import HealthCheck, event, given, settings
from hypothesis.database import DirectoryBasedExampleDatabase
from hypothesis.errors import HypothesisException

from workers.sandbox import activate, prepare


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", s)


def to_json(value):
    """A JSON value equal to `value` where JSON can hold it, else its repr string."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else repr(value)
    if isinstance(value, (list, tuple)):
        return [to_json(v) for v in value]
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        return {k: to_json(v) for k, v in value.items()}
    if hasattr(value, "tolist"):  # numpy scalars and arrays, pandas Series
        return to_json(value.tolist())
    return repr(value)


def load(prop: dict, target: str, work: Path) -> dict:
    """Prepare the sandbox and exec the property's code; returns its namespace."""
    wt, stubs = prepare(target, work, prop["id"])
    activate(wt, stubs)
    os.chdir(wt)
    ns: dict = {}
    exec(prop["strategy"], ns)
    exec(prop["check"], ns)
    return ns


def attack(job: dict, ns: dict, result: dict) -> None:
    """Run the Hypothesis search and fill status, counterexample and bins_hit in `result`."""
    prop, budget = job["property"], job["budget"]
    last: dict = {}

    def attempt(**inputs):
        result["examples_run"] += 1
        for b in prop["bins"]:
            try:
                hit = eval(b["predicate"], {**ns, **inputs})
            except Exception:
                hit = False
            if hit:
                result["bins_hit"][b["name"]] += 1
                event(b["name"])
        last["input"], last["repr"] = to_json(inputs), repr(inputs)
        ns["check"](**inputs)

    db = DirectoryBasedExampleDatabase(str(Path(job["work_dir"]) / "hypothesis-db" / safe_name(prop["id"])))
    test = settings(
        max_examples=budget["max_examples"],
        deadline=None,  # some checks have their own timeouts
        database=db,
        report_multiple_bugs=False,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
    )(given(**ns["strategies"])(attempt))

    timed_out = threading.Event()

    def stop():
        timed_out.set()
        _thread.interrupt_main()

    timer = threading.Timer(budget["timeout_s"], stop)
    timer.start()
    try:
        test()
        result["status"] = "HELD"
    except KeyboardInterrupt:
        if not timed_out.is_set():
            raise
        result["status"] = "INCONCLUSIVE"
        result["error"] = f"timed out after {budget['timeout_s']}s"
    except HypothesisException as e:  # Unsatisfiable, Flaky, FailedHealthCheck
        result["status"] = "INCONCLUSIVE"
        result["error"] = f"{type(e).__name__}: {e}"
    except Exception as e:
        result["status"] = "BROKEN"
        result["counterexample"] = {"input": last["input"], "error": f"{type(e).__name__}: {e}", "repr": last["repr"]}
    finally:
        timer.cancel()
        # A check interrupted mid-run can leave its child processes running; exit would wait on them forever.
        for child in multiprocessing.active_children():
            child.terminate()


def run_job(job: dict) -> dict:
    """Run one job and return its result; setup problems give status ERROR."""
    result = {
        "job_id": job["job_id"],
        "status": "ERROR",
        "examples_run": 0,
        "counterexample": None,
        "bins_hit": {b["name"]: 0 for b in job["property"]["bins"]},
        "duration_s": 0.0,
        "error": None,
    }
    start = time.monotonic()
    try:
        attack(job, load(job["property"], job["target"], Path(job["work_dir"])), result)
    except Exception:
        result["status"] = "ERROR"
        result["error"] = traceback.format_exc(limit=5)
    result["duration_s"] = round(time.monotonic() - start, 3)
    return result
