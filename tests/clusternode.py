"""Start one Rconsole node for the cluster lab with fast cluster timers (tests only)."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
import bootstrap  # noqa: E402,F401  - restores a backup first, exactly like app.py does
import cluster  # noqa: E402
import clusterfs  # noqa: E402

cluster.HB_INTERVAL = 1
cluster.FAIL_AFTER = 4
cluster.DOWN_AFTER = 8
cluster.HEAD_GRACE = 2
cluster.ELECT_GRACE = 2
clusterfs.MIN_INTERVAL = 1.0
import serve  # noqa: E402

serve.main()
