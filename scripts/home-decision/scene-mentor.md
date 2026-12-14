# Office scene booking mentor

The office MossWork provider uses `/booking/v1` on its existing DGX model connection. The residential scorer keeps its own provider, credential and `/v1` catalog. Both use local SudoRouter. The booking model returns OpenAI-compatible function proposals. The MossWork booking plug-in owns validation and the native scheduler owns task creation.

## DGX installation

Use the DGX service account that owns the installed residential scorer. The mentor consumes up to 53 GiB and its worker requires 65 GiB available before starting. It reuses the locally cached Qwen3-30B-A3B-Thinking-2507-FP8 and the installed vLLM runner image. First loading the weights can take several minutes.

1. Create `~/.local/share/sudoedge/scene-mentor` with mode 0700. Install `scripts/scene-mentor-worker.py` there. Provision two independently generated secrets using the site's credential handling. Put `VLLM_API_KEY=<provider key>` in `provider.env` and the separate office mentor bearer in `ingress.key`, both mode 0600. Keep the existing residential credentials in place.
2. Install the three `sudoedge-scene-mentor*` units beside the existing residential user units and reload the user service manager. Start the worker and proxy socket. Wait for an authenticated catalog at `127.0.0.1:26821/v1/models` listing `scene-mentor`. The container has a private Unix socket and no network interface outside its namespace.
3. Run `scripts/register-scene-mentor.py --provider-env <mentor env file> --router-password <site router password file>`. It adds this model to the local group. Verify a function-call completion through local SudoRouter. The older GPUStack channel has a separate model name and owner.
4. Install the matching `scripts/home-decision-chat.py` through the site's residential ingress upgrade. Retain the previous file for rollback. Set `SUDOEDGE_SCENE_MENTOR_KEY_FILE` in the chat user unit to the mentor ingress key file. Restart that unit between requests. Check both catalogs with their own credentials and check that crossed credentials return HTTP 401.
5. In the office instance, register a separate OpenAI-compatible provider using the existing office model URL with `/booking/v1`, the mentor ingress key, and the model ID `scene-mentor`. Invoke a non-streaming synthetic function through MossWork. Enable the worker and socket at boot when reserving the memory for an accepted rollout.

An office booking rollout also requires the thread-bound native scheduler, calendar dependencies and a booking-enabled employee binding. Provider registration alone does not schedule a scene. To roll back the ingress, remove the mentor key override, restore the prior adapter and restart the chat unit between requests. Disable the dedicated office provider and stop its DGX socket and worker once in-flight proposals finish.
