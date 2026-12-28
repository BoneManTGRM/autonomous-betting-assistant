"""Offline ABA replay. Import only allowlisted inputs into a new directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
INPUTS = (
    "player_rates.csv", "pitcher.csv", "batter.csv", "context.csv",
    "legs761.csv", "forecasts763.csv", "counterfactual.csv", "paths.csv",
    "leg_index.csv", "schedule.csv", "scores.csv", "prior.parquet", "quotes.parquet",
)


def unpack(source, out):
    hashes = {}
    with ZipFile(source) as z:
        names = z.namelist()
        for name in INPUTS:
            if names.count(name) != 1 or z.getinfo(name).file_size > 32_000_000:
                raise ValueError(f"Missing, duplicate or oversized input: {name}")
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        for name in INPUTS:
            data = z.read(name)
            hashes[name] = hashlib.sha256(data).hexdigest()
            (out / name).write_bytes(data)
    return hashes


def run(source, out):
    hashes = unpack(source, out)
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    def stage(script):
        subprocess.run([sys.executable, str(HERE / script)], cwd=out, env=env, check=True)

    stage("cards764.py")
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "simulation"
        subprocess.run(["g++", "-O3", "-std=c++17", str(HERE / "pitch.cpp"), "-o", exe], check=True)
        with (out / "input764.txt").open("rb") as cards, (out / "paths764.bin").open("xb") as paths:
            subprocess.run([exe], stdin=cards, stdout=paths, check=True)
    for script in ("fair764.py", "compete.py", "challenge.py", "replication764.py"):
        stage(script)
    from review import report
    result = report(out)
    result["input_sha256"] = hashes
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False))
    print(out / "summary.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("new_output", type=Path)
    args = parser.parse_args()
    run(args.archive.resolve(), args.new_output.resolve())
