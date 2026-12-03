import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))


@pytest.fixture(scope="session", autouse=True)
def demo_data():
    """Create synthetic input and golden files once if they are missing."""
    import make_data
    import make_golden
    from config import DATA_INPUT, GOLDEN

    if not (DATA_INPUT / "hha_claims.csv").exists():
        sys.argv = ["make_data.py"]
        make_data.main()
    if not (GOLDEN / "DTCPAC" / "dtcpac_stays.csv").exists():
        sys.argv = ["make_golden.py"]
        make_golden.main()
