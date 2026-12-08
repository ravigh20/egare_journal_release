"""Select the published certificate contract when replaying a historical report."""
from functools import lru_cache
from hashlib import sha256
import importlib.util
from pathlib import Path

from egare_empirical.certification import CertificationState


@lru_cache(maxsize=1)
def historical_state():
    source = (Path(__file__).resolve().parents[1] / "results" / "published_comparison"
              / "code_snapshot" / "src" / "egare_empirical" / "certification.py")
    if sha256(source.read_bytes()).hexdigest() != "9724b647e2c1a28cd61ac25d58c39da6bec796cc61451beff11548f0a41eecfc":
        raise ValueError("historical certification implementation digest mismatch")
    spec = importlib.util.spec_from_file_location("egare_empirical._archived_v1_0", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.CertificationState


def reader_for(report):
    version = report["schema_version"]
    if version == "1.0":
        return historical_state()
    if version == "1.1":
        return CertificationState
    raise ValueError(f"unrecognized certification report schema {version}")
