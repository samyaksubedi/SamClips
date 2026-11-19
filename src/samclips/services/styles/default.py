"""
styles/default.py — the built-in fallback template ("viral shorts" default) + lookup helper.

The defaults themselves are the field defaults in styles/schemas.py. Layered lookup
(niche / creator) lives in styles/store.py; get_template() here just forwards to it so older
code keeps working.
"""

from samclips.services.styles.schemas import StyleTemplate
from samclips.services.styles.store import get_template as _layered

# Plain default (no layers)
DEFAULT_TEMPLATE = StyleTemplate(name="default")


def get_template(niche: str | None = None, creator: str | None = None) -> StyleTemplate:
    """Template for a video: defaults ← niche layer ← creator layer (see styles/store.py)."""
    return _layered(niche, creator)
