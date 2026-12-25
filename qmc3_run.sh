#!/usr/bin/env bash
# Run the QMC correctness path. Perftest is a separate, opt-in performance run.
set -uo pipefail

QMC=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
PERFTEST=0
TEARDOWN=0
TIMEOUT=${TIMEOUT:-180}

usage() {
    printf 'usage: %s [--perftest] [--teardown]\n' "$0"
    printf '  --perftest  run the performance sweeps before correctness checks\n'
    printf '  --teardown  remove the fabric after a successful distributed run\n'
}

bail() {
    printf 'ABORTED: %s\n' "$1" >&2
    printf 'Fabric may still be up. Tear down with:\n' >&2
    printf '  sudo %s/01_bringup/bringup.sh down\n' "$QMC" >&2
    exit 1
}

while (( $# )); do
    case "$1" in
        --perftest) PERFTEST=1 ;;
        --teardown) TEARDOWN=1 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done

BUILD_DIR=$(mktemp -d /tmp/qmc-rdma-build.XXXXXX) || exit 1
LOG_DIR=$(mktemp -d /tmp/qmc-dmc-log.XXXXXX) || exit 1

printf '=== fabric bringup ===\n'
sudo "$QMC/01_bringup/bringup.sh" up || bail "bringup failed"

if (( PERFTEST )); then
    printf '=== perftest performance sweeps ===\n'
    sudo "$QMC/02_perftest/run_sweeps.sh" || bail "perftest sweeps failed"
    sudo chown -R "$USER:$USER" "$QMC/02_perftest/raw"
    cat "$QMC/02_perftest/raw/STATUS.txt"
else
    printf '=== perftest skipped (use --perftest to enable) ===\n'
fi

printf '=== build ===\n'
gcc -std=c11 -D_DEFAULT_SOURCE -O3 -Wall -Wextra -pedantic \
    "$QMC/03_qmc_verbs/dmc_serial.c" -o "$BUILD_DIR/dmc_serial" -lm \
    || bail "dmc_serial build failed"
gcc -std=c11 -D_DEFAULT_SOURCE -O3 -Wall -Wextra -pedantic \
    "$QMC/03_qmc_verbs/qmc_dmc_rdma.c" -o "$BUILD_DIR/qmc_dmc_rdma" -libverbs -lm \
    || bail "qmc_dmc_rdma build failed"

printf '=== serial correctness ===\n'
python3 "$QMC/03_qmc_verbs/test_dmc_serial.py" || bail "serial suite failed"

printf '=== distributed correctness ===\n'
sudo timeout "$TIMEOUT" ip netns exec ns1 "$BUILD_DIR/qmc_dmc_rdma" --listen \
    >"$LOG_DIR/master.log" 2>&1 &
MASTER_PID=$!
sleep 1
sudo timeout "$TIMEOUT" ip netns exec ns2 "$BUILD_DIR/qmc_dmc_rdma" --connect 10.0.0.1 \
    >"$LOG_DIR/worker.log" 2>&1
WORKER_RC=$?
wait "$MASTER_PID"
MASTER_RC=$?
printf 'master_rc=%s worker_rc=%s\n' "$MASTER_RC" "$WORKER_RC" | tee "$LOG_DIR/status.txt"
cat "$LOG_DIR/master.log" "$LOG_DIR/worker.log"

if (( MASTER_RC != 0 || WORKER_RC != 0 )); then
    bail "distributed run exited nonzero; logs are in $LOG_DIR"
fi

if (( TEARDOWN )); then
    sudo "$QMC/01_bringup/bringup.sh" down || bail "teardown failed"
else
    printf 'Fabric remains up. Binaries: %s; logs: %s\n' "$BUILD_DIR" "$LOG_DIR"
fi
