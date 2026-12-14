"""Shared pytest setup.

Pins the GenVM release that genlayer-test should load, so runs are reproducible
and a fresh GenVM release does not trigger a new 300 MB download. The contract's
own header then selects the runner hash (v0.4.0) inside that release.
"""

import os

os.environ.setdefault("GENVM_VERSION", "v0.6.0-rc14")
