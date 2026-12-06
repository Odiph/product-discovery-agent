"""Where the banner's and the tray's "star" and "feedback" lead.

Both point at the PUBLIC repository, whichever checkout is running: the
public one is where people star the project and open issues. Feedback goes to
a new GitHub issue rather than an email address, so nobody's address is ever
shown on screen.
"""

from __future__ import annotations

import logging
import webbrowser
from typing import Callable

logger = logging.getLogger(__name__)

REPO_URL = "https://github.com/Odiph/product-discovery-agent"
FEEDBACK_URL = REPO_URL + "/issues/new"


def open_url(url: str, *, opener: "Callable[[str], object]" = webbrowser.open) -> bool:
    """Opens `url` in the default browser. A link is a courtesy, so this never
    raises: no browser, a refusing shell, or an opener that declines all come
    back as False with a warning in the log."""
    try:
        opened = opener(url)
    except Exception as exc:  # noqa: BLE001 -- a link must never take the overlay down
        logger.warning("could not open a link error_type=%s", type(exc).__name__)
        return False
    if opened is False:
        logger.warning("the browser did not open a link")
        return False
    return True
