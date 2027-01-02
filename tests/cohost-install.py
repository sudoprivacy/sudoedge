"""Run the shared actual-process regressions through the appliance adapter."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT/'scripts/sudostack.lock.json').read_text())
STACK = Path(os.environ['SUDOSTACK_DEPLOY_ROOT']).resolve()
TEST = STACK/LOCK['testPath']
assert hashlib.sha256(TEST.read_bytes()).hexdigest() == LOCK['testSha256'], 'Shared test source differs from the locked producer'
spec = importlib.util.spec_from_file_location('shared_cohost_tests', TEST)
shared = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shared)


class EdgeCohostTests(shared.CohostTests):
    def test_checkpoint_entry_and_both_locked_dependencies(self):
        command = [sys.executable, str(ROOT/'scripts/stack-action.py'), 'checkpoint', '--help']
        actual = subprocess.run(command, env={**self.environment,'SUDOSTACK_DEPLOY_ROOT':str(STACK)}, capture_output=True,text=True,timeout=15)
        self.assertEqual(actual.returncode, 0, actual.stderr)
        self.assertIn('Cold checkpoint', actual.stdout)
        fake = self.root/'changed-stack/tools/deploy'
        fake.mkdir(parents=True)
        (fake/'cohost.py').write_bytes((STACK/LOCK['path']).read_bytes())
        (fake/'checkpoint.py').write_text('raise RuntimeError("must not execute")')
        changed = subprocess.run(command, env={**self.environment,'SUDOSTACK_DEPLOY_ROOT':str(fake.parents[1])},capture_output=True,text=True,timeout=15)
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn('does not match the pinned source',changed.stderr)
        self.assertNotIn('must not execute',changed.stderr)

    def test_tampered_shared_action_is_rejected_before_execution(self):
        fake = self.root/'changed-stack/tools/deploy'
        fake.mkdir(parents=True)
        (fake/'cohost.py').write_text('raise RuntimeError("must not execute")')
        result = subprocess.run([os.sys.executable,str(ROOT/'scripts/stack-action.py'),'--help'],
                                env={**self.environment,'SUDOSTACK_DEPLOY_ROOT':str(fake.parents[1])},
                                capture_output=True,text=True,timeout=15)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('does not match the pinned source',result.stderr)
        self.assertNotIn('must not execute',result.stderr)

    def invoke(self, command='install', *, browser=None, **overrides):
        values = {'binary':str(self.binary), 'sha256':self.sha, 'source':shared.COMMIT,
                  'unit':'test-cohost', 'bind':'127.0.0.1:22141', 'zone':'test-zone',
                  'root':str(self.root/'state'), 'config':str(self.root/'config'),
                  'install-root':str(self.root/'versions')}
        values.update(overrides)
        names = {'sha256':'SHA256', 'source':'SOURCE', 'bind':'BIND_ADDR', 'zone':'CLUSTER',
                 'root':'ROOT', 'config':'CONFIG_HOME', 'install-root':'INSTALL_ROOT'}
        environment = {**self.environment, 'SUDOSTACK_DEPLOY_ROOT':str(STACK),
                       'SUDOEDGE_DEPLOY_COMMAND':command,
                       **{'SUDOEDGE_COHOST_'+target:values[key] for key,target in names.items()}}
        if browser is None:
            argv = ['bash', str(ROOT/'scripts/install-cohost.sh')]
            data = None
        else:
            argv = [sys.executable, str(ROOT/'scripts/verify-browser-cohost.py')]
            data = json.dumps(browser)
        return subprocess.run([*argv, values['binary'], values['unit']], input=data,
                              env=environment, capture_output=True, text=True, timeout=15)

    def test_browser_preflight_inspects_the_running_engine_without_installing(self):
        import pwd
        if os.geteuid() == 0:
            self.skipTest('Requires a non-root cohost user')
        owner = pwd.getpwuid(os.geteuid()).pw_name
        other, third = [u.pw_name for u in pwd.getpwall() if u.pw_uid not in (0, os.geteuid())][:2]
        native = {'account': other, 'engineAccount': owner}
        state = self.root/'service.json'
        # The ambient deployment action is install. Preflight must force inspect,
        # including when nothing has been installed yet.
        self.assertNotEqual(self.invoke(browser=native).returncode, 0)
        self.assertFalse(state.exists())
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        info = json.loads(state.read_text())
        info['SubState'] = 'running'
        state.write_text(json.dumps(info))
        original = state.read_bytes()
        checked = self.invoke(browser=native)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertIn('PASS', checked.stdout)
        self.assertNotIn(str(self.root), checked.stdout + checked.stderr)
        for bad in (dict(native, account=owner), dict(native, engineAccount=third),
                    dict(native, account='root'), dict(native, account='no-such-browser-77'),
                    dict(native, engineAccount=None), [], {}):
            with self.subTest(identity=bad):
                self.assertNotEqual(self.invoke(browser=bad).returncode, 0)
        self.assertNotEqual(self.invoke(browser=native, root=str(self.root/'other')).returncode, 0)
        self.assertNotEqual(self.invoke(browser=native, sha256='0'*64).returncode, 0)
        self.assertEqual(state.read_bytes(), original)
        state.write_text(json.dumps(dict(info, SubState='stop-sigterm')))
        self.assertNotEqual(self.invoke(browser=native).returncode, 0)

        # The pinned inspector sees the original service. Its manager reports
        # a replacement on the next query, even while the old PID is alive.
        state.write_bytes(original)
        with (self.commands/'systemctl').open('a') as script:
            script.write('''
if 'show' in args and info['MainPID'] != '0':
 state.write_text(json.dumps(dict(info, MainPID='0')))
''')
        try:
            changed = self.invoke(browser=native)
            self.assertNotEqual(changed.returncode, 0)
            self.assertIn('changed during inspection', changed.stderr)
        finally:
            state.write_bytes(original)


checkpoint_test = STACK/LOCK['checkpointTestPath']
assert hashlib.sha256(checkpoint_test.read_bytes()).hexdigest() == LOCK['checkpointTestSha256']
sys.path.insert(0, str(checkpoint_test.parent))
checkpoint_spec = importlib.util.spec_from_file_location('shared_checkpoint_tests', checkpoint_test)
checkpoint_shared = importlib.util.module_from_spec(checkpoint_spec)
checkpoint_spec.loader.exec_module(checkpoint_shared)


class EdgeCheckpointTests(checkpoint_shared.CheckpointTests):
    pass


configuration_test = STACK/LOCK['configurationTestPath']
assert hashlib.sha256(configuration_test.read_bytes()).hexdigest() == LOCK['configurationTestSha256']
configuration_spec = importlib.util.spec_from_file_location('shared_configuration_tests', configuration_test)
configuration_shared = importlib.util.module_from_spec(configuration_spec)
configuration_spec.loader.exec_module(configuration_shared)


class EdgeConfigurationTests(configuration_shared.ConfigurationTests):
    pass


endpoint_test = STACK/LOCK['qualificationEndpointTestPath']
assert hashlib.sha256(endpoint_test.read_bytes()).hexdigest() == LOCK['qualificationEndpointTestSha256']
endpoint_spec = importlib.util.spec_from_file_location('shared_endpoint_tests', endpoint_test)
endpoint_shared = importlib.util.module_from_spec(endpoint_spec)
endpoint_spec.loader.exec_module(endpoint_shared)


class EdgeQualificationEndpointTests(endpoint_shared.EndpointTests):
    pass


product_test = STACK/LOCK['productQualificationTestPath']
assert hashlib.sha256(product_test.read_bytes()).hexdigest() == LOCK['productQualificationTestSha256']
product_spec = importlib.util.spec_from_file_location('shared_product_tests',product_test)
product_shared = importlib.util.module_from_spec(product_spec)
product_spec.loader.exec_module(product_shared)


class EdgeProductQualificationTests(product_shared.ProductQualificationTests):
    def test_locked_product_entry_and_tampered_native_boundary(self):
        command = [sys.executable,str(ROOT/'scripts/stack-action.py'),'product','--help']
        environment = {**os.environ,'SUDOSTACK_DEPLOY_ROOT':str(STACK)}
        result = subprocess.run(command,env=environment,capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('Run the pinned product producer',result.stdout)
        fake = self.home/'changed-shared'
        for key in ['path','checkpointPath','configurationPath','selectionPath','productQualificationPath']:
            relative = Path(LOCK[key])
            target = fake/relative
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes((STACK/relative).read_bytes())
        (fake/LOCK['productQualificationPath']).write_text('raise RuntimeError("must not execute")')
        result = subprocess.run(command,env={**environment,'SUDOSTACK_DEPLOY_ROOT':str(fake)},
            capture_output=True,text=True,timeout=15)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('does not match the pinned source',result.stderr)
        self.assertNotIn('must not execute',result.stderr)


operation_test = STACK/LOCK['deviceOperationTestPath']
assert hashlib.sha256(operation_test.read_bytes()).hexdigest() == LOCK['deviceOperationTestSha256']
operation_spec = importlib.util.spec_from_file_location('shared_device_operation_tests',operation_test)
operation_shared = importlib.util.module_from_spec(operation_spec)
operation_spec.loader.exec_module(operation_shared)


class EdgeDeviceOperationTests(operation_shared.DeviceOperationTests):
    def test_installed_operation_entry_and_changed_implementation_refusal(self):
        command = [sys.executable,str(ROOT/'scripts/stack-action.py'),'operation','--help']
        environment = {**os.environ,'SUDOSTACK_DEPLOY_ROOT':str(STACK)}
        result = subprocess.run(command,env=environment,capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('inspect,submit,query,execute',result.stdout)
        fake = self.home/'changed-shared'
        for key in ['path','checkpointPath','configurationPath','selectionPath',
                    'productQualificationPath','deviceOperationPath']:
            relative = Path(LOCK[key])
            target = fake/relative
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes((STACK/relative).read_bytes())
        (fake/LOCK['deviceOperationPath']).write_text('raise RuntimeError("must not execute")')
        result = subprocess.run(command,env={**environment,'SUDOSTACK_DEPLOY_ROOT':str(fake)},
            capture_output=True,text=True,timeout=15)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('does not match the pinned source',result.stderr)
        self.assertNotIn('must not execute',result.stderr)
        self.assertEqual(self.fixture.calls,[])



browser_spec = importlib.util.spec_from_file_location('browser_check', ROOT/'scripts/verify-browser-cohost.py')
browser_check = importlib.util.module_from_spec(browser_spec)
browser_spec.loader.exec_module(browser_check)


class BrowserStagingTests(unittest.TestCase):
    def test_browser_site_uses_the_appliance_checkout(self):
        # Appliance CI checks out just the locked commit. A historic pin can
        # appear to work on a developer machine with the full Git history.
        profile = json.loads((ROOT/'profiles/owner-browser.json').read_text())
        self.assertEqual(profile, {'sudostack': LOCK['commit'], 'placements': ['linux']})
        self.assertTrue((STACK/'tools/deploy/owner_browser.py').is_file())


class InstalledBrowserTests(unittest.TestCase):
    command = (b'/opt/worker/venv/bin/python3 -E -s /opt/worker/adapter/container_serve.py '
               b'--managed-profiles /opt/worker/profiles --native-accounts browser agent '
               b'--credential-directory %d --profile-root /run/sudo-owner-browser --temporary-sessions')
    active = dict(LoadState='loaded', ActiveState='active', SubState='running', MainPID='21', InvocationID='a')
    identity = dict(Uid=['321'] * 4, Gid=['322'] * 4, Groups=['322'], CapPrm=['0'])

    def test_binds_both_files_to_linux_release(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            files = {'native.json': b'{"root":"/opt/worker"}',
                     browser_check.BROWSER_UNIT: b'[Service]\nExecStart=' + self.command + b'\n'}
            sums = {name:hashlib.sha256(data).hexdigest() for name, data in files.items()}
            (root/'release.json').write_text(json.dumps({'placement':'linux', 'sha256':sums}))
            for name, data in files.items():
                (root/name).write_bytes(data)
            native, command = browser_check.installed_candidate(root)
            self.assertEqual(command, self.command.split())
            self.assertEqual(native['root'], '/opt/worker')
            for name, data in files.items():
                (root/name).write_bytes(data + b' ')
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'checksum'):
                    browser_check.installed_candidate(root)
                (root/name).write_bytes(data)

    def check(self, *, after=None, actual=None, cohost=None):
        live = (actual or self.command).replace(b'%d', b'/run/credentials/sudo-owner-browser.service')
        with (patch.object(browser_check, 'service_state', side_effect=[self.active, after or self.active]),
              patch.object(browser_check, 'process_identity', return_value=self.identity) as identity,
              patch.object(Path, 'read_bytes', return_value=b'\0'.join(live.split()) + b'\0'),
              patch.object(os, 'access', return_value=False),
              patch.object(browser_check, 'private_directory') as private):
            browser_check.verify_installed({'root':'/opt/worker'}, self.command.split(), 900, 321,
                                           cohost or self.identity)
            identity.assert_any_call(21, 900)
            private.assert_any_call(Path('/opt/worker/profiles'), 900)
            private.assert_any_call(Path('/run/sudo-owner-browser'), 900)

    def test_checks_both_roots_and_rejects_drift(self):
        self.check()
        for change in [dict(after=dict(self.active, InvocationID='b')), dict(after=dict(self.active, MainPID='25')),
                       dict(actual=self.command.replace(b'/opt/worker/profiles', b'/tmp/other')),
                       dict(actual=self.command.replace(b'/run/sudo-owner-browser', b'/tmp/other')),
                       dict(cohost=dict(self.identity, Groups=['322', '1000']))]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check(**change)

    def test_access_check_requires_a_stable_private_directory_and_never_lists_it(self):
        import stat
        from types import SimpleNamespace
        path = Path('/opt/worker/profiles')

        def info(inode=1, mode=stat.S_IFDIR | 0o700, uid=900):
            return SimpleNamespace(st_dev=1, st_ino=inode, st_mode=mode, st_uid=uid)

        with (patch.object(Path, 'lstat', return_value=info()) as meta,
              patch.object(os, 'access', return_value=False) as access,
              patch.object(Path, 'iterdir', side_effect=AssertionError)):
            browser_check.private_directory(path, 900)
            for right in (os.R_OK, os.W_OK, os.X_OK):
                access.side_effect = lambda _, mode: mode == right
                with self.subTest(right=right), self.assertRaisesRegex(ValueError, 'access'):
                    browser_check.private_directory(path, 900)
            access.side_effect = None
            for changed in (info(mode=stat.S_IFDIR | 0o750), info(mode=stat.S_IFLNK | 0o700), info(uid=321)):
                meta.return_value = changed
                with self.assertRaisesRegex(ValueError, 'private'):
                    browser_check.private_directory(path, 900)
            meta.side_effect = [info(), info(inode=8)]
            with self.assertRaisesRegex(ValueError, 'changed'):
                browser_check.private_directory(path, 900)


if __name__ == '__main__':
    unittest.main()
