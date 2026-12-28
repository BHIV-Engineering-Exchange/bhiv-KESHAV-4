import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

# Unit tests never dispatch to deployed services. Integration tests opt in via mocks.
for flag in ("RAJYA_LIVE_VALIDATION", "SARATHI_LIVE_ENFORCEMENT", "CORE_LIVE_INTEGRATION",
             "BUCKET_LIVE_INTEGRATION", "INSIGHTFLOW_LIVE_INTEGRATION"):
    os.environ[flag] = "false"
