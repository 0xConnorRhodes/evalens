"""Store error classes the front ends map to exit codes, re-exported for them."""

from evalens.db import StoreError

STORE_ERRORS: tuple[type[Exception], ...] = (StoreError,)
