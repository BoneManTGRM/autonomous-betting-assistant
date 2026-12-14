"""Local deployment identity. Never report an upstream ref as the running version."""
from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def source_fingerprint(root: Path) -> str:
    """Also works on Community Cloud checkouts that omit Git metadata."""
    digest = sha256()
    paths = [root / 'requirements.txt', *root.glob('*.py')]
    for name in ('autonomous_betting_agent', 'pages', 'src'):
        paths.extend((root / name).rglob('*.py'))
    for path in sorted(paths):
        if path.is_symlink() or not path.is_file():
            continue
        digest.update(path.relative_to(root).as_posix().encode() + b'\0')
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:16]


def build_id(root: Path = ROOT) -> str:
    # Pin to the code loaded by this process. Never query GitHub or inspect secrets.
    fingerprint = source_fingerprint(root)
    if (root / '.git').exists():
        try:
            commit = subprocess.check_output(
                ['git', 'rev-parse', '--verify', 'HEAD'], cwd=root, text=True,
                stderr=subprocess.DEVNULL, timeout=1,
            ).strip()
            if re.fullmatch('[0-9a-f]{40}', commit):
                return f'{commit[:12]} · {fingerprint}'
        except (OSError, subprocess.SubprocessError):
            pass
    return fingerprint


if __name__ == '__main__':
    print(build_id())
