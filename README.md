# qmc-rdma

Quantum Monte Carlo over RDMA: a two-node distributed diffusion Monte
Carlo (DMC) lab over hand-written RDMA verbs, running on a SoftRoCE
(RXE) fabric between two network namespaces on a single Linux host. No
RDMA hardware required; the verbs API is the real one.

DMC is walker-parallel with minimal communication, exactly the traffic
RDMA exists for: population statistics move by one-sided RDMA READ,
walker rebalancing by RDMA WRITE with immediate data, and memory
registration (`ibv_reg_mr`) is CUDA-pinned-memory physics on a different
bus. Reference: Wei et al., [arXiv:2105.00027](https://arxiv.org/abs/2105.00027),
"Memory Reduction using a Ring Abstraction over GPU RDMA for
Distributed Quantum Monte Carlo Solver".

## Status

- Serial correctness suite 12/12: population stability, energy accuracy,
  multi-seed statistics, timestep behavior, entry validation, sanitizers.
- Distributed DMC validated on the fabric: master E0 = 0.4995, worker
  E0 = 0.5020 vs exact 0.5000 over 2500 post-equilibration generations,
  populations stable near 500/node, both rc=0.
- perftest sweeps 14/14 pairs rc=0; raw client and server output and
  exit statuses preserved in `02_perftest/raw/`.

## Headline results

| Result | Value |
|---|---|
| Serial reference vs exact | E0 = 0.5010 vs 0.5000 |
| Distributed, master / worker | 0.4995 / 0.5020 over 2500 generations |
| Distributed, earlier fabric run | 0.5011 / 0.4997 |
| perftest pairs | 14/14 rc=0 |

## Key numbers

- Serial reference: 1D harmonic oscillator, importance-sampled,
  alpha = 0.8; exact E0 = 0.5000.
- Distributed: two nodes, populations stable near 500/node.
- The suite passed 9/9 at first validation; the pass grew it to 12/12.

## Honest limits

- SoftRoCE runs the verbs API over the kernel network stack: the numbers
  measure that software datapath on one machine, not NIC behavior.
- No GPUDirect, congestion control, or lossless-fabric configuration
  here; the small host-registered payloads are not GPUDirect, GPU-memory
  scaling, or an RDMA bandwidth stress test.
- The TX-depth sweep has given three distinct orderings on three runs
  across two governor states: noise-floor evidence, not a trend.
- Two namespaces, one path. `BOUNDARY.md` lists what the fabric does
  not teach.

## Build and test

`_DEFAULT_SOURCE` is needed for `M_PI`; both programs compile
warning-free with `-Wall -Wextra -pedantic`.

```bash
build_dir=$(mktemp -d /tmp/qmc-rdma-build.XXXXXX)
gcc -std=c11 -D_DEFAULT_SOURCE -O3 -Wall -Wextra -pedantic \
  03_qmc_verbs/dmc_serial.c -o "$build_dir/dmc_serial" -lm
gcc -std=c11 -D_DEFAULT_SOURCE -O3 -Wall -Wextra -pedantic \
  03_qmc_verbs/qmc_dmc_rdma.c -o "$build_dir/qmc_dmc_rdma" -libverbs -lm
python3 03_qmc_verbs/test_dmc_serial.py   # builds itself into a temp dir
```

## Running the lab

Needs root for the namespace fabric:

```bash
sudo 01_bringup/bringup.sh up        # fabric up, self-verifying
sudo 02_perftest/run_sweeps.sh       # ~2 min; raw into 02_perftest/raw/
sudo ip netns exec ns1 "$build_dir/qmc_dmc_rdma" --listen &
sleep 1
sudo ip netns exec ns2 "$build_dir/qmc_dmc_rdma" --connect 10.0.0.1
# both nodes should print E0 = 0.50
sudo 01_bringup/bringup.sh down
```

## Repository layout

- `01_bringup/`: SoftRoCE fabric bring-up and teardown.
- `02_perftest/`: sweep script, `RESULTS.md`, `raw/`.
- `03_qmc_verbs/`: `dmc_serial.c`, `qmc_dmc_rdma.c`, `test_dmc_serial.py`.
- `04_nccl/`: NCCL notes. `BOUNDARY.md`: what SoftRoCE does not teach.

## Future work

A distributed-reduction study needs an explicitly configured fabric. SoftRoCE
evidence does not support GPUDirect or hardware-NIC claims. The serial 12/12
suite comes first, followed by fabric checks of distributed energy and
population stability.

## Deeper reading

- `docs/RUNGS.md`: the full record (component status, closed
  correctness gates, environment notes, Fedora 44).
- `02_perftest/RESULTS.md`: pinned perftest tables, variance note.
