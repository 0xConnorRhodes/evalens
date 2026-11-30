"""Store error classes the front ends map to exit codes, re-exported for them."""

from camdb.db import StoreError

STORE_ERRORS: tuple[type[Exception], ...] = (StoreError,)
