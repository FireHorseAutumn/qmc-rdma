#!/usr/bin/env python3
"""Serial DMC correctness tests (QMC-1): population stability, energy
accuracy, multi-seed statistics, timestep behavior, and a deterministic
first-generation estimator oracle.

Builds dmc_serial.c into a temp dir and checks parsed RESULT lines and the
reported generation-zero estimate.
Bounds carry roughly 4x margin over the observed 2026-10-18 values
(spread +-0.001 across seeds, population within +-5% of target).

Usage: python3 test_dmc_serial.py
"""

import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parent / "dmc_serial.c"
EXACT = 0.5

failures = 0


def check(ok, name, detail):
    print(f"[{'pass' if ok else 'FAIL'}] {name}: {detail}")
    if not ok:
        global failures
        failures += 1


def run(binary, *args):
    out = subprocess.run(
        [binary, "--quiet", *args], capture_output=True, text=True, check=True
    ).stdout
    m = re.search(r"RESULT (.*)", out)
    kv = dict(kv.split("=") for kv in m.group(1).split())
    return {
        "E0": float(kv["E0"]),
        "pop_final": int(kv["pop_final"]),
        "pop_mean": float(kv["pop_mean"]),
        "target": int(kv["target"]),
    }


def rc_err(binary, *args):
    p = subprocess.run(
        [binary, "--quiet", *args], capture_output=True, text=True
    )
    return p.returncode, p.stderr


def estimator_gate(binary):
    """Independently replay generation zero and pin the estimator population."""
    mask = (1 << 64) - 1
    state = 1

    def uniform():
        nonlocal state
        state ^= (state << 13) & mask
        state ^= state >> 7
        state ^= (state << 17) & mask
        state &= mask
        return (state >> 11) * (1.0 / 9007199254740992.0)

    def gauss():
        u1 = max(uniform(), 1e-300)
        u2 = uniform()
        return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)

    alpha = 0.8
    tau = 0.01
    target = 8
    walkers = [gauss() for _ in range(target)]
    energy_sum = 0.0
    post_branch = 0
    for x in walkers:
        x += tau * (-alpha * x)
        x += math.sqrt(tau) * gauss()
        energy = alpha / 2.0 + (1.0 - alpha * alpha) * x * x / 2.0
        energy_sum += energy
        branch = min(math.exp(-tau * (energy - 0.55)), 3.0)
        copies = math.floor(branch + uniform())
        post_branch = min(8000, post_branch + copies)

    expected = energy_sum / target
    wrong_denominator = energy_sum / post_branch
    result = subprocess.run(
        [binary, "--seed=1", "--target=8", "--gens=1", "--equil=0"],
        capture_output=True, text=True, check=True,
    ).stdout
    match = re.search(r"gen\s+0\s+N=\s*(\d+)\s+E_gen=([0-9.eE+-]+)", result)
    observed = float(match.group(2)) if match else float("nan")
    population = int(match.group(1)) if match else -1
    check(
        post_branch == 7
        and abs(expected - wrong_denominator) > 0.1
        and population == post_branch
        and abs(observed - expected) <= 5e-5,
        "generation estimator uses the pre-branch denominator",
        f"E_gen={observed:.6f} oracle={expected:.6f} "
        f"post-branch denominator={wrong_denominator:.6f} N={population}",
    )


def sanitizer_grid(td):
    """ASan+UBSan pass over the run grid. The door accepts any finite
    tau > 0, so the branching exp() cast must stay defined at every
    accepted input, and the extreme-tau exits (which end via
    "population died") must not leak. Red on the pre-clamp tree:
    'runtime error: 1.17e+21 is outside the range of representable
    values of type int' traps at --tau=5 and --tau=8; red on the
    pre-free tree: LeakSanitizer flags the 128 KB walker arrays at
    those same exits. Skips with a note if no sanitizer-capable
    compiler links on this host."""
    binsan = str(Path(td) / "dmc_serial_san")
    candidates = []
    if shutil.which("clang"):
        candidates.append(
            [shutil.which("clang"), "-std=c11", "-D_DEFAULT_SOURCE", "-O1",
             "-fsanitize=address,undefined", "-fno-sanitize-recover=all"])
        candidates.append(
            [shutil.which("clang"), "-std=c11", "-D_DEFAULT_SOURCE", "-O1",
             "-fsanitize=undefined", "-fsanitize-trap=undefined"])
    if shutil.which("gcc"):
        candidates.append(
            [shutil.which("gcc"), "-std=c11", "-D_DEFAULT_SOURCE", "-O1",
             "-fsanitize=undefined", "-fno-sanitize-recover=all"])
    built = False
    for cmd in candidates:
        if subprocess.run([*cmd, str(SRC), "-o", binsan, "-lm"],
                          capture_output=True).returncode == 0:
            built = True
            break
    if not built:
        print("[skip] sanitizer grid: no sanitizer-capable compiler links")
        return
    grid = [
        (),
        ("--tau=0.04", "--gens=750", "--equil=125"),
        ("--tau=0.0025", "--gens=12000", "--equil=2000"),
        ("--tau=5",), ("--tau=8",),  # die cleanly via "population died"
        ("--tau=1e300", "--gens=100", "--equil=10", "--target=100"),
    ]
    bad = []
    for a in grid:
        p = subprocess.run([binsan, "--quiet", *a],
                           capture_output=True, text=True)
        if (p.returncode < 0 or "runtime error" in p.stderr
                or "Sanitizer" in p.stderr):
            bad.append(f"{' '.join(a) or 'default'} rc={p.returncode}")
    check(
        not bad,
        "sanitizers clean over the tau grid (ASan+UBSan)",
        f"{len(grid)} runs; sanitizer reports: {'; '.join(bad) or 'none'}",
    )


def main():
    with tempfile.TemporaryDirectory(prefix="dmc-test-") as td:
        binary = str(Path(td) / "dmc_serial")
        subprocess.run(
            ["gcc", "-std=c11", "-D_DEFAULT_SOURCE", "-O3", "-Wall", "-Wextra",
             "-pedantic", str(SRC), "-o", binary, "-lm"],
            check=True,
        )

        # --- population stability + energy accuracy, default parameters ---
        r = run(binary)
        check(
            0.75 * r["target"] <= r["pop_final"] <= 1.25 * r["target"]
            and 0.75 * r["target"] <= r["pop_mean"] <= 1.25 * r["target"],
            "population stable at target",
            f"pop_final={r['pop_final']} pop_mean={r['pop_mean']:.1f} "
            f"target={r['target']}",
        )
        check(
            abs(r["E0"] - EXACT) < 0.005,
            "E0 near exact (default seed)",
            f"E0={r['E0']:.6f} exact={EXACT}",
        )

        # --- multi-seed statistics ---
        runs = [run(binary, f"--seed={s}") for s in range(1, 9)]
        e0s = [x["E0"] for x in runs]
        mean = sum(e0s) / len(e0s)
        std = math.sqrt(sum((e - mean) ** 2 for e in e0s) / (len(e0s) - 1))
        check(
            all(abs(e - EXACT) < 0.005 for e in e0s),
            "every seed within 0.005 of exact",
            "E0s: " + " ".join(f"{e:.6f}" for e in e0s),
        )
        check(
            abs(mean - EXACT) < 0.002 and 1e-5 < std < 0.005,
            "cross-seed mean/spread statistical",
            f"mean={mean:.6f} std={std:.6f} over {len(e0s)} seeds",
        )
        check(
            all(0.75 * x["target"] <= x["pop_mean"] <= 1.25 * x["target"]
                for x in runs),
            "population stable across seeds",
            "pop_means: " + " ".join(f"{x['pop_mean']:.0f}" for x in runs),
        )

        # --- timestep: constant total imaginary time tau*gens=30 ---
        errs = []
        for tau, gens, equil in [(0.04, 750, 125), (0.01, 3000, 500),
                                 (0.0025, 12000, 2000)]:
            r = run(binary, f"--tau={tau}", f"--gens={gens}",
                    f"--equil={equil}")
            errs.append(abs(r["E0"] - EXACT))
        check(
            all(e < 0.005 for e in errs),
            "all timesteps within 0.005 of exact",
            "errors at tau=0.04/0.01/0.0025: "
            + " ".join(f"{e:.6f}" for e in errs),
        )
        check(
            errs[2] <= errs[0] + 0.002,
            "no error growth at smaller timestep",
            f"tau=0.0025 err {errs[2]:.6f} vs tau=0.04 err {errs[0]:.6f}",
        )

        # --- deterministic generation-estimator oracle ---
        estimator_gate(binary)

        # --- entry-point validation ---
        # The pin is the door's message, not any nonzero exit: without the
        # isfinite guard, --tau=nan/inf still exit 1, but via a
        # "population died" dynamics crash, not a rejection.
        bad = [
            ["--target=8001"],              # MAXW is 8000: initial fill overflows
            ["--tau=nan"], ["--tau=inf"],   # NaN/inf slip past tau <= 0.0
            ["--tau=0"], ["--target=0"], ["--gens=0"],
            ["--gens=10", "--equil=10"],
        ]
        res = [rc_err(binary, *a) for a in bad]
        check(
            all(rc != 0 and "bad" in err for rc, err in res),
            "invalid parameters rejected at the door",
            "; ".join(f"{' '.join(a)} rc={rc}" for a, (rc, _) in
                      zip(bad, res)),
        )

        # --- seed validation: 0 is the xorshift absorbing state (urand
        # stuck at 0, population dies gen 0 with a misleading message), and
        # a seed that does not parse fully or overflows uint64 must be
        # rejected at the door rather than silently become 0 or ULLONG_MAX.
        # The pin is the rejection message: unfixed code exits via
        # "population died" or not at all, never with "bad". ---
        badseeds = [
            ["--seed=0"],                           # absorbing state
            ["--seed=abc"], ["--seed="],            # parse failure -> 0
            ["--seed=99999999999999999999999999"],  # uint64 overflow
        ]
        res = [rc_err(binary, *a) for a in badseeds]
        check(
            all(rc != 0 and "bad" in err for rc, err in res),
            "bad seeds rejected at the door",
            "; ".join(f"{' '.join(a)} rc={rc}" for a, (rc, _) in
                      zip(badseeds, res)),
        )

        # --- numeric parsing: atoi/strtod stop at the first bad char, so
        # trailing junk was silently truncated ("--target=100x" ran as
        # 100), and out-of-int-range counts were atoi UB ---
        badnums = [
            ["--tau=0.01x"], ["--tau="],
            ["--target=100x"], ["--target="],
            ["--gens=3000x"], ["--equil=500x"],
            ["--target=99999999999999999999999999"],  # int overflow
        ]
        res = [rc_err(binary, *a) for a in badnums]
        check(
            all(rc != 0 and "bad" in err for rc, err in res),
            "junk-suffixed or out-of-range numerics rejected",
            "; ".join(f"{' '.join(a)} rc={rc}" for a, (rc, _) in
                      zip(badnums, res)),
        )
        r = run(binary, "--target=8000", "--gens=20", "--equil=10")
        check(
            0.75 * r["target"] <= r["pop_final"] <= 1.25 * r["target"],
            "boundary target == MAXW runs clean",
            f"pop_final={r['pop_final']} target={r['target']}",
        )

        # --- sanitizer pin: the branching cast must stay defined, and the
        # died-exit must not leak, at any tau the door accepts ---
        sanitizer_grid(td)

    print(f"{'ALL CHECKS PASSED' if failures == 0 else 'FAILURES'} "
          f"({failures} failure{'s' if failures != 1 else ''})")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
