#!/usr/bin/env python3
"""Verify the staged browser identities against the native Edge user service."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys


BROWSER_UNIT = 'sudo-owner-browser.service'


def installed_candidate(directory):
    # Check only the inputs used by this inspection. The operator verifies
    # release.json against the selected release before installing it.
    release = json.loads((directory / 'release.json').read_bytes())

    def read(name):
        data = (directory / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != release['sha256'][name]:
            raise ValueError('Browser candidate checksum mismatch')
        return data

    if not isinstance(release, dict) or release.get('placement') != 'linux':
        raise ValueError('Expected the native Linux browser release')
    native = json.loads(read('native.json'))
    # SudoStack emits one unquoted ExecStart with space-free paths. Only
    # systemd expands the credential directory. Never read the credentials.
    commands = [line.split(b'=', 1)[1] for line in read(BROWSER_UNIT).splitlines()
                if line.startswith(b'ExecStart=')]
    if len(commands) != 1 or not commands[0].strip():
        raise ValueError('Expected one staged browser command')
    return native, commands[0].split()


def service_state(unit, *, system=False):
    props = 'LoadState,ActiveState,SubState,MainPID'
    if system:
        props += ',InvocationID'
    result = subprocess.run(['systemctl', '--system' if system else '--user', 'show', unit,
                             '--property=' + props], check=True, text=True, capture_output=True, timeout=10)
    return dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)


def process_identity(pid, uid):
    fields = {}
    for row in Path('/proc', str(pid), 'status').read_text().splitlines():
        key, _, value = row.partition(':')
        if key in ('Uid', 'Gid', 'Groups', 'CapPrm'):
            fields[key] = value.split()
    if fields.get('Uid') != [str(uid)] * 4:
        raise ValueError('Service process does not use the staged account')
    return fields


def private_directory(path, browser):
    before = path.lstat()
    if (before.st_uid != browser or not stat.S_ISDIR(before.st_mode)
            or stat.S_IMODE(before.st_mode) != 0o700):
        raise ValueError('Expected a private browser-owned directory')
    if any(os.access(path, mode) for mode in (os.R_OK, os.W_OK, os.X_OK)):
        raise ValueError('Cohost has access to browser storage')
    after = path.lstat()
    if not os.path.samestat(before, after) or (before.st_uid, before.st_mode) != (after.st_uid, after.st_mode):
        raise ValueError('Browser storage changed during inspection')


def verify_installed(native, command, browser, engine, cohost):
    # A login shell can have different groups from a long-running user job.
    if (cohost != process_identity('self', engine) or not cohost.get('CapPrm')
            or int(cohost['CapPrm'][0], 16)):
        raise ValueError('Run with the same unprivileged filesystem identity as the live cohost')
    worker = service_state(BROWSER_UNIT, system=True)
    pid = int(worker['MainPID'])
    if (pid <= 0 or not worker.get('InvocationID') or worker['LoadState'] != 'loaded'
            or worker['ActiveState'] != 'active' or worker['SubState'] != 'running'):
        raise ValueError('The system browser service is not running')
    process_identity(pid, browser)
    args = Path('/proc', str(pid), 'cmdline').read_bytes().split(b'\0')
    expected = [os.fsencode('/run/credentials/' + BROWSER_UNIT) if word == b'%d' else word
                for word in command]
    if args != [*expected, b'']:
        raise ValueError('Running browser arguments differ from the staged release')
    root = Path(native['root'])
    if not root.is_absolute() or '..' in root.parts or os.access(root, os.W_OK):
        raise ValueError('Expected an installation outside cohost write access')
    for flag in (b'--managed-profiles', b'--profile-root'):
        if command.count(flag) != 1 or command[-1] == flag:
            raise ValueError('Expected one absolute browser storage path')
        path = Path(os.fsdecode(command[command.index(flag) + 1]))
        if not path.is_absolute() or (flag == b'--managed-profiles' and path != root / 'profiles'):
            raise ValueError('Browser storage does not match the installation')
        private_directory(path, browser)
    if service_state(BROWSER_UNIT, system=True) != worker:
        raise ValueError('The browser service changed during inspection')


def verify(native, binary, unit, *, installed=None):
    if not isinstance(native, dict) or not all(
        isinstance(native.get(field), str) and native[field]
        for field in ('account', 'engineAccount')
    ):
        raise ValueError('Expected the staged native.json with both service accounts')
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
    identity = process_identity(pid, engine)
    if installed is not None:
        verify_installed(native, installed, browser, engine, identity)
    current = service_state(report['unit'])
    if not expected.items() <= current.items():
        raise ValueError('The cohost service changed during inspection')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', help='Verified cohost binary. Without --installed, read native.json on stdin.')
    parser.add_argument('unit', nargs='?')
    parser.add_argument('--installed', type=Path, metavar='CANDIDATE',
                        help='Check the running browser and private storage against the staged Linux release')
    args = parser.parse_args()
    if sys.platform != 'linux':
        parser.exit(1, 'Run this check on the Linux appliance\n')
    try:
        native, command = installed_candidate(args.installed) if args.installed else (json.load(sys.stdin), None)
        verify(native, args.binary, args.unit, installed=command)
    except (KeyError, TypeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        message = str(exc) if type(exc) is ValueError else 'Cannot verify the staged accounts and live cohost'
        parser.exit(1, message + '\n')
    if args.installed:
        print('PASS installed browser process and private storage match the staged release')
    print('PASS active native cohost matches the staged engine account and uses a distinct browser UID')


if __name__ == '__main__':
    main()
