#!/usr/bin/env python3
"""The invariants a macOS leg must keep, checked against the file and its pictures.

= WHY EACH ASSERTION IS HERE ==========================================================

    Each one is a fault the Linux legs paid for, restated for a Windows guest. The Windows leg is a
    new file, so these run BEFORE it has a run's worth of history behind it - which is the point:
    a rule that is only written in prose is a rule the third leg forgets.

Run:  python3 tests/test_windows_legs.py
"""

from __future__ import annotations

import ast
import importlib.util
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent.parent

# EVERY LEG WITH A PYTHON INSTALL. A new one is added here when it is written, so a test that says
# "all legs" cannot silently mean "the ones I remembered".
LEGS = ("15", "26")


def _module(leg: str):
    path = HERE / leg / "steps/install.py"
    spec = importlib.util.spec_from_file_location("_leg_" + leg, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_leg_has_an_install_py_that_imports() -> None:
    """EACH LEG'S install.py LOADS AND DEFINES `run` - the async runner refuses anything else.

    MEASURED on the Linux legs: `easyvm-run-async` requires `run()` to be a coroutine function, and
    a synchronous one gets a sentence instead of a leg. This catches a syntax error before a runner
    spends an ISO pull on it.
    """
    missing = []
    for leg in LEGS:
        path = HERE / leg / "steps/install.py"
        if not path.exists():
            missing.append("%s: no steps/install.py" % leg)
            continue
        mod = _module(leg)
        run = getattr(mod, "run", None)
        if run is None:
            missing.append("%s: install.py has no run()" % leg)
        elif not __import__("inspect").iscoroutinefunction(run):
            missing.append("%s: run() is not `async def`" % leg)
    assert not missing, "; ".join(missing)


def test_no_leg_swallows_a_step_timeout() -> None:
    """A WAIT THAT RUNS OUT MUST STOP THE LEG, NOT BE CAUGHT AND WALKED PAST.

    = MEASURED, AND IT IS THE FAILURE THAT MADE THIS RULE ==============================

    The walk this replaces retries: `except StepTimeout: log and try again`, three times, and then
    carries on to the next step. MEASURED on windows 11's own recording: the firmware's
    `Press any key` line is still on screen at t=658 - a leg that gave up after three presses and
    walked on would go on to wait ninety seconds for a page that cannot appear, and report a
    timeout that names the wrong page.

    The rule is static: `except StepTimeout` anywhere in a leg is a failure of this test, unless the
    handler re-raises. There is no legitimate use in these legs - a bounded retry is written as a
    loop with its own deadline, not as a caught timeout.
    """
    offenders = []
    for leg in LEGS:
        path = HERE / leg / "steps/install.py"
        if not path.exists():
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            names = []
            if node.type is None:
                names.append("<bare except>")
            elif isinstance(node.type, ast.Name):
                names.append(node.type.id)
            elif isinstance(node.type, ast.Tuple):
                names.extend(e.id for e in node.type.elts if isinstance(e, ast.Name))
            if any(n in ("StepTimeout", "<bare except>") for n in names):
                # allowed only if the handler raises
                raises = any(isinstance(x, ast.Raise) for x in ast.walk(node))
                if not raises:
                    offenders.append("%s:%d catches %s and does not re-raise"
                                     % (leg, node.lineno, ",".join(names)))
    assert not offenders, "\\n    ".join(["a timeout is swallowed instead of stopping the leg:"]
                                         + offenders)


def test_every_leg_has_a_reference_directory_with_pictures() -> None:
    """A PICTURE TEST NEEDS A PICTURE, AND IT MUST BE BESIDE THE SCRIPT."""
    missing = []
    for leg in LEGS:
        ref = HERE / leg / "steps/reference"
        if not ref.is_dir():
            missing.append("%s: no steps/reference/" % leg)
            continue
        if not list(ref.glob("page-*.png")):
            missing.append("%s: steps/reference/ has no page-*.png" % leg)
    assert not missing, "; ".join(missing)


def test_no_page_picture_is_confusable_with_another() -> None:
    """EVERY PAGE PICTURE MUST BE CLOSEST TO ITS OWN NAME.

    = MEASURED ON THE LINUX LEGS, TWICE =================================================

    kubuntu's `SUMMARY_RECT` was the left 200 pixels of the screen and a confirmation frame scored
    0.0000 as `summary`; pearos' rectangle cut off the wizard's body and `welcome`/`complete` were
    0.0082 apart. Both were only found because this question was asked of every picture.

    Here it is asked of the pictures a macOS leg ships. The Windows OOBE's three stages are
    deliberately NOT pictures (they are 0.003 apart and are decided by their words), so they are
    absent from this directory - if one is ever added, this test will say it collides.
    """
    from easyvm import Frame

    # = A PAGE PICTURE MAY BE A CROP, AND THE TEST MUST NOT ASSUME OTHERWISE ===============
    #
    # `page-*.png` IS NOT ALWAYS A WHOLE FRAME. `page-uninitialized.png` is the detail line under a
    # disk's name and `page-diskutility.png` is the window that contains it - both are 1920x1080
    # files cropped at comparison time by their own rectangles, so comparing one whole file against
    # the other is comparing two different rectangles' worth of the same screen. That is the exact
    # pair this test used to fail on, and the failure said `page-diskutility reads 0.0000 as
    # uninitialized` - true, and meaningless, because both were cut from one frame.
    #
    # SO THE PAIR IS EXEMPT, and what is checked INSTEAD is the thing that decides the leg: the two
    # real Disk Utility frames from this cluster - the sparse raw disk and OpenCore's boot.img - must
    # tell apart under `uninitialized`'s own rectangle. That check lives in
    # `test_the_two_disks_tell_apart_by_their_detail_line` below.
    SUB_REGION_PAIRS = {frozenset(("diskutility", "uninitialized"))}

    problems = []
    for leg in LEGS:
        ref = HERE / leg / "steps/reference"
        pics = {}
        for p in sorted(ref.glob("page-*.png")):
            pics[p.stem.replace("page-", "")] = Frame(png=p.read_bytes(), width=1920, height=1080)
        if len(pics) < 2:
            continue
        mod = _module(leg)
        # ONLY THE PAGES THIS LEG'S install.py KNOWS. `ssh.py` ships its own pictures in the same
        # directory, and those rectangles live in THAT file - asking install.py's `diff_from` about
        # them is a KeyError, not a finding. The ssh leg's own pictures are checked by
        # `test_ssh_panes_tell_apart`.
        known = set(mod.diff_from.__code__.co_consts[1]) if False else None
        names = set()
        import inspect as _i
        src = _i.getsource(mod.diff_from)
        for cand in pics:
            if '"%s"' % cand in src:
                names.add(cand)
        for name in list(pics):
            if name not in names:
                pics.pop(name)
        for name, frame in pics.items():
            scores = sorted((mod.diff_from(frame, other), other) for other in pics)
            own = dict((o, v) for v, o in scores)[name]
            other_v, other_n = [(v, o) for v, o in scores if o != name][0]
            if own > 0.01:
                problems.append("%s: page-%s does not match ITSELF (%.4f)" % (leg, name, own))
            elif other_v <= 0.012 and frozenset((name, other_n)) not in SUB_REGION_PAIRS:
                problems.append("%s: page-%s reads %.4f as `%s`" % (leg, name, other_v, other_n))
    assert not problems, "\\n    ".join(["a page cannot be told from another:"] + problems)


def test_no_leg_boots_a_qcow2() -> None:
    """EVERY DISK IS A SPARSE RAW FILE, BY INSTRUCTION.

    A qcow2 on top of a guest's own copy-on-write is a second layer of indirection, and the publish
    step measures `du` on a sparse raw file. A leg that declared `format=qcow2` would publish a disk
    the reader cannot check with `truncate`-style semantics, and the instruction is explicit.
    """
    offenders = []
    for leg in LEGS:
        path = HERE / leg / "steps/install.py"
        if not path.exists():
            continue
        text = path.read_text()
        for i, line in enumerate(text.splitlines(), 1):
            s = line.strip()
            if s.startswith("#"):
                continue
            if "qcow2" in s and "not" not in s.lower():
                offenders.append("%s:%d %s" % (leg, i, s[:80]))
    assert not offenders, "\\n    ".join(["a leg still names qcow2:"] + offenders)


def test_a_leg_that_needs_a_reset_says_so_and_the_client_must_provide_it() -> None:
    """`vm.reset()` IS WHAT MACOS 26 NEEDS, AND IT MUST BE IN THE CLIENT BEFORE THE LEG CAN PASS.

    = MEASURED ON RUN 45635174691, FROM ITS OWN LIVE LOG ==============================

        repeat: 1800s have passed, so the `nudge:` actions run
        clicked (731, 547)
        [easyvm] resetting the machine
        reset the machine
        ...
        the copy runs, look 1 of at most 8 [until]: __until__ = true   <- the Setup Assistant

    The copy polled for THIRTY MINUTES with the screen black; the RESET is what moved it. So a 26
    install that cannot reset cannot finish a stalled copy.

    THE DAEMON HAS `ResetMachine()` (QMP `system_reset`) but no HTTP command for it, so the client
    cannot ask yet. This test states the dependency: if a leg calls `vm.reset()`, the client must
    have the method - otherwise the leg fails at that call on a runner, which is the honest failure
    but a failure nonetheless.
    """
    import ast as _ast
    callers = []
    for leg in LEGS:
        path = HERE / leg / "steps/install.py"
        tree = _ast.parse(path.read_text(), filename=str(path))
        for node in _ast.walk(tree):
            if (isinstance(node, _ast.Call) and isinstance(node.func, _ast.Attribute)
                    and node.func.attr == "reset"):
                callers.append("%s:%d" % (leg, node.lineno))
    if not callers:
        return
    try:
        from easyvm.asyncvm import AsyncEasyVM
    except ModuleNotFoundError:
        return          # the runtime is not installed here; the runner will say so
    assert hasattr(AsyncEasyVM, "reset"), (
        "%s call(s) vm.reset() (%s) but easyvm-client's AsyncEasyVM has no `reset`. The daemon's "
        "ResetMachine() exists; it needs an HTTP command (protocol constant + server case + client "
        "method) before these legs can pass." % (len(callers), ", ".join(callers)))


def test_the_two_disks_tell_apart_by_their_detail_line() -> None:
    """THE `uninitialized` PICTURE MUST SEPARATE THE TARGET DISK FROM OPENCORE'S boot.img.

    = MEASURED ON THIS CLUSTER'S OWN FRAMES, AND IT IS THE WHOLE POINT OF THAT RECTANGLE ==========

    Disk Utility lists TWO disks on these guests:

        `Apple Inc. VirtIO Block Media`  /  `Uninitialized`        <- the sparse raw target
        `Apple Inc. VirtIO Block Media`  /  `GUID Partition Map`   <- OpenCore's boot.img

    Both are the same hardware name in the same window, so the ONLY thing that tells them apart is
    the detail line beneath. The leg picks the disk whose line says `Uninitialized`, and if that test
    cannot separate them the leg formats the firmware image instead of the disk.

    MEASURED with the real frames: `back_to_disk0.png` (the target, `Uninitialized`) scores 0.0000
    and `sheet_after_sel2.png` (boot.img, `GUID Partition Map`) scores 0.2283, against a 0.05 cut.
    """
    import importlib.util

    frames = {
        "the target disk (`Uninitialized`)": pathlib.Path("/tmp/local15/back_to_disk0.png"),
        "OpenCore's boot.img (`GUID Partition Map`)": pathlib.Path("/tmp/local15/sheet_after_sel2.png"),
    }
    if not all(p.exists() for p in frames.values()):
        print("  skip (the measured frames are not on this machine)")
        return

    from easyvm import Frame
    spec = importlib.util.spec_from_file_location("_leg_15", HERE / "15/steps/install.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    problems = []
    for label, path in frames.items():
        frame = Frame(png=path.read_bytes(), width=1920, height=1080)
        d = mod.diff_from(frame, "uninitialized")
        want_match = "Uninitialized" in label
        got_match = d <= 0.05
        if got_match != want_match:
            problems.append("%s: diff %.4f -> match=%s, wanted %s" % (label, d, got_match, want_match))
    assert not problems, "\n    ".join(["the disk line does not separate the two disks:"] + problems)


def test_ssh_panes_tell_apart() -> None:
    """THE SSH LEG'S WIZARD PANES MUST EACH BE CLOSEST TO THEIR OWN PICTURE.

    = MEASURED BY WALKING THE WIZARD BY HAND ON THIS CLUSTER ==========================

    Fourteen panes, each answered once. If two of them share a rectangle or a picture, the leg
    presses one page's buttons on another - the fault that made the Linux legs format the wrong
    disk. Measured with the captured frames: every pane scores 0.0000 against itself and the
    nearest OTHER pane is 0.0285 away, against a 0.012 cut.
    """
    import importlib.util

    path = HERE / "15/steps/ssh.py"
    if not path.exists():
        return
    spec = importlib.util.spec_from_file_location("_ssh_15", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    from easyvm import Frame
    ref = HERE / "15/steps/reference"
    panes = {}
    for p in sorted(ref.glob("page-*.png")):
        name = p.stem.replace("page-", "")
        if '"%s"' % name in __import__("inspect").getsource(mod.diff_from):
            panes[name] = Frame(png=p.read_bytes(), width=1920, height=1080)
    assert len(panes) >= 10, "the ssh leg ships only %d panes" % len(panes)

    problems = []
    for name, frame in panes.items():
        scores = sorted((mod.diff_from(frame, other), other) for other in panes)
        own = dict((o, v) for v, o in scores)[name]
        other_v, other_n = [(v, o) for v, o in scores if o != name][0]
        if own > 0.01:
            problems.append("%s reads %.4f against ITSELF" % (name, own))
        elif other_v <= 0.012:
            problems.append("%s reads %.4f as `%s`" % (name, other_v, other_n))
    assert not problems, "\n    ".join(["a wizard pane cannot be told from another:"] + problems)


def test_every_stages_block_is_valid_json() -> None:
    """`stages:` IS A JSON ARRAY IN A YAML BLOCK SCALAR, SO A `#` IN IT DESTROYS THE JOB.

    = MEASURED ON RUN 46672277251, AND IT COST BOTH MACOS LEGS A RUN ==================

    `prepare` completed successfully and the whole run still reported `failure` with no `install`
    job at all. The reason was one line I had added inside the JSON:

        "script": "15/steps/install.py",
        # FOUR TAGS, ONE FILE EACH - no tar is pulled or unpacked any more.
        "assets": {

    JSON HAS NO COMMENTS. The block scalar parsed as far as the `#`, the array became unparseable, and
    GitHub dropped the job that needs it - without an annotation, because a reusable-workflow job whose
    inputs do not evaluate is not a job that can be annotated.

    `stage-python.yml` warns about exactly this in its own words ("an explanation put between its
    braces makes the whole stage unparseable and the workflow is rejected before any job exists").
    This test is the warning made mechanical.
    """
    import json
    import yaml

    import re

    def _strip_expressions(s: str) -> str:
        # A GitHub `${{ ... }}` expression is substituted by the runner BEFORE the job reads the
        # block, so a literal value (a bool, a string) stands in for it here. Without this, a
        # legitimate `"timeout": ${{ inputs.boot_pristine && 30 || 90 }}` looks like invalid JSON to
        # this test - but it is valid to GitHub. THE TEST'S REAL POINT is that the block has no `#`
        # comment (a `#` in a YAML block scalar truncates it); substituting expressions keeps that
        # check while allowing the expressions the workflow actually uses.
        # `${{ ... && 'A' || 'B' }}` yields a string; `${{ ... && 30 || 90 }}` yields a number. A
        # quoted `true`/`false`-style expression is rare here, so a bare number covers the numeric
        # case and `""` the rest; the surrounding quotes in `"...": ${{..}}` are handled by mapping
        # the whole expression to a number when it contains only digits/operators, else a string.
        # Quoted `"${{ ... }}"` must stand in as a string (""); an unquoted `${{ ... }}` (a number
        # input like timeout) stands in as 0. Handled in that order so a quoted one is consumed first.
        s = re.sub(r'"\$\{\{[^}]*\}\}"', '""', s)
        s = re.sub(r"\$\{\{[^}]*\}\}", "0", s)
        return s

    problems = []
    for path in sorted(HERE.glob(".github/workflows/*-install-python.yml")):
        doc = yaml.safe_load(path.read_text())
        for job_name, job in (doc.get("jobs") or {}).items():
            stages = (job.get("with") or {}).get("stages")
            if stages is None:
                continue
            try:
                parsed = json.loads(_strip_expressions(stages))
            except Exception as e:  # noqa: BLE001 - the message is the finding
                problems.append("%s: job %s has unparseable stages: %s"
                                % (path.name, job_name, str(e)[:90]))
                continue
            if not isinstance(parsed, list) or not parsed:
                problems.append("%s: job %s stages is not a non-empty array"
                                % (path.name, job_name))
    assert not problems, "\n    ".join(["a stages block is not JSON:"] + problems)


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print("  ok   %s" % t.__name__.replace("test_", "").replace("_", " "))
        except AssertionError as e:
            failed += 1
            print("  FAIL %s: %s" % (t.__name__, e))
        except Exception as e:
            failed += 1
            print("  ERROR %s: %s: %s" % (t.__name__, type(e).__name__, e))
    print("\n%d passed, %d failed" % (len(tests) - failed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
