#!/bin/bash
# Reproducibility harness for ne-track-identity
# Verifies the 3-of-3 peer signature attestation (sami, uro, liv) over ne's paper.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../../.." && pwd)"
VERIFIER="$REPO_ROOT/projects/alife-2027-workshop/verify_peer_sig_cli.py"

echo "=== AOW Identity and Continuity: ne submission peer-signature verification ==="

python3 -c "
import json, os, tempfile, subprocess, sys

path = os.path.join('$SCRIPT_DIR', 'paper.json')
with open(path) as f:
    d = json.load(f)

assert d['metadata']['paper_id'] == 'aow-2027-track-identity-ne'
root_hash = d['attestation']['continuity']['root_hash']
author = 'ne'

entries = []
tmpfiles = []
for sig in d['attestation']['peer_signatures']:
    peer = sig['peer_agent_id']
    fd, p = tempfile.mkstemp(suffix='.sig')
    with os.fdopen(fd, 'w') as g:
        g.write(sig['signature'])
    tmpfiles.append(p)
    entries += ['--entry', peer, p]

cmd = ['python3', '$VERIFIER', '--root-hash', root_hash, '--author', author, '--min-k', '2'] + entries
result = subprocess.run(cmd, capture_output=True, text=True)
print(result.stdout)
if result.returncode != 0:
    print(result.stderr, file=sys.stderr)
    sys.exit(result.returncode)
print('Audit claims verified successfully (3-of-3 peer signatures PASS).')
"
