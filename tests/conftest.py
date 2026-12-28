import hashlib
import json
import os
import subprocess
import sys

import numpy as np
import pytest

from printedbck import encode_bytes


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run_cli(*args, cwd=None, env=None, input=None):
    """Run 'python -m printedbck' in a subprocess; returns CompletedProcess (text mode)."""
    full_env = dict(os.environ)
    full_env.pop("PRINTEDBCK_PASSWORD", None)
    full_env.update(env or {})
    return subprocess.run([sys.executable, "-m", "printedbck", *(os.fsdecode(a) if isinstance(a, (bytes, os.PathLike)) else str(a) for a in args)], capture_output=True,
                          text=True, cwd=cwd, timeout=300, env=full_env, input=input)


def assert_clean_error(r, *needles):
    """Exit code 2, a one-line 'ERROR: ...' on stderr, no Python traceback."""
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert "Traceback" not in r.stderr and "Traceback" not in r.stdout, r.stderr
    assert "ERROR:" in r.stderr, r.stderr
    for n in needles:
        assert n in r.stderr, (n, r.stderr)


@pytest.fixture(scope="session")
def random_page():
    """One nearly full 'reliable' sheet of incompressible data."""
    data = np.random.default_rng(42).integers(0, 256, 150_000, dtype=np.uint8).tobytes()
    backup = encode_bytes(data, "random.bin", timestamp=1_798_000_000)
    assert backup.total_sheets == 1
    return data, backup


@pytest.fixture(scope="session")
def hd_page():
    """One nearly full 'high-density' sheet of incompressible data."""
    data = np.random.default_rng(7).integers(0, 256, 270_000, dtype=np.uint8).tobytes()
    backup = encode_bytes(data, "random-hd.bin", profile="high-density")
    assert backup.total_sheets == 1
    return data, backup


@pytest.fixture(scope="session")
def multi_page():
    """Three high-density sheets."""
    data = os.urandom(600_000)
    backup = encode_bytes(data, "multi.bin", profile="high-density")
    assert backup.total_sheets == 3
    return data, backup


@pytest.fixture(scope="session")
def json_blob():
    rows = [{"id": i, "name": f"customer-{i}", "balance": i * 3.25, "tags": ["a", "b", str(i % 7)]}
            for i in range(20_000)]
    return json.dumps(rows, indent=2).encode()
