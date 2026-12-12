"""
Offline tests for stats_planner:  python -m plugins._tests_stats_planner

Reference values from G*Power / standard tables.
"""
from __future__ import annotations

from plugins import stats_planner as sp

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def main():
    check("z 0.975", abs(sp.norm_ppf(0.975) - 1.959964) < 1e-6)
    check("t 0.975, 10 dof", abs(sp.t_ppf(0.975, 10) - 2.228139) < 1e-5)
    check("n for d=0.5", sp.sample_size("two_sample", d=0.5)["n"] == 64)
    check("n for d=0.8", sp.sample_size("two_sample", d=0.8)["n"] == 26)
    check("n for r=0.3", sp.sample_size("correlation", r=0.3)["n"] in (84, 85))
    n = sp.sample_size("proportions", p1=0.5, p2=0.6)["n"]
    check("n for 50% vs 60%", 385 <= n <= 388, str(n))
    w = sp.ci_wilson(8, 10)
    check("Wilson 8/10", abs(w["lo"] - 0.490) < 0.001 and abs(w["hi"] - 0.943) < 0.001, str(w))
    b = sp.error_budget([("a", 3, False), ("b", 4, False)])
    check("error budget 3,4 -> 5", abs(b["combined"] - 5) < 1e-12 and b["dominant"] == "b"
          and abs(dict((r[0], r[2]) for r in b["rows"])["a"] - 0.36) < 1e-12)
    cases = [dict(action="sample_size", test="two-sample", effect="0.5"),
             dict(action="power", test="t", effect="0.5", n="30"),
             dict(action="ci", values="1,2,3,4,5"), dict(action="ci", successes="8", n="10"),
             dict(action="error_budget", sources="length=0.2, timing=1%", value="20"),
             dict(action="effect", effect="d=0.5")]
    for c in cases:
        out = sp.run(c)
        check(f"run {c['action']}", isinstance(out, str) and "hit an error" not in out and not out.startswith("Sir,"), out)
    check("power 47.8% at n=30 d=0.5", "47.8%" in sp.run(dict(action="power", effect="0.5", n="30")))
    check("unknown action is a sentence", sp.run({"action": "bogus"}).startswith("Sir,"))


if __name__ == "__main__":
    main()
    print(f"\n{'ALL PASSED' if not FAILS else str(len(FAILS)) + ' FAILED: ' + ', '.join(FAILS)}")
    raise SystemExit(1 if FAILS else 0)
