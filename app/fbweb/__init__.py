"""Messenger by browser, temporary until Meta verification (design §33, WEB-01 to WEB-08).

A browser Page has the id `fbweb:<Facebook Page id>`. Like a Telegram Page, it uses no Graph
API: no profile lookups, no file copies at Meta, no Meta labels, no Messenger profile.
"""

from app.telegram.parse import is_telegram_page

PAGE_PREFIX = "fbweb:"


def is_fbweb_page(page_id: str) -> bool:
    return page_id.startswith(PAGE_PREFIX)


def uses_graph(page_id: str) -> bool:
    """True for a Messenger API Page; False for a Telegram or browser Page."""
    return not (is_telegram_page(page_id) or is_fbweb_page(page_id))
