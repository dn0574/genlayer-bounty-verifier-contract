#!/usr/bin/env bash
# Dry-run the contract inside GenLayer Studio's GenVM.
#
# No wallet, no transaction, no fee: gen_getContractSchemaForCode only loads the
# code in the GenVM of the network and returns the ABI it derives. A JSON
# "result" with a method list means the pinned runner and the API are right.
# An "execution failed" error instead means the header pin or the API is wrong;
# stderr and genvm_log come back inside the error's message string.
#
# Usage: scripts/dryrun_schema.sh [contract.py]
set -euo pipefail
cd "$(dirname "$0")/.."

CONTRACT="${1:-contracts/bounty_proof_verifier.py}"

PAYLOAD=$(python3 - "$CONTRACT" <<'PY'
import json
import sys

code = open(sys.argv[1], "rb").read()
print(json.dumps({
    "jsonrpc": "2.0",
    "id": 1,
    "method": "gen_getContractSchemaForCode",
    "params": ["0x" + code.hex()],
}))
PY
)

curl -s https://studio.genlayer.com/api \
  -H 'content-type: application/json' \
  --data "$PAYLOAD"
echo
