"""The shared part `workspace_shared.paper_semanticscholar` (copied into python/workspace_shared
by tools/sync_shared.py). This name stays so `import semanticscholar_client` keeps working; it IS
the shared module, so a test that patches it patches the code that runs.
_api_http is imported first: it hands the shared request code Corpus's
User-Agent, Settings keys and certificate choice."""
import sys

import _api_http  # noqa: F401  (configures workspace_shared.paper_http)
from workspace_shared import paper_semanticscholar as _shared

sys.modules[__name__] = _shared
