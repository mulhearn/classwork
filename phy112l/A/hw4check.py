"""hw4check: checker for PHY 112L HW 4 (Ising Model).

Put this file in the same folder as your notebook (if you work on a cloud
server, upload it next to your notebook there).  Do not modify it.

In your notebook:

    # Setup
    import numpy as np
    import matplotlib.pyplot as plt
    import hw4check

    hw4check.report("P1 e", e)     # report each result once
    hw4check.figure("P3 m")        # right after making the plot, instead of plt.show()

    import hw4check; hw4check.run()    # in the last cell

Then use Kernel -> Restart & Run All, and check that the last cell says
"ready to submit".
"""

from __future__ import print_function

import base64
import inspect
import io
import re
import signal
import sys

import numpy as np

VERSION = "1.0"

# Results to report, in problem order.  Scalars unless listed in ARRAYS.
RESULTS = ["P1 e", "P1 m", "P2 m", "P3 T", "P3 m", "P3 e"]
ARRAYS = ["P3 T", "P3 m", "P3 e"]
ARRAY_LENGTHS = {"P3 T": 17, "P3 m": 17, "P3 e": 17}
FIGURES = ["P3 m", "P3 e"]

# Expected values.  P2 m, P3 m and P3 e are random:  their limits cover the spread of correct solutions over random
# seeds with the assignment's procedure (tolerance_study.py).
P3_TS = [1.0 + 0.25 * i for i in range(17)]
EXPECTED = {"P1 e": -2.0, "P1 m": -1.0, "P3 T": P3_TS}
EXACT_TOL = 1e-6
P2_MIN = 0.9                    # |m| after 1000 sweeps at T = 1 (study:  0.98 or 1)
P3_LIMITS = [(0.95, 1.0), (0.95, 1.0), (0.85, 1.0), (0.7, 1.0), (0.4, 1.0), (0.05, 1.0), (0.05, 0.95),
             (0.05, 0.85), (0.05, 0.7), (0.05, 0.6), (0.05, 0.5), (0.05, 0.45), (0.05, 0.4), (0.05, 0.35),
             (0.05, 0.35), (0.05, 0.35), (0.05, 0.3)]     # average |m| at each T of P3 T
P3E_LIMITS = [(-2.0, -1.95), (-2.0, -1.9), (-2.0, -1.8), (-2.0, -1.55), (-2.0, -1.3), (-1.95, -0.75),
              (-1.8, -0.65), (-1.5, -0.6), (-1.25, -0.5), (-1.1, -0.45), (-1.0, -0.4), (-0.9, -0.4),
              (-0.85, -0.35), (-0.8, -0.3), (-0.75, -0.3), (-0.75, -0.25), (-0.7, -0.2)]   # average e at each T

# Test values from "Required Functions", and a few of our own.
_UP = np.ones((4, 4))
_STRIPES = np.vstack([np.ones((2, 4)), -np.ones((2, 4))])
_BOARD = np.array([[(-1.0) ** (i + j) for j in range(4)] for i in range(4)])
_ONE_DOWN = np.ones((3, 3))
_ONE_DOWN[1, 2] = -1
ENERGY_TESTS = [  # (lattice, J), expected e, what it tests
    ((_UP, 1.0), -2.0, "all +1 (the first test value in \"Required Functions\", -2):  count each pair once"),
    ((_STRIPES, 1.0), -1.0, "stripes (the second test value, -1):  periodic boundaries"),
    ((_BOARD, 1.0), 2.0, "a checkerboard (the third test value, 2)"),
    ((_UP, 2.0), -4.0, "all +1 with J = 2 (-4):  the energy is proportional to J"),
]
MAGNETIZATION_TESTS = [  # lattice, expected m, what it tests
    (_UP, 1.0, "all +1 (the first test value in \"Required Functions\", 1)"),
    (_STRIPES, 0.0, "stripes (the second test value, 0)"),
    (-_UP, -1.0, "all -1 (-1):  m keeps its sign"),
    (_ONE_DOWN, 7.0 / 9.0, "a 3 x 3 lattice with one spin -1 (7/9):  per spin"),
]
FLIP_HOT = (-0.1, 0.4)      # m of 20 x 20 +1 spins after one sweep at T = 1e6:  0.135 (each flip accepted)

# Required functions and their keyword-only arguments (HW 1, Section "Keyword-Only Arguments").
REQUIRED_PARAMS = {"random_lattice": ["L"], "constant_lattice": ["s", "L"], "avg_energy": ["lattice", "J"],
                   "avg_magnetization": ["lattice"], "metropolis_flip": ["lattice", "T", "nsweep", "J"]}
FUNCTIONS = ["random_lattice", "constant_lattice", "avg_energy", "avg_magnetization", "metropolis_flip"]

TIME_LIMIT = 30      # seconds per function test

CELL_LABEL = re.compile(r"^#\s*(Setup|Problem\s+[1-3])\b")

# What was reported, in call order: (kind, name, value, execution count)
_log = []

# ---------------------------------------------------------------- helpers

def _ipython():
    try:
        return get_ipython()  # noqa: F821 (defined inside IPython/Jupyter)
    except NameError:
        return None


def _exec_count():
    ip = _ipython()
    if ip is None:
        return None
    try:
        return int(ip.execution_count)
    except Exception:
        return None


def _display(data, metadata, text):
    """Show a raw output bundle with hw4check metadata (prints text outside Jupyter)."""
    try:
        from IPython.display import display
    except ImportError:
        print(text)
        return
    if _ipython() is None:
        print(text)
        return
    display(data, raw=True, metadata=metadata)


def _fmt(x):
    return "%.6g" % x


def _fmt_args(args):
    return ", ".join("%.4g" % a for a in args)


def _fmt_value(value):
    if isinstance(value, list):
        return "[" + ", ".join(_fmt(v) for v in value) + "]"
    return _fmt(value)


class _Timeout(Exception):
    pass


def _call_with_limit(func, args):
    """Call func(*args), giving up after TIME_LIMIT seconds where the OS allows it."""
    use_alarm = hasattr(signal, "SIGALRM")
    if use_alarm:
        def _handler(signum, frame):
            raise _Timeout()
        try:
            old = signal.signal(signal.SIGALRM, _handler)
            signal.alarm(TIME_LIMIT)
        except ValueError:  # not in the main thread
            use_alarm = False
    try:
        return func(*args)
    finally:
        if use_alarm:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old)


def _describe_error(e):
    if isinstance(e, _Timeout):
        return "did not finish within %d seconds (endless loop?)" % TIME_LIMIT
    return "raised %s: %s" % (type(e).__name__, e)


# ---------------------------------------------------------------- student API

def report(name, value):
    """Report a result, e.g. hw4check.report("P1 e", e).  Call once per result."""
    name = str(name)
    try:
        if name in ARRAYS:
            v = [float(x) for x in np.asarray(value, dtype=float).ravel()]
        else:
            v = float(np.asarray(value, dtype=float).reshape(-1)[0]) \
                if np.size(value) == 1 else None
            if v is None:
                raise ValueError("expected a single number, got %d values" % np.size(value))
    except Exception as e:
        print("hw4check: could not use the value reported as %r (%s)" % (name, e))
        _log.append(("bad", name, repr(value)[:200], _exec_count()))
        return
    if name not in RESULTS:
        print("hw4check: %r is not one of the results to report: %s"
              % (name, ", ".join(RESULTS)))
    print("RESULT %s = %s" % (name, _fmt_value(v)))
    _log.append(("result", name, v, _exec_count()))


def figure(name):
    """Register the current plot, e.g. hw4check.figure("P3 m").  Use instead of plt.show()."""
    import matplotlib.pyplot as plt
    name = str(name)
    fig = plt.gcf()
    empty = len(fig.get_axes()) == 0
    if name not in FIGURES:
        print("hw4check: %r is not one of the required plots: %s"
              % (name, ", ".join(FIGURES)))
    if empty:
        print("hw4check: plot %r is empty.  Call hw4check.figure right after making the plot, "
              "instead of plt.show()." % name)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    png = base64.b64encode(buf.getvalue()).decode("ascii")
    _display({"image/png": png, "text/plain": "<hw4check figure %s>" % name},
             {"hw4check": {"figure": name}},
             "hw4check: figure %s registered (not displayed outside Jupyter)" % name)
    _log.append(("figure", name, empty, _exec_count()))


# ---------------------------------------------------------------- function checks

def _signature(fname):
    return "%s(*, %s)" % (fname, ", ".join(REQUIRED_PARAMS[fname]))


def _missing(ns, fname, todo):
    if callable(ns.get(fname)):
        return False
    todo.append("Define the function %s as given in the text (see \"Required Functions\")." % _signature(fname))
    return True


def _keyword_only(ns, fname, todo):
    """A caller that passes the required arguments by name, in the assignment's order, or None (with a to-do)
    if the function does not take exactly those keyword-only arguments."""
    f = ns[fname]
    names = REQUIRED_PARAMS[fname]
    try:
        params = inspect.signature(f).parameters
    except (TypeError, ValueError):
        params = {}
    kwonly = [n for n, p in params.items() if p.kind == inspect.Parameter.KEYWORD_ONLY]
    if all(n in kwonly for n in names):
        return lambda *values: f(**dict(zip(names, values)))
    if kwonly:
        todo.append("%s has keyword-only arguments, but not the required names:  define it as def %s."
                    % (fname, _signature(fname)))
    else:
        todo.append("%s takes positional arguments:  define it with keyword-only arguments, "
                    "def %s (HW 1, Section \"Keyword-Only Arguments\" and Appendix)." % (fname, _signature(fname)))
    return None


def _call_unchanged(f, args):
    """Call f on copies of args;  return (output, True if any array argument was changed)."""
    copies = [np.array(a, dtype=float) if isinstance(a, (list, np.ndarray)) else a for a in args]
    before = [c.copy() if isinstance(c, np.ndarray) else None for c in copies]
    out = _call_with_limit(f, copies)
    changed = any(b is not None and not np.array_equal(b, c) for b, c in zip(before, copies))
    return out, changed


def _in_place(fname, todo):
    todo.append("%s changed the lattice passed to it:  every required function returns its results instead "
                "(\"Required Functions\"), e.g. start with lattice = lattice.copy()." % fname)


def _lattice(out, shape):
    """out as a float array of the given shape, or raise ValueError."""
    a = np.asarray(out, dtype=float)
    if a.shape != shape:
        raise ValueError("returned shape %s, expected %s" % (a.shape, shape))
    return a


def _check_random_lattice(ns, todo):
    if _missing(ns, "random_lattice", todo):
        return {"present": False}
    f = _keyword_only(ns, "random_lattice", todo)
    if f is None:
        return {"present": True, "passed": False, "signature": "positional"}
    problems = []
    try:
        for L in (10, 50):
            a = _lattice(_call_with_limit(f, (L,)), (L, L))
            if not np.all(np.abs(a) == 1):
                problems.append("random_lattice(L=%d) has values other than +1 and -1" % L)
            elif L == 50 and abs(a.mean()) > 0.2:
                problems.append("random_lattice(L=50) has m = %.3g;  +1 and -1 should be equally likely"
                                % a.mean())
    except Exception as e:
        problems.append("random_lattice(L=...) %s" % _describe_error(e))
    if problems:
        todo.append("%s." % problems[0])
    return {"present": True, "passed": not problems, "signature": "keyword-only"}


def _check_constant_lattice(ns, todo):
    if _missing(ns, "constant_lattice", todo):
        return {"present": False}
    f = _keyword_only(ns, "constant_lattice", todo)
    if f is None:
        return {"present": True, "passed": False, "signature": "positional"}
    problems = []
    for s, L in ((1, 4), (-1, 3)):
        try:
            a = _lattice(_call_with_limit(f, (s, L)), (L, L))
            if not np.all(a == s):
                problems.append("constant_lattice(s=%d, L=%d) should have every value %d" % (s, L, s))
        except Exception as e:
            problems.append("constant_lattice(s=%d, L=%d) %s" % (s, L, _describe_error(e)))
    if problems:
        todo.append("%s." % problems[0])
    return {"present": True, "passed": not problems, "signature": "keyword-only"}


def _check_values(ns, todo, fname, tests, call):
    """Tests of avg_energy or avg_magnetization:  tests = [(args, expected, what)]."""
    if _missing(ns, fname, todo):
        return {"present": False}
    f = _keyword_only(ns, fname, todo)
    if f is None:
        return {"present": True, "passed": 0, "total": len(tests), "signature": "positional"}
    failed, changed = [], False
    for args, expected, what in tests:
        try:
            out, ch = _call_unchanged(f, args)
            changed = changed or ch
            got = np.asarray(out, dtype=float).ravel()
            if not (got.shape == (1,) and abs(got[0] - expected) <= EXACT_TOL):
                failed.append("%s:  got %s, expected %.4g" % (what, np.round(got, 4), expected))
        except Exception as e:
            failed.append("%s:  %s" % (what, _describe_error(e)))
            if isinstance(e, _Timeout):
                break
    if failed:
        todo.append("%s fails %d of %d tests, e.g. %s" % (call, len(failed), len(tests), failed[0]))
    if changed:
        _in_place(fname, todo)
    return {"present": True, "passed": len(tests) - len(failed), "total": len(tests),
            "signature": "keyword-only"}


def _check_avg_energy(ns, todo):
    return _check_values(ns, todo, "avg_energy", ENERGY_TESTS, "avg_energy(lattice=..., J=...)")


def _check_avg_magnetization(ns, todo):
    return _check_values(ns, todo, "avg_magnetization", [((a,), m, w) for a, m, w in MAGNETIZATION_TESTS],
                         "avg_magnetization(lattice=...)")


def _check_metropolis_flip(ns, todo):
    if _missing(ns, "metropolis_flip", todo):
        return {"present": False}
    f = _keyword_only(ns, "metropolis_flip", todo)
    if f is None:
        return {"present": True, "passed": 0, "total": 3, "signature": "positional"}
    one = np.ones((10, 10))
    one[3, 4] = -1
    tests = [  # args, test of the returned lattice, call, what it should do
        ((one, 0.01, 20, 1.0), lambda a: np.all(a == 1), "metropolis_flip(lattice=..., T=0.01, nsweep=20, J=1)",
         "one spin flipped in a lattice of +1 spins should flip back at a low temperature (the test value "
         "in \"Required Functions\")"),
        ((np.ones((20, 20)), 1e6, 1, 1.0), lambda a: FLIP_HOT[0] <= a.mean() <= FLIP_HOT[1],
         "metropolis_flip(lattice=..., T=1e6, nsweep=1, J=1)",
         "at a very high temperature every proposed flip is accepted;  one sweep of 400 attempts at random sites "
         "leaves m near 0.14 (each site picked at random, not each site in turn)"),
        ((np.ones((10, 10)), 0.01, 1, -1.0), lambda a: a.mean() < 0.9,
         "metropolis_flip(lattice=..., T=0.01, nsweep=1, J=-1)",
         "with J = -1, flipping a spin among aligned neighbors lowers the energy:  the flips must use J"),
    ]
    failed, changed = [], False
    for args, ok, call, what in tests:
        try:
            out, ch = _call_unchanged(f, args)
            changed = changed or ch
            if not ok(_lattice(out, args[0].shape)):
                failed.append("%s:  %s" % (call, what))
        except Exception as e:
            failed.append("%s %s" % (call, _describe_error(e)))
            if isinstance(e, _Timeout):
                break
    if failed:
        todo.append("metropolis_flip fails %d of %d tests, e.g. %s." % (len(failed), len(tests), failed[0]))
    if changed:
        _in_place("metropolis_flip", todo)
    return {"present": True, "passed": len(tests) - len(failed), "total": len(tests),
            "signature": "keyword-only"}


# ---------------------------------------------------------------- results

def _latest_results():
    latest, counts = {}, {}
    for kind, name, value, n in _log:
        if kind == "result":
            latest[name] = (value, n)
            counts[name] = counts.get(name, 0) + 1
    return latest, counts


HINTS = {
    "P1 e": "Problem 1: every pair of neighbors in a lattice of -1 spins is aligned, so e = -2J = -2 (two bonds per "
            "spin).",
    "P1 m": "Problem 1: the magnetization per spin of a lattice of -1 spins is -1.",
    "P2 m": "Problem 2: after 1000 sweeps at T = 1, the lattice should be (nearly) all +1 or all -1, |m| near 1.",
    "P3 T": "Problem 3: the 17 temperatures 1.0, 1.25, ..., 5.0.",
    "P3 m": "Problem 3: average |m| over the 40 measurement sweeps, after 1000 sweeps from a new random lattice at "
            "each T:  near 1 at low T, falling through the transition near T = 2.3, about 0.1-0.2 at T = 5.",
    "P3 e": "Problem 3: average e over the 40 measurement sweeps, after 1000 sweeps from a new random lattice at "
            "each T:  near -2 at low T, rising fastest through the transition near T = 2.3, about -0.4 at T = 5.",
}


def _judge(name, value, latest):
    """Return (verdict, hint) for one result; verdict is 'correct', 'off' or 'note'."""
    hint = HINTS.get(name, "")
    if name == "P2 m":
        return ("correct", "") if abs(value) >= P2_MIN else ("off", hint)
    if name == "P3 T":
        ok = all(abs(v - e) <= EXACT_TOL for v, e in zip(value, EXPECTED[name]))
        return ("correct", "") if ok else ("off", hint)
    if name == "P3 m":
        off = ["%.3g at T = %.3g" % (v, T) for v, T, (lo, hi) in zip(value, P3_TS, P3_LIMITS)
               if not lo <= v <= hi + EXACT_TOL]
        return ("correct", "") if not off else ("off", "%s  Outside:  %s." % (hint, ", ".join(off)))
    if name == "P3 e":
        off = ["%.3g at T = %.3g" % (v, T) for v, T, (lo, hi) in zip(value, P3_TS, P3E_LIMITS)
               if not lo - EXACT_TOL <= v <= hi + EXACT_TOL]
        return ("correct", "") if not off else ("off", "%s  Outside:  %s." % (hint, ", ".join(off)))
    if abs(value - EXPECTED[name]) <= EXACT_TOL:
        return "correct", ""
    return "off", hint


def _check_results(todo, notes):
    latest, counts = _latest_results()
    table = {}
    for name in RESULTS:
        if name not in latest:
            todo.append("Report %s with hw4check.report(\"%s\", ...)." % (name, name))
            continue
        value, n = latest[name]
        if counts[name] > 1:
            todo.append("%s was reported %d times; report each result once, "
                        "then use Kernel -> Restart & Run All." % (name, counts[name]))
        if name in ARRAY_LENGTHS and len(value) != ARRAY_LENGTHS[name]:
            todo.append("%s should have %d values; got %d." % (name, ARRAY_LENGTHS[name], len(value)))
            verdict, hint = "off", ""
        else:
            verdict, hint = _judge(name, value, latest)
            if verdict == "off":
                todo.append("%s = %s is not within the expected precision. %s" % (name, _fmt_value(value), hint))
        table[name] = {"value": value, "verdict": verdict, "count": counts[name], "exec_count": n}
    bad = [name for kind, name, value, n in _log if kind == "bad"]
    for name in sorted(set(bad)):
        todo.append("The value reported as %r could not be used (see the message where you reported it)." % name)
    order = [latest[name][1] for name in RESULTS if name in latest]
    if None not in order and order != sorted(order):
        notes.append("Results were reported out of problem order; "
                     "keep your cells in order and use Kernel -> Restart & Run All.")
    return table


def _check_figures(todo):
    registered = {}
    for kind, name, empty, n in _log:
        if kind == "figure":
            registered.setdefault(name, []).append(empty)
    for name in FIGURES:
        if name not in registered:
            todo.append("Register your plot %s with hw4check.figure(\"%s\")." % (name, name))
        elif len(registered[name]) > 1:
            todo.append("Plot %s was registered %d times; register each plot once, "
                        "then use Kernel -> Restart & Run All." % (name, len(registered[name])))
        elif registered[name][-1]:
            todo.append("Plot %s is empty: call hw4check.figure(\"%s\") right after making the plot, "
                        "instead of plt.show()." % (name, name))
    return sorted(registered)


def _check_session(todo, notes):
    """Look for signs that the notebook was not run cleanly from top to bottom."""
    info = {}
    if getattr(sys, "last_traceback", None) is not None:
        todo.append("A cell raised an error in this session.  Fix it, "
                    "then use Kernel -> Restart & Run All.")
        info["error"] = True
    ip = _ipython()
    if ip is None:
        return info
    try:
        cells = [c for c in ip.history_manager.input_hist_raw[1:]]
    except Exception:
        return info
    info["cells_run"] = len(cells)
    seen, repeats, unlabeled = set(), 0, []
    for src in cells:
        s = src.strip()
        if not s:
            continue
        if s in seen:
            repeats += 1
        seen.add(s)
        if "hw4check.run" in s:
            continue
        first = s.splitlines()[0].strip()
        if not CELL_LABEL.match(first):
            unlabeled.append(first[:40])
    info["repeated_cells"] = repeats
    info["unlabeled_cells"] = len(unlabeled)
    if repeats:
        notes.append("%d cell(s) were run more than once in this session.  Before submitting, "
                     "use Kernel -> Restart & Run All." % repeats)
    if unlabeled:
        todo.append("%d code cell(s) do not start with \"# Setup\" or \"# Problem N\", e.g. %r."
                    % (len(unlabeled), unlabeled[0]))
    return info


def run():
    """Check the notebook.  Call in the last cell: import hw4check; hw4check.run()"""
    ns = _namespace()
    todo, notes = [], []
    checks = {"random_lattice": _check_random_lattice, "constant_lattice": _check_constant_lattice,
              "avg_energy": _check_avg_energy, "avg_magnetization": _check_avg_magnetization,
              "metropolis_flip": _check_metropolis_flip}
    functions = {fname: checks[fname](ns, todo) for fname in FUNCTIONS}
    results = _check_results(todo, notes)
    figures = _check_figures(todo)
    session = _check_session(todo, notes)
    ready = not todo

    lines = ["hw4check %s" % VERSION, "", "Functions:"]
    for fname in FUNCTIONS:
        r = functions[fname]
        if not r["present"]:
            lines.append("  %-18s missing" % fname)
        elif r.get("signature") == "positional":
            lines.append("  %-18s positional arguments: not tested (see To do)" % fname)
        elif "total" in r:
            lines.append("  %-18s %d of %d tests passed" % (fname, r["passed"], r["total"]))
        else:
            lines.append("  %-18s %s" % (fname, "test passed" if r["passed"] else "test FAILED"))
    lines.append("")
    lines.append("Results:")
    for name in RESULTS:
        if name not in results:
            lines.append("  %-6s missing" % name)
            continue
        r = results[name]
        mark = {"correct": "correct", "off": "NOT within expected precision", "note": ""}[r["verdict"]]
        value = r["value"]
        shown = ("%d values" % len(value)) if isinstance(value, list) else _fmt(value)
        lines.append("  %-6s = %-12s %s" % (name, shown, mark))
    lines.append("")
    lines.append("Plots: " + (", ".join(figures) if figures else "none registered"))
    if notes:
        lines.append("")
        lines.append("Notes:")
        lines.extend("  - " + n for n in notes)
    lines.append("")
    if ready:
        lines.append("READY TO SUBMIT (if you used Kernel -> Restart & Run All).")
    else:
        lines.append("NOT READY. To do:")
        lines.extend("  - " + t for t in todo)
        lines.append("")
        lines.append("If you cannot fix these, explain why in a text (markdown) cell at the end "
                     "of your notebook, then submit.")
    text = "\n".join(lines)

    summary = {
        "version": VERSION,
        "ready": ready,
        "todo": todo,
        "notes": notes,
        "functions": functions,
        "results": results,
        "figures": figures,
        "session": session,
        "log": [[kind, name, value, n] for kind, name, value, n in _log],
    }
    _display({"text/plain": text}, {"hw4check": {"summary": summary}}, text)


def _namespace():
    ip = _ipython()
    if ip is not None:
        return ip.user_ns
    return vars(sys.modules["__main__"])
