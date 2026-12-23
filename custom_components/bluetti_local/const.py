"""Constants for Bluetti Local."""

DOMAIN = "bluetti_local"
NAME_PREFIXES = ("EL300", "AORA300")
UPDATE_SECONDS = 15
SCAN_MINUTES = 15

# When polls keep failing, try less often so a stuck proxy isn't hammered.
BACKOFF_AFTER_FAILURES = 4
BACKOFF_SECONDS = 60
# Press the restart button of the proxy the unit last connected through, once
# the link has been down this long, and not more often than RESTART_EVERY.
RESTART_AFTER_MINUTES = 10
RESTART_EVERY_MINUTES = 30
CONF_RESTART_BUTTONS = "proxy_restart_buttons"
# Longest one poll may take, connecting included, before it counts as failed.
POLL_TIMEOUT_SECONDS = 150
