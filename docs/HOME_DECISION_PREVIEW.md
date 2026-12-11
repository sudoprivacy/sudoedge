# Single-lamp decision preview

The SudoWork model `home-decision-9b` scores the newest user turn locally. Power requests use the existing eight candidates and a simulated lamp initially off. Brightness requests use a lamp on at 40% and a separate four-choice question for the same checkpoint. Each turn previews one request. The worker has no network or hardware credentials.

## Install on a provisioned Spark

Use the appliance deployment account. Supply the exported synthetic experiment used by the adjacent `local-decision-models` project, its pinned inference image already present on the box, and the provider from that project's `scripts/home_decision_provider.py`. Keep the model, fixture, row identifier and channel credentials outside Git.

For repeated installations place `home_decision_provider.py` and `home_brightness_preview.py` together. Include the matching `home_room_selection.py` for an office installation. Stage this profile beside the exported assets, or at `~/.config/sudoedge/home-decision.json`. Replace the example values with the paths and digest supplied by the package owner. Relative paths resolve against the profile directory.

On a dedicated demo GPU, set `"idle_seconds": 0` in the profile to load the checkpoint before the service starts accepting requests and keep it resident. This requires a provider that implements zero retention as resident mode. Omitting the option preserves the provider default. The office worker reports checkpoint loading time separately from room inference.

For the validated Spark NF4 checkpoint, the profile also accepts `"expand_nf4": true` (explicit install option `--expand-nf4`). Use a provider that supports this option. It expands the loaded quantized weights to BF16 once at startup. In the office measurement the resident tensors used about 21 GiB, up from 8 GiB with the default layout. Leave the option off when that memory is needed elsewhere. Check a warm model request after the service restarts.

The Qwen3.5 JEV provider also accepts the optional profile field `"last_token_readout": true` or CLI flag `--last-token-readout`. It encodes the full request and projects the vocabulary at the final token for left-padded inputs of 900 tokens or more. Shorter requests use the ordinary vocabulary projection. Leave the field absent when using an older provider.

The optional `"prefill_graph": true` profile field or `--prefill-graph` enables CUDA graph replay for Qwen3.5 single-request prefill. Stage `home_prefill_graph.py` beside the matching provider, with `licenses/transformers-LICENSE.txt`. The worker checks the installed Transformers fallback implementation at startup. It captures the existing row operations on the first request for each supported shape and retains up to twelve captures per model instance. Measure both first-use and warm latency before enabling it on a new GPU.

A V4 office profile can set `"score_room_reads_together": true` with the matching room provider and both the purpose and member adapters. The model selects the registered target once for a read, then selects the requested contact, indicator or sensor reading when applicable. Omit the field to use the previous read sequence.

For Qwen3.5 JEV inference, `"choice_readout": true` or `--choice-readout` projects the last hidden state onto the active choice tokens. Stage `home_jev_choice_readout.py` beside a provider that supports the flag. The model still encodes the full scoring input and applies the trained decision head. Check decisions and warm timings against the same requests with the flag disabled.

```json
{
  "provider_file": "local-decision-models/scripts/home_decision_provider.py",
  "inference": "inference",
  "fixture": "synthetic-fixture",
  "row_id": "<fixture row>",
  "image": "sha256:<64 hex digits>"
}
```

Run `python3 scripts/install-home-decision.py --profile ./home-decision.json`. Add `--check` to validate the supplied assets without applying changes. The installer also accepts explicit arguments:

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

Send `打开办公室的演示灯`. Check for `model: home-decision-9b`, the exact user text, `model_action: turn_on`, a proposal for the synthetic node and `executed: false`. Reload and verify the assistant message in history.

For brightness, send `开始亮度测试` to allocate a fresh synthetic household at default +10. Send each line below in that conversation. Each proposed change starts at 40% so the effect of the step is visible.

| Message | Workflow result |
| --- | --- |
| 把灯调亮一点 | 50% |
| 这次只加 5 个百分点 | 45%, default still +10 |
| 把灯调亮一点 | 50% |
| 以后我说一点，只加 5 个百分点 | Pending +5, default still +10 |
| 确认保存 | Default becomes +5 |
| 把灯调亮一点 | 45% |

The scoped local parser recognizes these forms and extracts the number. SQLite keeps each synthetic home's pending and confirmed preference across service restarts. The chat adapter passes only the demo reference and revision from a prior assistant response. The model scores supported immediate brightness requests. Compare `model_action` and `model_agrees` with the workflow's `target_brightness_pct`. A disagreement leaves `proposed_call` empty. Preference proposals and confirmations use the local workflow. The household reference is for a synthetic preview and supplies no device authority.
