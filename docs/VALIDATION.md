# Validation and reproduction record

This document preserves the detailed component status, fixed defects, and host setup behind the README. Performance results from the software fabric are not hardware-NIC benchmarks.

## Component status

| Component | Contents | Recorded validation |
|---|---|---|
| `01_bringup/` | SoftRoCE setup with two network namespaces, an RXE link over veth, and `ibv_devices` / `ibstat` checks. Use `bringup.sh {up\|down}`. | Validated 2026-10-23 and again on 2026-10-30. Both links were ACTIVE/LinkUp, with clean ping and `ibstat` checks. Distinct `rxe0` and `rxe1` names avoided the earlier global name collision. |
| `02_perftest/` | `ib_write_bw`, `ib_read_bw`, and `ib_send_lat`, with message-size and TX-depth sweeps. | The 2026-10-30 run completed all 14 client/server pairs with return code 0. Raw output and exit statuses are preserved. Three TX-depth sweeps produced three orderings across two governor states, so that ordering is treated as noise-floor evidence rather than a trend. |
| `03_qmc_verbs/` | Serial and two-node diffusion Monte Carlo for the 1D harmonic oscillator, using hand-written ibverbs. | Serial suite 13/13. The distributed run established queue pairs on both sides, maintained populations near 500 walkers per node, and returned 0 on both nodes. Energy results are summarized in the README. |
| `04_nccl/` | Notes on NCCL path scoring and P2P/GDR/PXN gates. | `paths.cc` was read on 2026-10-30. Ring and tree construction were outside this code-read scope. |

Raw perftest output is under `02_perftest/raw/`; derived tables are in [../02_perftest/RESULTS.md](../02_perftest/RESULTS.md).

## Fixed correctness defects

### Serial population feedback

The original population feedback had a destabilizing sign, and its energy sum and denominator used different walker populations. On 2026-10-18 the feedback was changed to lower `E_T` on overpopulation, and the generation estimator was changed to divide the pre-branch sum by the pre-branch count.

`03_qmc_verbs/test_dmc_serial.py` passes 13/13: population stability, energy accuracy, multi-seed statistics, timestep behavior, a deterministic first-generation estimator oracle, strict entry-point validation, and sanitizer runs.

The estimator oracle independently replays the seeded random stream and first generation at seed 1 and target 8. The correct pre-branch estimate is `1.474836`, printed by the C program as `1.4748`; dividing the same numerator by the post-branch population gives `1.685527`. A temporary denominator-swap mutation fails only this oracle. This closes the statistical-test escape recorded in `STATE.md` without a roughly 100x longer run.

### Tau acceptance

On 2026-12-25 Ian kept the finite-positive `tau` contract. Every finite value greater than zero is accepted. Extreme values have defined exits but can produce cap warnings, population death, or meaningless dynamics. The sanitizer grid explicitly covers `5`, `8`, and `1e300`; no accuracy claim is attached to those runs.

### Distributed completion and inbox ownership

The original distributed code could consume the wrong completion from a shared completion queue. It also needed a peer ownership handshake for the single walker inbox and independent random seeds for the two nodes.

The corrected implementation matches completions by `wr_id` and opcode, defers peer WRITE+IMM arrivals to `absorb_inbox`, and uses a single-slot inbox with an ownership READ (`n == 0` means free). `absorb_inbox` runs at the top of the round so inbox waiting cannot deadlock against the `E_T` exchange. Master and worker use distinct default seeds, with `--seed=` available as an override.

The 2026-10-23 distributed run agreed with the serial reference within the serial suite's statistical spread: master `E0=0.5011`, worker `E0=0.4997`, serial `0.5010`, exact `0.5000`.

### Control writes and reproduction

On 2026-12-25 Ian kept the combined 16-byte control WRITE. The master stores `E_T` and then the generation flag in one payload. This flag-last idiom is validated on RXE. Formal intra-payload ordering remains outside the demonstrated hardware contract. The recent worker timeout did not reproduce in 12 subsequent distributed runs and did not motivate a protocol change.

`qmc3_run.sh` is the path-relative correctness driver. Its default path runs bring-up, warning-free builds, the serial suite, and distributed correctness while leaving the fabric up. `--teardown` removes the fabric after success. `--perftest` is required to run the performance sweeps. GitHub Actions builds both programs and runs the serial suite on Ubuntu 24.04 without fabric or performance steps.

## Environment notes for Fedora 44

- `rdma_rxe` is in the kernel. Userspace packages are `rdma-core`, `libibverbs-utils`, `infiniband-diags`, and `perftest`, plus `rdma-core-devel` for the verbs programs.
- RXE network-namespace mode must be `shared`, which is the default. `bringup.sh` checks and sets it.
- In shared mode RDMA devices are visible in every namespace. The two nodes therefore need distinct device names. Reusing one name collides globally and can surface as the misleading `ENFILE`, "Too many open files in system."
- Two namespaces and a veth pair provide two logical nodes on one host. They exercise the same verbs API used by hardware NICs, but not the hardware datapath.
- `bringup.sh up` replaces existing resources named `ns1`, `ns2`, `rxe0`, or `rxe1`. It is not a read-only status probe.

The small payloads are host-registered. This repository does not exercise GPUDirect, GPU-memory scaling, or an RDMA bandwidth stress test.
