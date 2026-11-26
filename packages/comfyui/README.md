# ComfyUI

A connector for the ComfyUI already running on this computer, at `http://127.0.0.1:8188`, with no key. It was made from
`templates/connector-web-api` by filling in `connector.json` only (D224).

## PuffPAI

What it can do, each one call to ComfyUI's own HTTP routes:

| Ability | Call | Changes anything |
|---|---|---|
| `system_stats` | `GET /system_stats` | no |
| `queue_status` | `GET /queue` | no |
| `list_models` | `GET /models/checkpoints` | no |
| `recent_results` | `GET /history?max_items=3` | no |
| `job_result` | `GET /history/{prompt_id}` | no |
| `make_picture` | `POST /prompt` | yes: asks first |

The routes are from ComfyUI's documentation ("Routes", docs.comfy.org). `max_items` on `/history` is from ComfyUI's own
`server.py`, not that table. `make_picture` sends ComfyUI's own default workflow (its `script_examples/basic_api_example.py`:
a checkpoint, the words, an empty 512 by 512 picture, 20 steps, saved with the name `BuildBot`); only the words and the
checkpoint name change. It needs at least one checkpoint model in ComfyUI's `models/checkpoints` folder: a fresh ComfyUI
has none, and then ComfyUI refuses the job and says why. It suits Stable Diffusion 1.5 and SDXL style checkpoints; other
kinds of model may need their own workflow, which this does not have.

What it needs: ComfyUI started on this computer, on port 8188. When it is not running, each ability answers "ComfyUI
isn't answering on this computer. Start it and try again." BuildBot does not start or install ComfyUI.
