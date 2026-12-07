#!/usr/bin/env bash
# Nuvo Simplese Node Server — install script.
#
# All Python dependencies are in the standard library (asyncio).
# udi_interface is provided by the PG3x framework on the eisy host.
set -euo pipefail

# Nothing to install. The script must succeed for PG3x to mark install complete.
echo "nuvo-polyglot-v3: no external dependencies to install"
exit 0
