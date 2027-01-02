# Edge egress deployment

This profile configures the external `/cloud-model` mount in **redact** mode
and starts DLP **disabled**. Enable it through Moss's egress policy UI/API.
The local GPU `/model` mount is excluded. Keep their Router credentials and
provider groups separate so a failed local model cannot fall back to a cloud
account with the original prompt.

The analyzer runs on the box at `http://127.0.0.1:59080`; its shared image and
business-policy handling come from
[sudostack](https://github.com/sudoprivacy/sudostack/tree/main/security/egress-gate).
The profile contains no customer values. Configure protected terms, public
company exceptions and whole-record markers in Moss after deployment.

Install `egress-policy.json` as `/etc/sudo/egress-policy.json` and merge
`moss-egress.json` into the current local Moss configuration. For a host cohost,
also set `egressGate.localPolicyFile` to the controller-owned policy file and
`egressGate.localOrganizationId` to the box's actual Moss organization ID.
Both values are required together. The cohost reads that file through
`NEXUS_EGRESS_GATE_CONFIG`; the agent must have read access only.
For Kubernetes owner runtimes, the shared SDK projects the file read-only.

The bootstrap policy seeds fresh Moss storage. Use its **Data egress
protection** page or authenticated settings API for subsequent changes.
The page distinguishes saved and applied revisions. This profile requires a
runtime with the native live-policy service; it does not upgrade a running
binary by itself.

## Local and cloud model selection

Once a compatible Moss and both native model routes are installed, merge
`cohost-model-routing.json` into the current Moss configuration. Build the
native `sudocode.json` and backend configuration through sudostack's shared
`buildCohostModelConfiguration`; use the actual Moss provider IDs as alias
prefixes. For example:

| Moss selection / native alias | Native mount | Router account |
|---|---|---|
| `box-gpu:qwen3-30b` | `/model` | local group only |
| `box-cloud:qwen3-30b` | `/cloud-model` | external group only |

Both aliases may map to the same upstream model ID. Moss retains the provider
prefix when starting the native execution and changing models within that
provider. The engine sends the raw model ID upstream using that route's
credential. A provider switch requires a new session. Qualify an undeclared
alias too: it must refuse without selecting either account.

The routing fragment depends on Moss's provider-qualified cohost support; it
does not create mounts, replace running services or refresh Router credentials.
Use the pinned shared deployment selection and existing-session qualification
in [COHOST_UPGRADE.md](../docs/COHOST_UPGRADE.md). Keep the existing owner, Agent,
history, model-route recovery and private cold checkpoint. Deploy the policy
through a parent directory mounted read-only for the agent; mode 0600 under
the same host user does not provide that isolation.

The candidate [shared provider-route acceptance](https://github.com/sudoprivacy/sudostack/pull/96)
checks local and external accounts against a real native cohost with a synthetic
model upstream. Actual DGX policy activation, real GPU/cloud requests and
restart recovery remain deployment acceptance; the profile is not evidence
that those services already enforce the policy.

Acceptance must prove raw local-GPU input, redacted cloud input, refused
analyzer failure, on/off changes without a cohost restart and recovery after
Moss/cohost/box restart. A2A and artifact export need their own configured
mounts and real acceptance; the empty list does not imply coverage.

## Container execution placement

The exact-pinned shared checkpoint and selection actions support a non-root
execution container under the existing user service. The system Docker service
hosts its verified gVisor runtime; the appliance adapter supplies the image,
native persistent paths, controller-owned policy directory and loopback network
selection. Keep GPUStack and new-api outside the agent's filesystem sandbox.
Give the agent its own writable home. Keep the policy under an immutable root
parent, with no overlapping writable bind source or destination. The shared
placement gate rejects those aliases before starting a container.

An existing-product selection version may include the shared `container` pin:
immutable ID, image digest, runtime, non-root user, network mode, deployment
label, actual init executable digest and every bind mount's read-only mode.
Use a separately staged, checksummed Docker client as the host launcher. The
shared preparer preserves startup/readiness hooks, attaches to that exact ID,
and stops it before cold copying. An overriding stop drop-in requires explicit
adaptation. Source/identity/data paths remain part of the private product plan.

This prepares placement only. A stopped candidate must pass runtime, policy
read-only/atomic-update, original-session and model acceptance before the Box
can claim gVisor or cloud DLP deployment. Future UI changes belong in Mosswork;
the existing Moss policy management API and native Nexus enforcement remain
the shared control and execution contracts.

## Owner browser on a native Edge appliance

The [site profile](owner-browser.json) stages one local browser service for
the native Linux cohost. Systemd runs it under its own account with private
credentials and persistent profiles. Chrome and Xvfb start on demand.
This profile applies only to native execution. Container installations
require a verified private path to their own worker before enabling tools.
Never publish a host debugging port or mount a browser home into the engine.

Use one SudoStack source checkout for the cohost and browser. Set
`SUDOSTACK_DEPLOY_ROOT` to an absolute path at the commit in the
[appliance lock](../scripts/sudostack.lock.json). The [browser site
profile](owner-browser.json) mirrors that commit for the shared staging
tool. When updating the lock, copy its `commit` value to `sudostack` in
the site profile. The appliance tests check that the two agree, even
when the checkout has no history. The installed action bundle alone
does not contain the Git checkout needed for staging.

Follow `packages/user-runtime/README.md` in that checkout. Use the
intended Enterprise release commit and a new output directory. Check
both commits in `release.json` before installing the candidate.
Staging leaves services and credentials untouched.

For a local worker check, run this command from the repository root.
For an Enterprise controller on a different host, append
`--controller-ip "$EDGE_PRIVATE_IP"` **when staging**. Use the appliance's
private management address. Provision the controller TLS directory and
restrict access as specified in the pinned native runtime contract. The
default command serves loopback only. Keep the Agent listener on loopback
in both cases.

```sh
# Replace browser and agent with the two installed service users.
python3 "$SUDOSTACK_DEPLOY_ROOT/tools/deploy/owner_browser.py" --site profiles/owner-browser.json \
  --enterprise "$ENTERPRISE" --revision "$REVISION" --target linux \
  --root /opt/owner-browser --account browser --engine-account agent --output edge-candidate
```

Before activation, run this read-only check **as the local cohost user**.
Use the [existing cohost source, executable digest, state paths and locked
deployment action](../docs/SETUP.md) for this appliance.
Supply the optional user service name if it differs from `sudoedge-cohost`.

```sh
python3 -IB scripts/verify-browser-cohost.py /path/to/verified/nexusd-cohost \
  < edge-candidate/native.json
```

The check requires a running native cohost with matching executable bytes,
state paths and process UIDs. It rejects a shared browser UID and a service
change during inspection. It neither installs nor restarts the cohost.
Repeat it after changing accounts or replacing the unit.

Install the pinned SDK into the candidate venv along with the browser,
fonts and Xvfb. Check the unpacked adapter outside the source tree.
Run `"$VENV/bin/python3" -Es "$CANDIDATE/adapter/container_serve.py" --help`
before changing the live unit. A missing import means the release is incomplete.
Provision the two credential files separately, then check the unit with the
appliance's `systemd-analyze verify`. The Linux candidate includes
`checks/verify_control.py` and `checks/verify_profile.py` from the same
Enterprise revision as the worker. Follow **Verify a native Linux browser**
in the pinned SudoStack runtime README on a disposable systemd host.
Check the task counters with two active profiles and confirm the engine
user cannot read either profile or the worker credentials. Repeat the
profile check after a full service stop and start.

After both native units start, repeat the check with the verified Linux
candidate. Run it as the cohost user, with the same groups and no permitted
capabilities. Supply a read-only copy of the three non-secret files
`release.json`, `native.json` and `sudo-owner-browser.service` in the candidate
directory. Keep the original installation and its permissions intact.

```sh
python3 -IB scripts/verify-browser-cohost.py /path/to/verified/nexusd-cohost \
  --installed edge-candidate
```

This repeats the cohost inspection, checks the active system worker's UID
and command against the candidate, and checks both the persistent profile
directory and temporary session directory. Each must be owned by the browser
user, mode 0700, and inaccessible to the engine. The check uses directory
metadata only. A missing directory, hidden process metadata or a changed
service cannot pass. Repeat after each upgrade or restart. This check does
not verify the contents of the installed SDK or replace the functional
browser and credential checks above.

### Verify the Enterprise workstation on a disposable appliance

Use the Enterprise release's `deploy/sudocode/README.md` for ACP enrollment.
When one Edge Nexus both issues the session identity and runs the cohost,
set `runtime` to `cohost`, use its `issuer_endpoint` and omit
`runtime_endpoint`. The latter selects a separately certified owner runtime.
Never remove it from a split deployment to work around a failed connection.

Install the [model recovery hook](../docs/SETUP.md#restore-nexus-model-mounts)
on the **same user unit** that passed inspection. A running cohost and a
working viewer alone do not demonstrate that the next ACP turn can run.

1. Open two Agent conversations in Enterprise. Take over A's live view.
   Check that A cannot switch tabs or send input while B can still operate
   its own page. Return control explicitly and verify a fresh observation.
2. Close both browser sessions, keeping the workstation pages open. Restart
   the two test services. Verify a successful model mount in the current
   cohost invocation and rerun `--installed`.
3. Continue B, then A, in the original conversations. Each must complete
   a new browser action with its own history and login marker. Verify that
   the native session IDs are unchanged and both browser leases are new.
4. Revoke the test controller's trust. Check that its old certificate fails
   even with a valid host token, and that the newly trusted controller still
   needs the token. The browser service can restart without restarting Nexus.
