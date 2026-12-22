"""References read from a PDF's own text: the shared part
`workspace_shared.paper_refs` (copied into python/workspace_shared by
tools/sync_shared.py). This name stays so `import extract_references_pdf`
keeps working; it IS the shared module, so a test that patches it patches
the code that runs."""
import sys

from workspace_shared import paper_refs as _shared

sys.modules[__name__] = _shared
