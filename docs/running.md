# Running experiments

This guide says how experiments are run today, how the pod runner is meant to
run them on a RunPod GPU pod, and what isn't built yet. Each gap names the bead
that covers it. The design behind it is in `docs/design/execution.md`.

Statements about RunPod and other outside services that haven't been tried
from this project are marked *(unchecked)*.

## Evaluate a model

For a model from an API provider, no pod and no image are needed:

1. Find the model in `curriculum/models.toml`, or add an entry with a `run`
   table (curriculum/README.md, "models.toml"). The entry says which
   provider to use and which environment variable holds its key, such as
   `TBD_ANTHROPIC_API_KEY` or `TBD_OPENROUTER_API_KEY`.
2. Set that variable, for example from a local `.env.<provider>` file:
   `set -a; . ./.env.openrouter; set +a`.
3. Name the model in an experiment definition as `{ roster: <id> }`, and
   give the definition a spending cap, `budget_usd`. A paid model won't run
   without one. Check the jobs it expands to with `--dry-run`, which lists
   them, prints the cap and each model's price, and sends nothing. Then run a one-sample copy
   of the definition first, so that one real request can be inspected before
   the full run: `python -m tbd.eval.experiment experiments.d/<file>.yaml`.

The run uses the cap as given. Before each request to a paid model, its job
works out the most that request can cost: its prompt at the model's input
price, plus every token of its `max_tokens` at the output price. It sends the
request only if that fits in the cap, beside what the experiment has already
spent and what other jobs' requests in flight can cost. Otherwise the job
stops, with its attempts saved and `metrics.json` saying why, and no further
jobs start. Prices are in each model's roster entry. A lower `max_tokens`
lets more requests fit near the end of the cap.

To choose a cap, `python -m tbd.eval.spend estimate experiments.d/<file>.yaml`
reports what the jobs are likely to cost, from earlier runs of the same
models on the same tasks, and the most they can cost. It is only a report;
no run uses it. The details are in `tbd.eval.spend` and the "Budget" section
of `tbd.eval.experiment`.

A single command that runs a model up through the tiers is planned in bead
tbd-kip.13. The rest of this guide covers the other configurations, mostly
the pod runner for open-weight models.

## Worker configurations

A worker is what runs the experiment runner and the grader (DASM and
racer-check). Those only need a CPU. The model can run somewhere else, so a
configuration is three choices:

- **Where the worker runs:** a local machine (in Docker, or directly from a
  checkout), or a RunPod pod.
- **Where the model comes from:** a remote provider, Ollama on the host
  machine, or Ollama inside the worker's container.
- **What the model runs on:** CPU or GPU.

Each model in a definition names its provider: `ollama` (at the URL in
`OLLAMA_HOST`), `runpod` (a serverless endpoint), `anthropic`, or
`openai-compat` (any server with an OpenAI-compatible API; see
"OpenAI-compatible endpoints"). So moving between configurations means
changing the image, its command, the environment and the definition, not the
code. Every row except the out-of-scope one has a smoke-test bead under
tbd-f78.29.

| Worker | Model from | Model runs on | Image and setting | Status | Smoke test |
|---|---|---|---|---|---|
| Local | Remote provider: RunPod serverless, or the Anthropic API | The provider's hardware | `worker`, with the provider's credentials as environment variables (`TBD_RUNPOD_ENDPOINT` and `TBD_RUNPOD_API_KEY`, or `TBD_ANTHROPIC_API_KEY`). For Anthropic, build with `--build-arg EXTRAS=test,eval`, because the default image has no Anthropic SDK. | Works from a checkout; not yet tried in the image | tbd-f78.29.1 |
| Local | Ollama on the host, outside Docker | The host's GPU, if Ollama can use it there (Metal on a Mac, NVIDIA on Linux), else its CPU | `worker`, with `OLLAMA_HOST=http://host.docker.internal:11434`. Ollama on the host must listen beyond localhost (`OLLAMA_HOST=0.0.0.0` where Ollama runs). On Linux, `host.docker.internal` also needs `--add-host=host.docker.internal:host-gateway` *(unchecked)*. | Works from a checkout; not yet tried in the image | tbd-f78.5 |
| Local | Ollama in the container | CPU | `pod-runner` | Not yet tried | tbd-f78.27 |
| Local | Ollama in the container | GPU | — | Out of scope (see below) | — |
| RunPod pod | Remote provider | A CPU pod for the worker *(unchecked)*; the provider's hardware for the model | The `worker` image with its command set to `python -m tbd.eval.podrunner`, and the provider's credentials as environment variables. The `pod-runner` image works too: it starts Ollama only for a queue that has an `ollama` model. | Not yet tried; needs a published image (tbd-f78.7) | tbd-f78.29.2 |
| RunPod pod | Ollama in the container | CPU pod *(unchecked)* | `pod-runner` | Not yet tried; needs a published image (tbd-f78.7) | tbd-f78.29.3 |
| RunPod pod | Ollama in the container | GPU pod | `pod-runner` | Tried on 2026-11-26 with an image built and pushed by hand: the run completed on the GPU, but slowly, because of too many CPU threads (tbd-f78.32; see "Run on RunPod") | tbd-f78.29.4 |

**The basic smoke test** for each configuration: one sample of T1 with a small
model runs to completion, and its results load in `tbd.eval.report`. The
Ollama rows use `experiments.d/t1-pod-smoke.yaml`. The remote-provider rows
need a smoke definition that sends one cheap request, which tbd-f78.29.1 will
write. The test doesn't need S3 sync or self-stop. A pod's results can stay on
its volume, and the pod is stopped by hand.

**A local worker with Ollama in the container on a GPU is out of scope,**
because it isn't available everywhere:

- Docker Desktop on a Mac can't give containers the GPU. Containers run in a
  Linux VM, and Metal exists only on macOS. Docker says so itself
  ([Docker, 2026](https://www.docker.com/blog/docker-model-runner-vllm-metal-macos/)).
  On a Mac, the GPU is reached through Ollama on the host (the second row).
- A Linux machine with an NVIDIA GPU can pass it to Docker with `--gpus all`
  *(unchecked)*.
- Podman with its libkrun provider can give Mac containers the GPU through
  Vulkan. Red Hat measured llama.cpp that way at about 77% of native Metal
  speed ([Red Hat, 2025](https://developers.redhat.com/articles/2025/06/05/how-we-improved-ai-inference-macos-podman-containers)).
  It needs a Vulkan build of Ollama and patched drivers in the image, and
  is experimental. Not tried here.

From a checkout, without Docker, the first two rows are how experiments have
been run so far. The 2026-11-19 facts grid used RunPod serverless. Its
serverless GPU workers ranged from 55 to 145 tokens per second, and went cold
when idle between attempts. The rest of this guide is mostly about the pod
runner.

## What the pod-runner image contains

`docker/worker.Dockerfile` builds two images, separate from the dev container:

- **`worker`**: Python, tbd, DASM and racer-check. No model and no GPU.
- **`pod-runner`**: the worker plus Ollama. Its entrypoint is
  `python -m tbd.eval.podrunner --serve-ollama`.

The image copies the whole checkout to `/opt/tbd`, so these are inside it:

- **`tasks/`**: every task's prompt, reference program and check files.
- **`facts/`**: the fact store.
- **`experiments.d/`**: the experiment definitions that existed when the image
  was built.

These are left out (`docker/worker.Dockerfile.dockerignore`): `experiments/`
(results), `.git`, `.beads`, editor and agent folders, `stella-core/`, and any
`.env*` file.

Model weights are not in the image. The pod runner pulls each model from the
Ollama registry just before the first job that uses it, into Ollama's model
folder. The container runs as root and the image doesn't set `OLLAMA_MODELS`,
so that folder is `/root/.ollama/models`, on the pod's container disk. Once
no job left needs a model, the pod runner removes it before it pulls the
next one. Jobs run grouped by model, so the disk holds about one model at a
time. The container disk then needs room for the largest model plus the
image and the results, rather than for every model at once. The T1
baseline's six models (`experiments.d/t1-baseline-pod.yaml`) are 74 GB
together, and the largest is 19 GB, so about 40 GB of container disk should
do instead of 100 GB *(estimated, not measured)*. The cost is a pause to
download each model before its first job. A model is pulled again on
every new pod, and when a later definition in the queue uses it after
another model.

The models can't be kept on a RunPod network volume between pods. With
`OLLAMA_MODELS` on the volume, Ollama downloads a model's files but fails
with `couldn't write manifest`, because the volume refuses to change a
file's permissions or times.

## Getting a definition to the pod

**Works now:**

- **Baked into the image.** Any `experiments.d/*.yaml` present at build time.
  Name it in `TBD_DEFINITIONS` (space-separated paths) or as an argument.
- **On a mounted volume.** Put definitions on a RunPod network volume and
  point `TBD_DEFINITIONS` at their paths there.

**Not built (tbd-f78.25):** fetching a definition when the pod starts, for
example from the S3 bucket that results go to, so a new experiment doesn't
need a new image. Also not built: a partial definition that names a base
definition and changes only some settings (for example `samples` or `tasks`).
Today each definition must be complete.

## Where results go

The pod runner runs each definition with the normal experiment runner, so
results land in `/opt/tbd/experiments/<name>/` inside the pod, in the usual
layout. After every job, every definition, and on exit, it copies that folder
to `<name>/<run code>/` at a sync target. It only adds and updates files at
the target, never deletes.

**The run code.** Each launch of the pod runner picks a run code, such as
`20261120T1930Z-a3f9c1`: the UTC time to the minute, then six random hex
digits. `--run-code CODE` (or `TBD_RUN_CODE`) gives one instead. The code is
recorded as `run_code` in each job's `config.json` and in the experiment's
`manifest.json`, so a result can be traced to its launch. A run outside the
pod runner records `null`.

The code keeps launches apart at the target. Locally, an experiment's folder
name comes from its definition, and it doubles as the key for resuming:
running the same definition again skips the jobs already done. A pod starts
with an empty `experiments/`, though, so it can't see what an earlier launch
synced, and it runs every job again under the same names. Before run codes,
those copies landed on top of the earlier launch's files at the target. Now
two launches of the same definition to the same target leave two folders:

```
/workspace/results/t1-pod-smoke/20261120T1930Z-a3f9c1/   first launch
/workspace/results/t1-pod-smoke/20261121T0815Z-07be2d/   second launch
```

**One archive per experiment.** With `--sync DIR`, the pod runner's last step
before `--on-exit` packs each experiment into one file beside its run folder:

```
/workspace/results/t1-pod-smoke/20261120T1930Z-a3f9c1/                 the folder, as synced
/workspace/results/t1-pod-smoke/20261120T1930Z-a3f9c1.tar.gz           the same files
/workspace/results/t1-pod-smoke/20261120T1930Z-a3f9c1.manifest.json    file count, size, sha256
```

A run saves each attempt as its own folder of small files, so a run has
thousands of them. Fetching them one by one over HTTP took over ten minutes
for four experiments on 2026-12-02, while the pod billed. The archive is one
download. Its paths start with `<name>/<run code>/`, the layout above. The
archive sits beside the run folder, not in it, so it doesn't contain itself.

It is packed from the pod's own `experiments/<name>/`, not from the synced
copy, so a final sync that failed doesn't make it incomplete. If packing
fails (a full volume, say), the log says `archive of <name> failed`, no
manifest is written, and the pod runner goes on to `--on-exit`. Archiving
only reads the results, so the synced folder is left as the sync made it,
and can still be fetched file by file. A failed archive doesn't change the
exit status, which describes the run. With `--sync-command` or `--no-sync` there is no archive.

Local runs and resuming inside one launch are unchanged. A launch doesn't
resume from an earlier launch's run folder; that would be a later addition
(a `--resume-run CODE` option). So on a pod, a trial definition such as
`t1-baseline-pod-trial.yaml` only saves the full definition from rerunning
its jobs when both are listed in the same launch.

**Works now:**

- `--sync DIR` (or `TBD_SYNC`): copy to `DIR/<name>/<run code>/`, for example
  on a network volume.
- `--sync-command TEMPLATE` (or `TBD_SYNC_COMMAND`): run any copy program, with
  `{src}`, `{name}` and `{run}` filled in. For example
  `aws s3 sync {src} s3://bucket/experiments/{name}/{run}`. The template must
  contain `{run}`, so that one launch can't copy over another's files.
- One of these, or an explicit `--no-sync`, is required, so results can't be
  lost by forgetting the setting.

**Not built (tbd-f78.26):** an S3 client in the image. `--sync-command` works
only once one is added (aws CLI, rclone, or Python's boto3). Built-in S3
sync would also let the target be an S3-compatible service such as R2 or
MinIO, and be tested locally against MinIO.

## How the pod stops

**Works now:** the pod runner exits when the queue is empty, or when
`--max-lifetime` (default 12h, `TBD_MAX_LIFETIME`) runs out. At the limit,
running jobs get SIGTERM and mark themselves `interrupted`. Either way it syncs
once more, then runs `--on-exit` (`TBD_ON_EXIT`). Exit status:

- **0:** every job done.
- **1:** something not done, a sync failed, or setup failed (Ollama didn't
  start, or a model didn't pull). The final sync and `--on-exit` still run.
- **2:** bad arguments, a missing or invalid definition, or no sync choice.
  The pod runner stops before starting anything, and **`--on-exit` does not
  run**, so a self-stop hook wouldn't fire either.
- **124:** the lifetime ran out.
- **130:** stopped by a signal.

**Not built (tbd-f78.22):**

- **Stopping the pod itself.** The process exiting doesn't stop billing:
  RunPod restarted the container each time the pod runner exited, in the
  trial run on 2026-11-26. The
  plan is for `--on-exit` to call RunPod's API to stop or terminate the pod.
  Whether RunPod gives the pod an API key, and whether stop or terminate is
  the right call, still has to be checked.
- **An idle watchdog.** Today only the lifetime limit catches a hung run. A
  watchdog would stop the pod when no job has made progress for some minutes.
  Each job's `metrics.json` has an `updated_at` heartbeat, rewritten after
  every attempt, so a heartbeat that stops moving shows a stalled job.
- **Stopping when there's nothing to run.** A model that won't pull already
  exits with status 1 after `--on-exit`, so it will stop the pod once
  self-stop exists. A missing or invalid definition exits with status 2
  without running `--on-exit`, so that path also needs to run it.
- **An outside check.** Something off the pod, such as a scheduled job, that
  terminates pods older than a limit, in case the pod runner itself fails.

## Test the pod runner locally

**Tried on 2026-11-20, not yet passing (tbd-f78.27).** On a Mac with Docker
Desktop, the image built, the pod runner started Ollama, pulled the model, ran
the job and synced the results. But Ollama was killed loading llama3.1 in
Docker's default 7.7 GiB VM; give Docker 12 GB or more. These steps should work
with Docker Desktop on a Mac. They run Ollama on the CPU inside the container, with a
model small enough for that. The smoke definition
`experiments.d/t1-pod-smoke.yaml` runs one sample of T1, one-shot and with
no facts, with `llama3.1` (8B); it checks the plumbing, not the model.
`docker/smoke-local.sh` runs this and the other local configurations.

Check the definition without Docker, from a checkout:

```sh
python -m tbd.eval.podrunner experiments.d/t1-pod-smoke.yaml --no-sync --dry-run
```

Build the image for your machine's architecture (arm64 on Apple Silicon) and
run it, with results synced to a folder on the host:

```sh
docker build -f docker/worker.Dockerfile --target pod-runner \
  --build-arg GIT_SHA=$(git rev-parse HEAD) -t tbd-pod-runner .
mkdir -p /tmp/tbd-results
docker run --rm -v /tmp/tbd-results:/results \
  -e TBD_DEFINITIONS=experiments.d/t1-pod-smoke.yaml -e TBD_SYNC=/results \
  -e TBD_MAX_LIFETIME=30m tbd-pod-runner
```

Then read the results with the normal report:

```sh
python -m tbd.eval.report /tmp/tbd-results/t1-pod-smoke/<run code>
```

The same run against MinIO, a local S3-compatible server, would test the S3
path once tbd-f78.26 exists.

On a Linux host, the synced files are owned by root, because the container runs
as root. They can be read normally, but removing them needs root.

## Run on RunPod

### Trial run, by hand

**Tried on 2026-11-26, not yet passing (tbd-f78.29.4).** The pod started
Ollama, pulled llama3.1, ran the T1 job to `completed`, and the downloaded
results loaded in the report. The model's program didn't assemble, which is
expected for an 8B model (see `experiments.d/t1-pod-smoke.yaml`).

But it was slow. Two runs on an RTX PRO 6000 Blackwell generated their
replies at 12.6 and 14.5 tokens per second. In the second run, reading the
76-token prompt took 24 seconds, about 3 tokens per second. The pod had a
MIG `1g.24gb` instance: MIG splits one card into isolated parts, and `1g` is
the smallest, with a fraction of the card's compute. Ollama's log for the
second run shows the model ran on that GPU: Ollama found it through CUDA, and
the log says `offloaded 33/33 layers to GPU`. So the GPU was used, and
something else made it slow.

**The cause is the CPU thread count (tbd-f78.32).** llama.cpp, which Ollama
runs, sizes its thread pool from the CPUs it sees. On the pod, `nproc` reports
the host's 256 CPUs, but the pod's CPU quota was 6.8 CPUs
(`/sys/fs/cgroup/cpu.max` was `680000 100000`). llama.cpp logged
`n_threads = 128`, half the 256 it saw, and every token waited on those
threads. In the pod's terminal, `ollama run llama3.1 --verbose` with
`/set parameter num_thread 1`, 4 or 8 generated about 76 tokens per second,
and with `num_thread 256`, 9. Until the pod runner sets `num_thread` itself,
runs on these pods are slow. The small MIG instance may also limit speed, but
it isn't what made this run slow.

RunPod's GPU meter showed no use during the run. A MIG instance may not report
its use there *(unchecked)*, so the meter doesn't settle whether the GPU ran.
Ollama's log does: look for `offloaded 33/33 layers to GPU`, and for
`tokens per second` in the `eval time` line. The log goes only to the pod's
console, so copy it before terminating the pod.

These steps stand in for three pieces that aren't built: a published image
(tbd-f78.7), S3 sync (tbd-f78.26) and self-stop (tbd-f78.22).

1. **Build and push the image from the Mac**, for `linux/amd64`, the platform
   RunPod runs. On Apple Silicon the build is emulated, so it is slow.

   ```sh
   gh auth refresh -s write:packages
   gh auth token | docker login ghcr.io -u DChristianson --password-stdin
   docker buildx build --platform linux/amd64 -f docker/worker.Dockerfile \
     --target pod-runner --build-arg GIT_SHA=$(git rev-parse HEAD) \
     -t ghcr.io/dchristianson/tbd-pod-runner:$(git rev-parse --short HEAD) --push .
   ```

   GHCR packages start out private. Make the package public in its settings,
   so the pod can pull it without credentials. The image holds no secrets.

2. **Create a pod** in the RunPod console, with:
   - the image `ghcr.io/dchristianson/tbd-pod-runner:<sha>`, and the start
     command left empty, so the image's entrypoint (the pod runner) runs;
   - a GPU with 16 GB or more, which is plenty for llama3.1 8B;
   - HTTP port `8000` exposed;
   - these environment variables, set in the pod's settings:

     ```
     TBD_DEFINITIONS=experiments.d/t1-pod-smoke.yaml
     TBD_SYNC=/workspace/results
     TBD_MAX_LIFETIME=45m
     TBD_ON_EXIT=cd /workspace/results && exec python -m http.server 8000
     ```

   If the log says `no experiment definitions (arguments or
   TBD_DEFINITIONS)`, the variables didn't reach the container. Set them in
   the pod's settings and redeploy. That error exits with status 2, which
   skips `--on-exit`, and RunPod then restarts the container, so the error
   repeats every few seconds until the pod is stopped.

   `TBD_ON_EXIT` is the command the pod runner runs after its final sync,
   and the pod runner waits for it to finish. This one never finishes.
   That keeps the container up after the run, so RunPod doesn't restart it
   and run the experiment again. While it stays up, it serves the results
   over HTTP, which replaces S3 for the trial.

3. **Watch the pod's log**, in the pod's Logs view in the RunPod console,
   until the line starting `on exit:` appears. The
   results are served only from then on, and they are complete only then.
   Shortly before it, each experiment gets either an `archive:` line, with
   the archive's name and file count, or an `archive of <name> failed` line.

4. **Download the results and read them with the report.** One command
   fetches every experiment named:

   ```sh
   python -m tbd.eval.podfetch https://<pod-id>-8000.proxy.runpod.net t1-pod-smoke
   python -m tbd.eval.report experiments/t1-pod-smoke
   ```

   For each experiment, `podfetch` reads the manifest, downloads the archive
   and checks its sha256. It then reads the archive to the end, which checks
   the gzip stream, and compares its file count with the manifest's. It
   unpacks into a temporary folder and moves the run to
   `experiments/<name>/`. If that folder already exists, it stops with an
   error and leaves it as it was, because runs are never overwritten; `--as
   NAME` picks another folder name. When the volume holds more than one
   launch of the experiment, `--run CODE` picks one. `--out DIR` unpacks
   somewhere other than `experiments/`.

   Without the helper, the same download is one `curl` per experiment:

   ```sh
   curl -fO https://<pod-id>-8000.proxy.runpod.net/t1-pod-smoke/<run code>.tar.gz
   curl -f https://<pod-id>-8000.proxy.runpod.net/t1-pod-smoke/<run code>.manifest.json
   ```

   Compare `sha256sum <run code>.tar.gz` with the manifest's `sha256`, then
   unpack with `tar xzf`. If an experiment has no archive (the log says
   `archive of <name> failed`), mirror its folder instead, with `wget -r -l inf -np -nH
   https://<pod-id>-8000.proxy.runpod.net/t1-pod-smoke/<run code>/`. Without
   `-l inf`, wget stops five levels down, and each attempt's folder then
   holds only an `index.html`.

   Anyone who knows the pod's URL can read these files until the pod is gone.
   They are results from a public repository, so that is harmless.

   A network that inspects TLS may block the download. On one office
   network, a FortiGate firewall replaced RunPod's certificate and then
   returned 403, because it classes `*.proxy.runpod.net` as "Proxy
   Avoidance". Downloading from another network worked.

5. **Terminate the pod by hand**, then check the Pods list to confirm it's
   gone.

### With a published image and S3

**Not yet done.** The steps, once the image is published (tbd-f78.7):

1. **Publish the image** for `linux/amd64`, the platform RunPod's GPUs run, to
   GitHub's container registry (GHCR) from GitHub Actions, tagged with its
   commit. Building on an Apple Silicon Mac produces arm64 unless
   `--platform linux/amd64` is given. The repository is public and the image
   holds no secrets, so it can be public too, and a pod could then pull it
   with no registry credentials *(unchecked)*.
2. **Create a pod** from a template, with:
   - the image;
   - a GPU with enough memory. For qwen3.6:27b at `num_ctx` 20480, each
     request needs its own memory cache, so a 24 GB card is expected to run
     one at a time, and more than one at once needs a 48 GB-class card
     *(estimated, not measured)*;
   - a container disk with room for the largest model, the image and the
     results (see "What the pod-runner image contains"), since model weights
     can't go on a network volume;
   - these environment variables:
     - `TBD_DEFINITIONS`, `TBD_MAX_LIFETIME`
     - `TBD_SYNC` or `TBD_SYNC_COMMAND`
     - `OLLAMA_NUM_PARALLEL`, matching the definition's `parallel`
     - `TBD_ON_EXIT`, once self-stop exists
     - the S3 credentials, as RunPod secrets *(unchecked)*
3. **Watch** the pod's log, or the results arriving in the bucket.
4. **Read the results** from the bucket with the normal report.
5. **Check the pod stopped.** Until tbd-f78.22, stop it by hand.

## OpenAI-compatible endpoints

Hosted models from other makers, gateways such as OpenRouter, and self-hosted
llama.cpp server or vLLM all serve the same API: `POST
{base_url}/chat/completions`. The `openai-compat` provider sends requests to
that API, so one provider covers all of them. A model entry names the server
with `base_url`. If the server needs a key, the entry also names the
environment variable that holds it with `api_key_env`:

```yaml
models:
  - provider: openai-compat
    model: deepseek/deepseek-v4-flash         # the model ID, exactly as the server expects it
    base_url: https://openrouter.ai/api/v1
    api_key_env: OPENROUTER_API_KEY           # the variable's name, not the key
  - provider: openai-compat
    model: qwen2.5-coder-14b-q4_k_m
    base_url: http://127.0.0.1:8080/v1        # llama.cpp server; no key
    runtime_record: /workspace/runtime.json   # optional, see below
```

The key itself is only sent in the request's `Authorization` header. It is
never written to `request.json` or `config.json`; `config.json` records only
the variable's name. Before a job makes its folder, case0 checks that the
variable is set and that `GET {base_url}/models` answers. That request costs
nothing on any of these servers.

What each attempt records, beyond what every provider records:

- **Usage and cost.** `attempt.json` holds the `usage` the server reported.
  On OpenRouter that includes `cost` in dollars, which also goes to
  `cost_usd`; the client asks OpenRouter for it, and only OpenRouter, because
  OpenAI's own API rejects fields it doesn't know. Other servers normally
  report no cost, which leaves `cost_usd` empty.
- **Identity.** A gateway can route one model name to different providers or
  quantizations, so the name sent (`requested_model`) is kept beside the name
  the reply gives (`served_model`). OpenRouter's reply also names the provider
  that served it (`served_provider`). The job's `model_host` is the base URL.
  If a definition later points a completed job's model at another server,
  the experiment runner reports that job as a mismatch instead of skipping it
  as done.
- **Reasoning.** Reasoning output goes to `thinking.md`, whether the server
  sends it as `reasoning_content` (vLLM, llama.cpp) or `reasoning`
  (OpenRouter).

A self-hosted server's weights, quantization and runtime aren't reported by
the API (docs/design/execution.md, "Model identity across runtimes"). With
`runtime_record`, case0 reads them from a JSON file the server's pod writes
when it starts, for example `{"runtime": "llamacpp", "quantization":
"Q4_K_M", "weights_hash": "sha256:..."}`. They go to `config.json` as
`runtime`, `quantization` and `model_digest`. Without a record, `runtime` is
`openai-compat` and the other two are empty. Nothing yet writes the record
on a pod, and case0 reads it only from a local path.

Requests send `seed`, `temperature` and `max_tokens`. `max_tokens` defaults to
32000 for this provider, not 4096 as for Ollama, because a reasoning model's
thinking counts against it; some models behind these APIs cap output near
32K. Some servers ignore the
seed. Some models reject a temperature, and OpenAI's own API wants
`max_completion_tokens` for its reasoning models; neither case is handled
yet, so use those models through a gateway that translates. `think` is not sent, because the API has no standard on/off field for
thinking. `reasoning_effort` (for example `low`) sets how hard the model
reasons: it is sent as OpenRouter's `reasoning.effort`, which OpenRouter
translates for each maker, or as OpenAI's `reasoning_effort` on any other
server. Without it the server's default applies, and reasoning counts
against `max_tokens`: through OpenRouter, Claude Haiku 5.5 spent a whole
32,000-token cap on reasoning and returned no program. A 429, 500, 502, 503 or 504 reply before the stream starts is
retried twice, within the request's deadline; after that, and for any other HTTP error, the
attempt is a server error.

## Secrets

The goal is that the pod holds as little as possible, and nothing that can
do more than its job needs.

| Secret | Needed by | How to keep it minimal |
|---|---|---|
| GitHub | Only GitHub Actions, to publish the image | Actions' own `GITHUB_TOKEN`, given `packages: write` in the publish job only *(unchecked)*. The pod needs none if the image is public. |
| Hugging Face | Nobody, today | The pod runner pulls models through Ollama, from Ollama's registry. A token would only matter for pulling a gated or private model from Hugging Face *(unchecked)*. |
| S3 (or R2) | The pod, to write results | A key limited to one bucket, or one prefix, that can't delete objects or reach other buckets. Copy tools such as `aws s3 sync` and `rclone copy` list the destination to compare files, so they also need list access there; a built-in sync that only uploads could do without it. Passed to the pod as a secret environment variable, never in the image or the definition. |
| RunPod | You, to create pods; the pod, only to stop itself | Your account key stays on your machine. For self-stop, use the most restricted key RunPod offers, or one RunPod gives the pod itself if it does (to check in tbd-f78.22). |

Results are written by the pod and read on your machine, so the bucket key on
the pod shouldn't need to read results back, beyond the listing a copy tool
does.

## Open work

| Bead | What |
|---|---|
| tbd-f78.29 | Smoke-test each worker configuration (one child bead per row of the table above, except the out-of-scope one) |
| tbd-f78.7 | Build, test and publish the image from GitHub Actions |
| tbd-f78.25 | Fetch definitions at start; partial definitions |
| tbd-f78.26 | S3 client in the image; built-in S3 sync; test against MinIO |
| tbd-f78.22 | Self-stop through RunPod's API, idle watchdog, outside check |
