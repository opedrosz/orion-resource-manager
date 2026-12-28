"""Build both artifacts using a pre-provisioned, isolated backend directory."""

import argparse
import importlib.metadata
import sys
import tomllib
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--backend", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
backend = args.backend.resolve(strict=True)
config = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf8"))
if config["build-system"] != {"requires": ["setuptools==84.2.1"], "build-backend": "setuptools.build_meta"}:
    raise SystemExit("unexpected build backend")
sys.path.insert(0, str(backend))
import setuptools
from setuptools import build_meta

if importlib.metadata.version("setuptools") != "84.2.1" or not Path(setuptools.__file__).is_relative_to(backend):
    raise SystemExit("unqualified backend")
output = args.output.resolve()
output.mkdir()
build_meta.build_sdist(str(output))
build_meta.build_wheel(str(output))
