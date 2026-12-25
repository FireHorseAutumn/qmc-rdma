# qmc-rdma: Quantum Monte Carlo over RDMA

Remote direct memory access, or RDMA, lets one node read or write another node's registered memory without involving the remote CPU in each transfer. This repository exercises that programming model with a real distributed calculation instead of a bandwidth-only benchmark.

The calculation is diffusion Monte Carlo for a one-dimensional harmonic oscillator. Walkers carry positions and weights. A master collects population statistics with one-sided RDMA READ, then moves surplus walkers to an underpopulated node with RDMA WRITE and immediate-data notifications.

Two Linux network namespaces act as the nodes. SoftRoCE provides the verbs API over a virtual Ethernet pair, so the lab runs on one machine without an RDMA NIC.

## What the code demonstrates

- Manual queue-pair setup, memory registration, completion queues, and the side-channel exchange of queue-pair numbers, GIDs, and remote keys.
- One-sided READ for population control and WRITE+IMM for walker migration.
- A serial reference and a two-node implementation of the same Monte Carlo algorithm.
- Standard `perftest` latency and bandwidth sweeps on the same software fabric.

In a recorded 2,500-generation post-equilibration run, the master and worker estimated ground-state energies of **0.4995** and **0.5020**, respectively. The exact answer is **0.5000**, and the serial reference agrees within its own Monte Carlo spread. Populations remained near 500 walkers per node. The serial correctness suite passes 13/13, including strict input validation, a deterministic first-generation estimator oracle, and sanitizer runs.

The detailed fabric checks and the completion-routing, inbox-ownership, and population-feedback fixes are in [docs/VALIDATION.md](docs/VALIDATION.md). The correctness record is in [docs/RUNGS.md](docs/RUNGS.md). Perftest tables and raw-output locations are in [02_perftest/RESULTS.md](02_perftest/RESULTS.md).

## Build

The serial program needs a C compiler and libm. The distributed program also needs the libibverbs development package. The test driver uses Python 3.

```bash
build_dir=$(mktemp -d /tmp/qmc-rdma-build.XXXXXX)
gcc -std=c11 -D_DEFAULT_SOURCE -O3 -Wall -Wextra -pedantic \
  03_qmc_verbs/dmc_serial.c -o "$build_dir/dmc_serial" -lm
gcc -std=c11 -D_DEFAULT_SOURCE -O3 -Wall -Wextra -pedantic \
  03_qmc_verbs/qmc_dmc_rdma.c -o "$build_dir/qmc_dmc_rdma" -libverbs -lm
python3 03_qmc_verbs/test_dmc_serial.py
```

The test suite builds its own temporary executable. Keep generated binaries in a temporary or build directory, not beside the sources.

## Run the two-node lab

The setup requires root privileges and the Fedora packages listed in [docs/VALIDATION.md](docs/VALIDATION.md). `bringup.sh up` replaces resources named `ns1`, `ns2`, `rxe0`, and `rxe1`.

The repository-relative driver runs bring-up, both builds, the serial suite, and the distributed correctness check:

```bash
./qmc3_run.sh
```

It leaves the fabric up and prints the temporary binary and log directories. Add `--teardown` to remove the fabric after a successful run. Add `--perftest` only for a separately approved performance session.

GitHub Actions runs the same warning-free builds and complete serial suite on Ubuntu 24.04. Fabric and perftest runs remain local activities.

## Scope

SoftRoCE runs the verbs API through the kernel's software network stack. Numbers from this repository describe that path on one host, not NIC latency, line-rate bandwidth, GPUDirect, congestion control, lossless-fabric configuration, or multi-rail topology.

The `tau` contract accepts every finite positive value. This is a defined-input contract, not an accuracy guarantee. Large values can produce cap warnings, population death, or meaningless estimates; the sanitizer grid covers `5`, `8`, and `1e300`.

The worker control block keeps one combined 16-byte RDMA WRITE with `E_T` stored before the generation flag. The flag-last idiom is validated on RXE. The formal intra-payload ordering guarantee remains a hardware boundary, so no real-NIC ordering claim is made.

[BOUNDARY.md](BOUNDARY.md) spells out which programming lessons transfer to hardware and which hardware questions remain untested. The software-fabric context matters more than a misleading bandwidth headline.

## Future work

A distributed-reduction study needs an explicitly configured fabric. SoftRoCE evidence does not support GPUDirect or hardware-NIC claims. The serial 13/13 suite comes first, followed by fabric checks of distributed energy and population stability.
