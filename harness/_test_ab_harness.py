# -*- coding: utf-8 -*-
"""TEST for the harness. Deterministic, not a single LLM call (0 tokens, ~1 s).

WHAT IT PROVES (every check catches a bug that ACTUALLY happened during our run of
2026-08-03):
 1. the envelope is identical for every model -- otherwise we measure prompts, not models;
 2. the persona and the memory really did load from the pack (non-empty, no placeholders);
 3. the memory made it into the envelope -- a "forgot the substrate" bug is invisible in
    the output;
 4. _exe() finds npm shims *.CMD -- this silently dropped 3 vendors out of 7 into
    FileNotFoundError, and it looked like "the vendor did not answer";
 5. an empty/short answer does NOT count as an answer;
 6. the working directory sits outside home -- otherwise Codex picks up the home AGENTS.md
    and the comparison stops being fair (WARN, not FAIL: fixed via env AB_WORKROOT);
 7. the internal header is stripped before judging -- otherwise the judge sees the model
    code and blindness is lost;
 8. the judge-verdict parser digests a ```json wrapper.

HOW TO RUN: python _test_ab_harness.py   (exit 0 = all green)
WHY THIS TEST MUST BE ABLE TO GO RED: every case probes one specific broken input rather
than only the happy path.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import ab_harness as H  # noqa: E402
import ab_judge as J  # noqa: E402
import persona as P  # noqa: E402
from tasks import TASKS  # noqa: E402

FAILS = []
WARNS = []


def check(name, cond, detail=""):
    print(f"  [{'OK ' if cond else 'FAIL'}] {name}{'' if cond else '  <- ' + detail}")
    if not cond:
        FAILS.append(name)


def warn(name, cond, detail=""):
    print(f"  [{'OK ' if cond else 'WARN'}] {name}{'' if cond else '  <- ' + detail}")
    if not cond:
        WARNS.append(name)


CFG = P.pack_config()

print("== 1. the envelope is identical for every model ==")
task = TASKS[0]
envelopes = {m["code"]: P.build_prompt(task["body"]) for m in H.MODELS}
check(f"all {len(H.MODELS)} envelopes are byte-identical", len(set(envelopes.values())) == 1,
      f"unique: {len(set(envelopes.values()))}")
check("envelopes of different tasks DIFFER",
      P.build_prompt(TASKS[0]["body"]) != P.build_prompt(TASKS[1]["body"]))

print("== 2. persona and memory loaded from the pack ==")
per = P.build_persona()
check("persona > 2 KB", len(per) > 2000, f"{len(per)}")
check("memory > 1 KB", len(P.RECALL_SUBSTRATE) > 1000, f"{len(P.RECALL_SUBSTRATE)}")
check("no unexpanded placeholders in the persona", "{{" not in per)
for token in CFG.get("persona_must_contain", []):
    check(f"persona contains '{token}'", token in per)
for token in CFG.get("memory_must_contain", []):
    check(f"memory contains '{token}'", token in P.RECALL_SUBSTRATE)

print("== 3. the memory is inside the envelope ==")
env = next(iter(envelopes.values()))
check("substrate inside the envelope", P.RECALL_SUBSTRATE[:60] in env)
check("task inside the envelope", task["body"][:40] in env)

print("== 4. CLI lookup (the npm *.CMD shim trap) ==")
try:
    p = H._exe("claude")
    check("claude found by full path", os.path.isabs(p), p)
except RuntimeError:
    warn("claude found (not in PATH -- the Claude rail is unavailable on this machine)", False)
try:
    H._exe("definitely-nonexistent-cli-xyz")
    check("a nonexistent CLI raises RuntimeError", False, "did not raise")
except RuntimeError:
    check("a nonexistent CLI raises RuntimeError", True)
except Exception as e:  # noqa: BLE001
    check("a nonexistent CLI raises RuntimeError specifically", False, repr(e))

print("== 5. an empty answer does not count as an answer ==")
src = (Path(__file__).parent / "ab_harness.py").read_text(encoding="utf-8")
m = re.search(r"len\(body\) < (\d+)", src)
check("the answer-length threshold is set", bool(m), "not found")
check("the threshold cuts agentic stubs (>=400)",
      bool(m) and int(m.group(1)) >= 400,
      f"threshold {m.group(1) if m else '?'} -- CLI stubs of ~130 chars would slip through")
check("rejected output is stored in _rejected instead of vanishing", "_rejected" in src)

print("== 6. the working directory sits outside home ==")
home = Path(os.path.expanduser("~")).resolve()
wr = H.WORKROOT.resolve()
warn("WORKROOT is inside the home directory (set AB_WORKROOT outside home)",
     home not in wr.parents and wr != home, f"{wr} vs {home}")
check("the harness flags a WORKROOT inside home",
      H.WORKROOT_INSIDE_HOME == (home in wr.parents or wr == home),
      f"flag={H.WORKROOT_INSIDE_HOME} {wr} vs {home}")
_saved_flag, _saved_argv = H.WORKROOT_INSIDE_HOME, sys.argv
try:
    H.WORKROOT_INSIDE_HOME = True
    sys.argv = ["ab_harness.py"]
    check("a real run refuses a WORKROOT inside home (exit 2)", H.main() == 2)
finally:
    H.WORKROOT_INSIDE_HOME, sys.argv = _saved_flag, _saved_argv
check("CODEX_HOME is isolated for Codex", "CODEX_HOME" in src)
check("the personal substrate is switched off for Claude",
      "CLAUDE_CODE_DISABLE_CLAUDE_MDS" in src)
check("the paid key is dropped (we run on subscription limits)",
      'env.pop("ANTHROPIC_API_KEY", None)' in src)
check("the temporary copy of the Codex credentials is removed at the end of the run",
      "shutil.rmtree(_CODEX_HOME_CACHE" in src,
      "the auth.json copy would outlive the run and stay on disk")

print("== 7. blindness of the judging ==")
dirty = "<!-- blind code: C | task: t1 | prompt_hash: abc | 12.3s -->\n\nanswer text"
clean = J.HDR.sub("", dirty).strip()
check("the internal header is stripped", clean == "answer text", repr(clean))
check("the model code did not leak into the judge's text", "blind code" not in clean)
jsrc = (Path(__file__).parent / "ab_judge.py").read_text(encoding="utf-8")
check("answer order is rotated between judges", "codes[k:] + codes[:k]" in jsrc)
check("the judges have different lenses", jsrc.count('"lens"') >= 3)

print("== 8. the judge-verdict parser ==")
check("json inside a ``` wrapper is parsed",
      J.parse_json('```json\n{"verdicts": [], "best": "A"}\n```')["best"] == "A")
check("json surrounded by chatter is parsed",
      J.parse_json('Here is my answer: {"best": "B"} hope that helps')["best"] == "B")
try:
    J.parse_json("no json at all")
    check("garbage raises an error instead of returning emptiness", False, "did not raise")
except Exception:
    check("garbage raises an error instead of returning emptiness", True)

print("== 9. the Ollama (local model) rail, with a faked _run (no model, 0 tokens) ==")
import tempfile  # noqa: E402

_calls = []


def _fake_run(cmd, stdin_text=None, cwd=None, env_extra=None):
    _calls.append({"cmd": list(cmd), "stdin": stdin_text, "cwd": cwd})
    return 0, "Warning: True color is off\n  the answer  \n", "stderr text"


_real_run, _real_exe = H._run, H._exe
H._run = _fake_run
H._exe = lambda name: "/fake/bin/" + name
try:
    with tempfile.TemporaryDirectory() as wd:
        try:
            rc, out, err = H.call_model({"vendor": "ollama", "model": "x"}, "PROMPT", wd)
        except ValueError as e:
            rc, out, err = None, None, None
            check("the ollama vendor is known", False, str(e))
finally:
    H._run, H._exe = _real_run, _real_exe
if len(_calls) == 2:
    check("the model is checked locally before it is run",
          _calls[0]["cmd"] == ["/fake/bin/ollama", "show", "x"], str(_calls[0]["cmd"]))
    c = _calls[1]
else:
    check("ollama rail makes a show call, then a run call", False, str(_calls))
    c = None
if c:
    check("the command launches the ollama CLI", c["cmd"][:2] == ["/fake/bin/ollama", "run"], str(c["cmd"]))
    check("the command contains the model name", "x" in c["cmd"], str(c["cmd"]))
    check("the prompt travels through stdin", c["stdin"] == "PROMPT", repr(c["stdin"]))
    check("the prompt is not in the arguments", "PROMPT" not in c["cmd"], str(c["cmd"]))
    check("the thinking trace is switched off", "--hidethinking" in c["cmd"], str(c["cmd"]))
    check("the returned text is cleaned", out == "the answer", repr(out))
    check("rc and stderr are passed through", (rc, err) == (0, "stderr text"), f"{rc!r} {err!r}")

# A model that is not pulled must fail the cell without `ollama run` (which would download it).
_calls.clear()


def _fake_run_missing(cmd, stdin_text=None, cwd=None, env_extra=None):
    _calls.append(list(cmd))
    return 1, "", "model 'x' not found"


H._run, H._exe = _fake_run_missing, (lambda name: "/fake/bin/" + name)
try:
    with tempfile.TemporaryDirectory() as wd:
        rc, out, err = H.call_model({"vendor": "ollama", "model": "x"}, "PROMPT", wd)
finally:
    H._run, H._exe = _real_run, _real_exe
check("a model that is not pulled is never run (no download)",
      not any(c[1:2] == ["run"] for c in _calls), str(_calls))
check("a missing model returns a non-zero rc", rc != 0, repr(rc))
check("the error tells the user to pull the model", "ollama pull x" in err, repr(err))
codes = [m["code"] for m in H.MODELS]
check("blind codes are unique", len(codes) == len(set(codes)), str(codes))
# The roster is user-editable (README), so these only constrain what we ship: any ollama
# entry must not reuse the letters of the original roster A-G.
check("ollama entries use new letters outside A-G",
      all(m["code"] not in "ABCDEFG" for m in H.MODELS if m["vendor"] == "ollama"))

print()
if WARNS:
    print(f"YELLOW: {len(WARNS)} warnings -> {', '.join(WARNS)}")
if FAILS:
    print(f"RED: {len(FAILS)} failed -> {', '.join(FAILS)}")
    sys.exit(1)
print("GREEN: all checks passed")
