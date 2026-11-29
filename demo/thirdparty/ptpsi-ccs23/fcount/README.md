# MP-SPDZ F-count stage

This directory connects the official `F-count-SPDZ.mpc` idea to the demo.
It is **not** the paper's optimised 2^20 pipeline.

What is implemented:

- `F-count-param.mpc.in`: a corrected, parameterised circuit.  For each
  GS-style bucket it privately tests whether P0/P1 share an element, then
  counts how many buckets hit and compares the count with a target.
- `run_fcount.py`: generates MP-SPDZ inputs from two element files, compiles
  the circuit, runs `emulate.x` (default) or `semi2k-party.x`, and returns one
  JSON object.
- `samples/`: 24 elements per party, 12 common; default `rounds=12`,
  `max_set=8`, so the expected count is 12.

Why the official `.mpc` could not be used directly:

- it hard-codes `P1_count` twice and leaves `P2_count` undefined;
- `P1_indexarr` / `P2_indexarr` are empty, so it cannot run;
- its `sfix` double loop is a fixed small sample, not a parameterised circuit.

Scope:

- This stage reports `count`, `target`, `compare`, `rounds` and `elapsed_s`
  only when MP-SPDZ actually ran the circuit.
- The circuit is compiled for a 128-bit ring (`compile.py -R 128`) because
  ring comparisons need one more bit than the 64-bit values.
- `emulate.x` is a single-process, cleartext emulation.  It only has player 0,
  so the runner combines both parties' buckets into `Input-P0-0`; this checks
  the circuit, not privacy or network timing.
- `PAPER_FCOUNT_PROTOCOL=semi2k` runs two real processes with separate
  `Input-P0-0` / `Input-P1-0` files and live preprocessing.
- The page must keep `paper_s=1.62` as a paper reference and must not turn a
  small run into "2^20 F-count reproduced".

## Quick check without MP-SPDZ

```bash
python3 run_fcount.py --dry-run \
  --input-a samples/a.txt --input-b samples/b.txt \
  --rounds 12 --max-set 8 --target 10
```

Expected: `count=12`, `target=10`, `compare=true`, `matches_expected=true`.

## Real run

```bash
export PAPER_MP_SPDZ_DIR=$HOME/TPSST/MP-SPDZ
make -C "$PAPER_MP_SPDZ_DIR" -j$(nproc) compile.py emulate.x
python3 run_fcount.py \
  --mp-spdz "$PAPER_MP_SPDZ_DIR" \
  --mpc F-count-param.mpc.in \
  --input-a samples/a.txt --input-b samples/b.txt \
  --rounds 12 --max-set 8 --target 10
```

For a real two-party run:

```bash
make -C "$PAPER_MP_SPDZ_DIR" -j$(nproc) semi2k-party.x
bash "$PAPER_MP_SPDZ_DIR/Scripts/setup-ssl.sh" 2   # first time only
PAPER_FCOUNT_PROTOCOL=semi2k python3 run_fcount.py \
  --mp-spdz "$PAPER_MP_SPDZ_DIR" \
  --mpc F-count-param.mpc.in \
  --input-a samples/a.txt --input-b samples/b.txt \
  --rounds 12 --max-set 8 --target 10 --protocol semi2k
```
