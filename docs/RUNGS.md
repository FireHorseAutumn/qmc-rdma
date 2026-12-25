# Record

The full record for qmc-rdma: every component's status, the correctness
gates and how they closed, the environment knowledge. The README
carries the headline; this file carries the evidence.

## Why QMC is the vehicle

- DMC/VMC is walker-parallel with minimal communication, exactly the
  traffic RDMA exists for. Population statistics collection and walker
  rebalancing are the real workload, not a synthetic benchmark.
- Population control -> one-sided RDMA READ. Each node registers a
  buffer of walker {position, weight} structs; a master reads them all
  without touching remote CPUs.
- Load balancing -> RDMA WRITE. Surplus walkers get pushed into an
  underpopulated node's registered buffer.
- Memory registration is the same physics as CUDA pinned memory, on a
  different bus: the NIC DMAs straight out of the buffer, so pages must
  be pinned (`ibv_reg_mr`).
- Reference: Wei et al., arXiv:2105.00027, "Memory Reduction using a
  Ring Abstraction over GPU RDMA for Distributed Quantum Monte Carlo
  Solver", the grown-up version of this lab's premise.

## Component status

| Component | What it is | Status |
|-----------|------------|--------|
| `01_bringup/` | SoftRoCE (RXE) setup: two network namespaces as two "nodes," RXE link over veth, `ibv_devices` / `ibstat` verification. Script: `bringup.sh {up\|down}` | validated, then re-validated pinned (performance governor, fresh boot): fabric up, both links ACTIVE/LinkUp, ping and ibstat clean; the ENFILE name collision (fixed by distinct rxe0/rxe1 names) did not recur |
| `02_perftest/` | `perftest` suite between namespaces: `ib_write_bw`, `ib_read_bw`, `ib_send_lat`; message-size and TX-depth sweeps; results table in `RESULTS.md`. Script: `run_sweeps.sh`, raw output in `raw/` | validated, then re-run pinned (`raw/` and `RESULTS.md` replaced by the pinned run; the earlier raw stays in-tree at `raw_2026-10-23/`): 14/14 pairs rc=0, server+client raw output and exit statuses preserved; the TX-depth sweep has now given three distinct orderings on three runs across two governor states, recorded as noise-floor evidence, not a trend |
| `03_qmc_verbs/` | The physics payload. `dmc_serial.c`: serial reference DMC (1D harmonic oscillator, importance-sampled, alpha=0.8). `qmc_dmc_rdma.c`: the same physics split across two nodes over hand-written ibverbs: manual QP bring-up, TCP only for the QPN/GID/rkey handshake, RDMA READ/WRITE for statistics/control, WRITE+IMM for migration | serial validated (test suite 9/9 at that tree; the correctness pass grew it to 12/12 and the 2026-12-25 estimator oracle makes 13/13); distributed validated and re-validated pinned: QP up both sides, master E0 = 0.4995, worker E0 = 0.5020 vs exact 0.5000 over 2500 post-equilibration generations, populations stable near 500/node, both rc=0 (earlier run: 0.5011 / 0.4997, within Monte Carlo spread of the new run) |
| `04_nccl/` | NCCL topology code-read notes (path scoring ladder, P2P/GDR/PXN gates, channels) | done (`paths.cc` read; ring/tree construction explicitly out of scope) |
| `BOUNDARY.md` | What SoftRoCE does NOT teach: DCQCN congestion control, PFC/ECN lossless config, firmware skew, link-flap pathology | done |

## Correctness gates (closed)

- The serial population feedback had a destabilizing sign, and its
  energy sum and denominator used different walker populations. Fixed:
  the feedback now lowers E_T on overpopulation (branching grows with
  E_T, so an overpopulation must LOWER E_T), the generation estimator
  divides the pre-branch sum by the pre-branch count, and
  `03_qmc_verbs/test_dmc_serial.py` passed 9/9 at that tree (population
  stability, energy accuracy, multi-seed statistics, timestep behavior,
  entry-point validation). The correctness pass later grew the suite to
  12/12.
- Distributed completion polling must match `wr_id`/opcode rather than
  consuming any completion on the shared CQ. The single walker inbox
  also needs a peer consumption/ownership handshake, and nodes need
  independent RNG seeds. Fixed, then fabric-validated: `rdma_op`
  matches its own completion by `wr_id`/opcode and defers peer
  WRITE+IMM arrivals to `absorb_inbox`; the inbox is single-slot with
  an ownership READ (`n == 0` = free) and `absorb_inbox` runs at the
  top of the round so inbox-wait can never deadlock against the E_T
  exchange; master and worker default to distinct RNG seeds with a
  `--seed=` override.
- Distributed-versus-serial agreement needed a fabric run. Resolved:
  the distributed run agrees with the serial reference within the
  serial suite's own statistical spread: master E0 = 0.5011, worker
  E0 = 0.4997, serial 0.5010, exact 0.5000.
- Server and client perftest output and exit statuses are preserved in
  `02_perftest/raw/`. The toy's small host-registered payloads are not
  GPUDirect, GPU-memory scaling, or an RDMA bandwidth stress test.
- Correctness pass (MEAS-A): RESULTS.md claimed the pinned rerun had no
  conflicting-frequency warnings; the preserved raw contradicts that
  (fixed in two rounds: the present/absent inversion, then the
  server-file quantifier). The branching exp() cast was UB past
  tau ~ 2; the branch factor is now clamped at 3.0 before the cast.
  Seed 0 is the xorshift absorbing state and is now rejected, along
  with unparseable and overflowing seeds. `--tau`/`--target`/`--gens`/
  `--equil` now parse strictly (end-pointer, ERANGE, int range). The
  entry door is pinned by its rejection message, not any nonzero exit.
  The population-died exit frees its walker arrays. The suite carries a
  sanitizer grid (ASan+UBSan) over accepted tau values. Suite 12/12.
- Estimator oracle (2026-12-25): an independent seeded replay checks the
  generation-zero pre-branch mean directly. At seed 1 and target 8, the correct
  estimate is `1.474836`; the old post-branch denominator gives `1.685527`.
  The fixed tree prints `1.4748`, while a `sum_EL / m` mutation prints `1.6855`
  and fails exactly the new check. The suite is now 13/13, and the old statistical
  escape no longer needs a roughly 100x longer run to resolve.

## Environment notes (Fedora 44)

- `rdma_rxe` is in-kernel (`modprobe rdma_rxe`); userspace needs
  `rdma-core libibverbs-utils infiniband-diags perftest` (+
  `rdma-core-devel` for the verbs code).
- RXE netns mode must be `shared` (default); `bringup.sh` checks and
  sets it. Corollary, learned the hard way: in shared mode RDMA devices
  are visible in every namespace, so the two nodes' devices need
  distinct names: ns1 uses `rxe0`, ns2 uses `rxe1` (same-name creation
  collides globally and surfaces as a misleading ENFILE, "Too many open
  files in system").
- Two namespaces + a veth pair = a two-node fabric on one host; no RDMA
  NIC required. Same verbs API the real NICs use. `bringup.sh up` is
  destructive to existing resources named ns1/ns2/rxe0/rxe1, not a
  status probe.

## Reproducibility notes

- `_DEFAULT_SOURCE` is currently needed for `M_PI`; both programs
  compile warning-free with `-Wall -Wextra -pedantic`.
- Compilation is not physics or fabric validation. Generated
  executables belong in a temporary/build directory, not beside the C
  sources.
- The serial correctness suite builds itself into a temp dir:
  `python3 03_qmc_verbs/test_dmc_serial.py`.

## Scope

SoftRoCE emulates the verbs API over the kernel network stack; the
numbers here measure that software datapath on one machine, not NIC
behavior. Nothing here demonstrates GPUDirect, congestion control, or
lossless-fabric configuration. `BOUNDARY.md` is the explicit list of
what the fabric does not teach.
