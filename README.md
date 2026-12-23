# Model Hosting Platform

One supported way to put a model online. A team adds one file to `serving/`; the platform checks it,
renders a KServe endpoint from a shared chart, and Argo CD deploys it behind a shared Gateway. The team
never writes Kubernetes YAML, and every endpoint gets the same probes, security, metrics and autoscaling.

It serves the models approved by [Model Sign-off](../model-signoff), on the same kind cluster.

## Result so far

[`scenarios/paved_road.py`](scenarios/paved_road.py), [11 of 11 checks](docs/results/paved-road.md), on a
laptop kind cluster:

| What | Measured |
|---|---|
| Commit a serving file → endpoint answering through the Gateway | **26 s** |
| Delete the file → application, endpoint and pods gone | 26 s |
| Latency, 300 sequential requests (target in the file: p95 100 ms) | p50 5.5 ms, p95 7.7 ms |
| Load: 6 clients, 200 rows per request, 90 s | HPA scaled 1 → 3 replicas, 21,937 requests, 0 errors, p95 43 ms |
| A release pinning the blocked v3, pushed past CI | new pod refused to load it; v2 answered all 565 requests, 0 failed |
| CI on a file with an unknown key, min > max replicas, or a blocked version | all rejected before Git |

Latency is measured from the laptop through `kubectl port-forward` to the Gateway, so it includes that hop.

Progressive release, [`scenarios/canary.py`](scenarios/canary.py), [7 of 7 checks](docs/results/canary.md),
under steady traffic (~20 requests a second):

| What | Measured |
|---|---|
| Healthy canary, steps 10 → 50 → 100 %, 30 s each | promoted in 91 s; the canary answered 11 %, 50 %, 100 % of requests at each step; 2,324 requests, 0 failed |
| Slow canary (150 ms injected per request, p95 target 100 ms) | **rolled back automatically 30 s after it got traffic**, still at 10 %; 40 of 397 requests reached it; 1,860 requests, 0 failed |
| After the rollback | 100 % of requests answered by the stable version; a `CanaryRolledBack` Warning event names the reason |

## What a team writes

```yaml
# serving/credit-default.yaml
model: credit-default          # MLflow registered model name
version: 2                     # exact registry version; must have passed Model Sign-off's gate
team: credit-risk
owner: credit-risk-team
latency_p95_ms: 100            # the target the platform holds this endpoint to
replicas: {min: 1, max: 3}     # HPA bounds
resources: {cpu: 250m, memory: 768Mi}
# canary: {version: 3}         # optional: release v3 gradually next to v2
```

## What happens

```text
pull request: serving/credit-default.yaml
   │  CI: JSON schema, file name = model, min ≤ max,
   │      and asks MLflow: does v2 exist and did it pass the gate?
   ▼
merge ─▶ Argo CD ApplicationSet (one Application per serving file)
   │      renders charts/model-endpoint with the file as values
   ▼
KServe InferenceService, Standard mode ─▶ Deployment + HPA (CPU 70%) + HTTPRoute
   │
   ▼
Gateway API (Envoy Gateway) ─▶ http://credit-default-models.example.com/v1/models/credit-default:predict

model-server pod: loads exactly models:/credit-default/2 from MLflow,
                  refuses to start if that version didn't pass the gate,
                  exposes /metrics (latency histogram, predictions, errors)
```

1. **CI checks the file** against `schema/serving.schema.json` and the registry. A version that failed
   Model Sign-off's gate is rejected here.
2. **Argo CD's ApplicationSet** turns every `serving/*.yaml` into an Application that renders the shared
   chart. Adding a model is adding a file; deleting the file removes the endpoint.
3. **KServe** creates the Deployment, the autoscaler and the route on the shared Gateway.
4. **The model server** loads the exact version pinned in Git. It never follows an alias by itself, so
   what runs is always what was reviewed. Promoting a new champion is a pull request that bumps `version`.
5. **If a bad version gets past CI anyway**, the new pod refuses to load it, never becomes ready, and
   the rolling update keeps the old version serving. That's defence in depth, not the main control.

## Progressive release with automatic rollback

```text
serving file gets  canary: {version: N}
   │
   ▼  chart renders a second endpoint <model>-canary and a "release" ConfigMap
release guard (one small controller in model-hosting-system)
   ├─ owns HTTPRoute <model>.example.com ─▶ stable (100 − w %) | canary (w %)
   ├─ waits until a canary pod is ready (0 % until then)
   └─ every step (10 → 50 → 100 %, 30 s each):
        scrape the canary pods' /metrics, look only at this step's requests
        error rate > 1 %  or  p95 > the file's target   ─▶ w = 0, Warning event, stays rolled back
        too few requests                                 ─▶ keep observing
        otherwise                                        ─▶ next step; after 100 % ─▶ "promoted"
```

Why not the existing tools:
- **KServe's own canary.** Since KServe 0.20/0.21, Standard mode can run a canary and split traffic on
  the HTTPRoute by weight, but promotion and rollback are manual edits: it doesn't watch metrics or roll
  back by itself. Its traffic percentage also lives in the InferenceService spec, which Argo CD syncs
  from Git, so an automatic controller changing it would fight Argo CD.
- **Argo Rollouts or Flagger** would fight KServe over the Deployment it already manages.

So the platform shifts traffic one level up, on a route the guard owns: the same idea as Argo Rollouts'
traffic routing, in about 200 lines. Its state is kept in the
route's annotations, so a restarted guard carries on. Git still decides *what* is released; the guard
only decides *how much traffic* the canary gets. After a promotion, a pull request makes the canary the
stable version; after a rollback, it removes the canary.

## Idle hours and cost per team

A serving file can add a schedule. Outside it, the endpoint scales to zero; inside it, it comes back.

```yaml
schedule: {days: mon-fri, start: "08:00", end: "20:00", timezone: Asia/Manila}
```

The chart then hands the replica count to KEDA (a cron trigger for the window, CPU inside it) and tells
KServe not to create its own autoscaler. Request-driven scale-from-zero is left out on purpose: KServe
supports it only in its Knative mode, and its maintainers don't recommend the KEDA HTTP add-on for
production. A schedule fits internal models that are only used in office hours.

OpenCost prices every pod's CPU and memory and groups the cost by the `model-hosting/team` label the
chart sets. [`scenarios/idle.py`](scenarios/idle.py), [5 of 5 checks](docs/results/idle.md):

| What | Measured |
|---|---|
| Schedule that excludes now | scaled to 0 replicas 43 s after the commit; requests get 503, not a hang |
| Schedule that includes now | answering 65 s after the commit; the pod was created at +57 s and ready at +58 s, so almost all of it is Argo CD and KEDA noticing the change |
| Cost per team (OpenCost) | credit-risk ≈ $0.21 a day always on vs ≈ $0.075 a day on a weekday 08:00–20:00 schedule (64 % less) |

The prices are lab prices (about $0.034 per vCPU-hour and $0.0045 per GB-hour, set in
`deploy/platform/values/opencost.yaml`). One small CPU model costs cents; the same schedule on a GPU
endpoint is where it matters.

## Is the new version the one being tested?

When a new pod crashes at startup, Kubernetes keeps the old one serving, so a test on the shared address can
pass against yesterday's model. trivago described this in
[October 2026](https://tech.trivago.com/post/2026-10-20-spin-up-test-tear-down-how-trivago-runs-600-preview-environments-on-kubernetes)
for their preview environments. Here every answer names the model version and the commit its image was built from, and
[`scripts/assert_release.py`](scripts/assert_release.py) checks both before testing and on every test request.
[`scenarios/wrong_version.py`](scenarios/wrong_version.py) shows it with real model servers,
[7 of 7 checks](docs/results/wrong-version.md): the candidate crashes, a plain test still passes, and the check fails
while the old version keeps answering. It runs local processes, with a small proxy standing in for the Kubernetes
Service; **it hasn't run on the cluster yet**, and CI doesn't call it yet.
There, a rebuilt image only takes effect after the model pods restart, because the lab reuses one image tag.

## LLM gateway

One OpenAI-compatible endpoint for every team, built on Agent Router (formerly Envoy AI Gateway) on the
same Envoy Gateway:

```text
team app ── x-api-key ──▶ LLM gateway (Envoy + Agent Router)
                           ├─ key → team (x-team header set by the gateway, never by the client)
                           ├─ token budget per team per hour (Redis), charged from the provider's reported usage
                           └─ model "assistant":  hosted provider ──fails──▶ local model (Ollama, qwen2.5:0.5b)
```

[`scenarios/llm.py`](scenarios/llm.py), [6 of 6 checks](docs/results/llm-gateway.md):

| What | Measured |
|---|---|
| No key, or a wrong key | 401 |
| A team's request | answered by the hosted provider, with token usage reported |
| A team spends its hourly budget (300 tokens) | 429 after 7 requests and 308 tokens; the other team still gets 200, even when the first sent the other's team name in a header |
| The hosted provider fails | the local model answers (2.1 s on CPU once warm, 11.9 s cold) |
| Gateway overhead, measured from a pod in the cluster | +6.2 ms per request (3.4 ms direct vs 9.7 ms through the gateway) |

The hosted provider is a stand-in that speaks the OpenAI API and can be told to fail: there is no
Claude API key in this lab. Swapping it for Claude is a backend and a credential, not a code change.

## Terraform

[`terraform/`](terraform/README.md): a platform-cluster module (VPC, EKS 1.34, Pod Identity agent) and a
model-namespace module (per team: namespace, quota, its own S3 bucket and an IAM role bound to its service
account with EKS Pod Identity), with an environment that creates the cluster and two teams. **Validated,
not applied**: a real EKS run needs an AWS account; the README there has the run plan and a cost estimate.

## Run it

Needs the cluster from `../model-signoff` (`scripts/cluster.ps1 up`, `deploy.ps1`, `gitops.ps1` there,
and its `scenarios/cluster_story.py`, so v2 passed the gate and v3 didn't).

```powershell
py -3.12 -m venv .venv; .venv/Scripts/pip install -r requirements.txt
.venv/Scripts/python -m pytest -q                 # 25 tests
./scripts/deploy.ps1      # images, cert-manager, Envoy Gateway, KServe, metrics-server, KEDA,
                          # Prometheus, OpenCost, release guard
./scripts/gitops.ps1      # lab Git repo + server, Argo CD ApplicationSet
./scripts/llm-gateway.ps1 # Redis, Agent Router, providers, team keys (.local/llm-keys.json, not in Git)
.venv/Scripts/python scenarios/paved_road.py      # about 8 minutes
.venv/Scripts/python scenarios/canary.py          # about 7 minutes
.venv/Scripts/python scenarios/idle.py            # about 6 minutes
.venv/Scripts/python scenarios/llm.py             # about 2 minutes
./scripts/gitops.ps1 -Publish -Message "Serve credit-default v4"   # what merging a PR does
```

## Decisions

Each decision has a record in [`docs/decisions/`](docs/decisions/), last re-checked against current
releases and practitioner reports on 2026-11-17 ([report](docs/decisions/revalidation-2026-11-17.md)).

| Decision | Why | Not chosen |
|---|---|---|
| KServe in Standard mode | Plain Deployments + HPA, no Knative or Istio to run | Serverless mode: scale-to-zero, but two more systems |
| Gateway API on Envoy Gateway | The current standard | ingress-nginx: retired March 2026 |
| Version pinned in Git, not an alias | What runs is what was reviewed; a rollback is a revert | Following `@champion`: a registry change would change production with no deploy |
| A small custom model server | Loads MLflow 3's skops format with named trusted types, checks the gate, exports metrics | KServe's sklearn server: expects a joblib/pickle file |
| One ApplicationSet over `serving/*.yaml` | A new model needs no new Argo CD config | An Application per model, written by hand |
| Canary at the route, by a small guard | Automatic analysis and rollback on a route it owns; Git stays the source of what is released | KServe's Standard-mode canary (0.20+: traffic split, but manual promotion/rollback, and its percentage lives in the Argo CD-synced spec); Argo Rollouts/Flagger (conflict with KServe's Deployment) |
| Guard reads pod `/metrics` directly | No Prometheus to run in the lab | Querying Prometheus, which a production setup would do |
| Platform owns probes, security, labels | Every endpoint gets them; teams can't forget | Teams writing their own manifests |
| Scale to zero on a schedule (KEDA cron) | Predictable for internal models; no request is held while a pod starts | Request-driven scale-from-zero: Knative only in KServe; KEDA HTTP add-on not recommended for production |
| OpenCost, grouped by a team label | Cost per team from what pods actually request | The cloud bill alone, which has no per-team view |
| Agent Router on the existing Envoy Gateway | Keys, token budgets and fallback in the gateway, one Envoy for everything | LiteLLM proxy: another service to run beside the gateway |

## What broke along the way

- **"Live 1 s after the commit."** The first measurement was wrong: the reset hadn't finished removing the old
  endpoint, so the old pod answered. The scenario now waits until the application, endpoint and pods are
  gone, and checks that as its own step.
- **193 s from commit to live.** Argo CD's ApplicationSet looks for new files every 3 minutes by default,
  separately from the 20 s application refresh. Setting `requeueAfterSeconds: 20` brought it to 26 s.
- **The HPA ignored the CPU target.** The annotation form was ignored in Standard mode (the HPA showed the
  80% default); `scaleMetric`/`scaleTarget` in the predictor spec work. The HPA also showed `<unknown>`
  until metrics-server was installed.
- **The Gateway never reported ready.** kind has no load balancer, so Envoy's LoadBalancer Service stayed
  pending. An `EnvoyProxy` asking for a ClusterIP Service fixed it.
- **Helm failed on a repo this project never uses.** A broken repository in the machine's own Helm config
  broke every install, so the scripts give Helm its own repository list.
- **A canary would have taken errors before it was ready.** The first version of the guard sent the canary
  10 % of traffic as soon as it appeared in Git, before its pod had loaded the model. It now waits for a
  ready pod first (state `waiting`), and the scenario checks that no request fails.
- **The first cost report was about 40x too high.** OpenCost's chart defaults priced CPU at $1.25 a
  core-hour. Explicit prices fixed it, and the scenario now checks per-unit rates before trusting totals.
- **OpenCost put everything under `__unallocated__`.** kube-state-metrics exports no pod labels unless
  they're allowlisted, so the team label never reached Prometheus.
- **Token budgets silently didn't apply.** The budget policy was on the Gateway and the fallback policy on
  the route; a route-level policy replaces a gateway-level one rather than merging, and Envoy Gateway
  marked the budget `Overridden`. Both now live in one policy on the route.
- **Gateway overhead first measured as ~920 ms both ways.** That was `kubectl port-forward` on Windows
  opening a connection per request. Measured from a pod inside the cluster, the gateway adds 6.2 ms.
- **The LLM run needed memory freed first.** With every add-on installed, Docker's 7.5 GB was nearly full
  (the API server alone used 2.1 GB), so Prometheus, OpenCost and the Argo controllers were scaled down
  for that run and back up after, and Ollama is parked at 0 replicas when not in use.
- **A model trained in a Linux pod wouldn't load on Windows** ("input stream corrupted" from XGBoost),
  although the downloaded bytes were identical and it loads fine in Linux. Serving runs on Linux, so this
  doesn't block anything; the cause isn't confirmed.

## Lab → production

| Here | Production |
|---|---|
| kind, one node, images loaded by hand | EKS, images from ECR, signed and verified at admission |
| Lab Git server, commits by a script | GitHub, branch protection, the CI workflow above |
| `example.com` host, port-forward | DNS, TLS on the Gateway, auth in front of it |
| CPU-based HPA | Autoscaling on request rate or queue depth (KEDA) |

## Not built yet

- **Guard limits:** one replica (two would race on the same route); latency is estimated from histogram
  buckets (0.1 and 0.25 s around the 100 ms target, so the 150 ms canary read as p95 243 ms; finer buckets
  would be more precise); it compares against the file's target, not against the stable version; and the
  "rehearsal" canary is v1, the only other version that passed the gate.
- **A real EKS run** with the bill published: needs an AWS account (the Terraform is ready and validated).
- **Claude behind the LLM gateway:** needs an API key; the hosted provider is a stand-in.
- **Request-driven scale from zero:** left out on purpose (see Decisions).
- **A second team's model.** Only the credit model is served; the fraud model is waiting on its real
  training data.
- **The CI workflow has not run**: the repo has no GitHub remote yet.
