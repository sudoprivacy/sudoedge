#!/usr/bin/env python3
"""Verify the staged browser identities against the native Edge user service."""
import argparse
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys


def verify(native, binary, unit):
    if not isinstance(native, dict) or not all(
        isinstance(native.get(field), str) and native[field]
        for field in ('account', 'engineAccount')
    ):
        raise ValueError('Supply the staged native.json on stdin')
    browser = pwd.getpwnam(native['account']).pw_uid
    engine = pwd.getpwnam(native['engineAccount']).pw_uid
    if not browser or not engine or browser == engine:
        raise ValueError('Browser and cohost need distinct non-root accounts')
    if os.getresuid() != (engine,) * 3:
        raise ValueError('Run this check as the staged cohost user')

    # Delegate executable provenance, state paths and unit selection to the
    # pinned deployment action. Never inherit an install or stage request.
    command = ['bash', str(Path(__file__).with_name('install-cohost.sh')), binary]
    if unit is not None:
        command.append(unit)
    result = subprocess.run(command, check=True, text=True, capture_output=True, timeout=45,
                            env={**os.environ, 'SUDOEDGE_DEPLOY_COMMAND': 'inspect'})
    report = json.loads(result.stdout)
    if (report.get('status') != 'inspected' or report.get('sameBinaryRunning') is not True
            or report.get('stateBindingVerified') is not True):
        raise ValueError('The running cohost must match the pinned binary and state paths')

    service = report['existingService']
    pid = int(service['MainPID'])
    expected = {'LoadState': 'loaded', 'ActiveState': 'active', 'SubState': 'running',
                'MainPID': str(pid)}
    if pid <= 0 or not expected.items() <= service.items():
        raise ValueError('The selected cohost service is not running')
    # Check real, effective, saved and filesystem UIDs on the process itself.
    status = Path('/proc', str(pid), 'status').read_text()
    uids = [line.split()[1:] for line in status.splitlines() if line.startswith('Uid:')]
    if uids != [[str(engine)] * 4]:
        raise ValueError('The live cohost process does not use the staged engine account')
    state = subprocess.run(['systemctl', '--user', 'show', report['unit'],
                            '--property=' + ','.join(expected)],
                           check=True, text=True, capture_output=True, timeout=10)
    current = dict(line.split('=', 1) for line in state.stdout.splitlines() if '=' in line)
    if not expected.items() <= current.items():
        raise ValueError('The cohost service changed during inspection')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary')
    parser.add_argument('unit', nargs='?')
    args = parser.parse_args()
    if sys.platform != 'linux':
        parser.exit(1, 'Run this check on the Linux appliance\n')
    try:
        verify(json.load(sys.stdin), args.binary, args.unit)
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as exc:
        message = str(exc) if type(exc) is ValueError else 'Cannot verify the staged accounts and live cohost'
        parser.exit(1, message + '\n')
    print('PASS active native cohost matches the staged engine account and uses a distinct browser UID')


if __name__ == '__main__':
    main()
