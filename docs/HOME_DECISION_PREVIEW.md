# Single-lamp decision preview

An opt-in local chat model, `home-decision-9b`, projects the newest user turn onto the eight candidates of an already trained household decision checkpoint. The fixture contains one online simulated lamp, initially off for each turn. The response displays the original text, the chosen candidate, any proposed single-node power call, and `executed: false`. The worker has no network and no hardware credentials.

## Install on a provisioned Spark

Use the appliance deployment account. Supply the exported synthetic experiment used by the adjacent `local-decision-models` project, its pinned inference image already present on the box, and the provider from that project's `scripts/home_decision_provider.py`. Keep the model, fixture, row identifier and channel credentials outside Git.

```bash
python3 scripts/install-home-decision.py \
  --provider-file "$LDM_CHECKOUT/scripts/home_decision_provider.py" \
  --inference "$LDM_INFERENCE_ROOT" --fixture "$LDM_FIXTURE_ROOT" \
  --row-id "$SYNTHETIC_ROW_ID" --image "$INFERENCE_IMAGE_DIGEST"
```

The installer verifies the fixture against its experiment manifest and registers a local-only model channel on the existing Edge Router. The chat-specific Nexus mount projects optional tool declarations and the managed workspace prefix out before calling that channel. Forced tool calls are rejected. The chat envelope budget is 65,536 tokens, while the local classifier uses a separate 2,048-token scoring input. History, tool definitions and system instructions are excluded from the scoring input. No other model uses this projection.

The deployment account's user units keep the provider available independently of the temporary preview page. The worker loads the checkpoint on first use and releases idle weights after 15 minutes. The registration unit re-applies the owned channel, aliases and mount when Edge reprovisions the RAM-backed Router. Inspect `systemctl --user status sudoedge-home-decision*.service` to diagnose startup. The base appliance's login and local Router provisioning must succeed first.

## Browser check

Open the existing SudoWork WebUI. On **New task**, select **home-decision-9b** and allow the selection to finish saving before submitting. The deployed legacy welcome page stores its selection asynchronously. A client creating a session via its authenticated API can set the fully qualified `modelId` (`box-gpu:home-decision-9b`) on `POST /api/conversations` to pin it at creation. An existing verified conversation also retains its selected runtime.

Send `打开办公室的演示灯`. Check for `model: home-decision-9b`, the exact user text, `model_action: turn_on`, a proposal for the synthetic node and `executed: false`. Reload and verify the assistant message in history. The demo covers text, the fixed simulated lamp and an advisory response. Household preference updates, relative dimming, tool execution and real-device actions require separate capabilities.
