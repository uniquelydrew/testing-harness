"""Automation harness.

The package defaults to a synthetic, local-only reference backend. Protected-system
execution is intentionally opt-in and implemented behind a separate backend.
"""

__version__ = "0.5.2"

# Desktop locator patching is installed at the desktop/component composition
# boundary (rather than package import) so headless runtime imports do not load
# AT-SPI or Java accessibility adapters.
