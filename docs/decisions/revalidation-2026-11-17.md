# Decision revalidation: model-hosting (2026-11-17)

**Depth:** standard (currency for everything; practitioner research for the gateway, serving and cost decisions)
**Scope:** whole project
**Constraints assumed:** laptop kind cluster (shared with model-signoff), Docker ~7.5 GB, no GPU, no AWS credentials, no LLM API key.

## Summary
| Verdict | Count |
|---|---|
| KEEP | 11 |
| WATCH | 4 |
| CHANGE | 1 (a recorded reason is now wrong; the design itself stands) |
| OUT OF SCOPE | 1 |

**Proposed actions (need approval):**
1. ✅ *Applied 2026-11-17 (README canary section and Decisions table).* **Correct the canary reasoning** in the README and ADR 0006. KServe 0.20/0.21 added canary rollouts and HTTPRoute traffic splitting in Standard mode, so "KServe's canary needs Knative" is no longer true for the pinned version. The guard is still justified (see 0006), but for different reasons.
2. **Optional experiment (interview value):** run KServe's native Standard-mode canary next to the guard and write up the comparison (what native gives, what the guard adds, the Argo CD conflict).
3. **Hold Envoy Gateway at 1.9.x** until an Agent Router release supports Envoy Gateway 1.10 (Agent Router v1.2.1 is built against Envoy Gateway v1.9.2).
4. **Low-priority version bumps**, then re-run all four scenarios: Argo CD 3.5.7 → 3.6.1, KEDA 2.20.2 → 2.21.1, cert-manager v1.20.5 → v1.21.3, OpenCost chart 2.5.33 → 2.5.34, EKS module 21.28.1 → 21.30.0, VPC module 6.7.2 → 6.8.0, AWS provider → 6.73.
5. **Check KServe's own `autoscalerClass: keda`** for InferenceServices. If it supports cron triggers, the chart's own ScaledObject template could go.
6. If this ever ships beyond the lab, use **Valkey** (BSD) instead of Redis 8 (RSALv2/SSPLv1/AGPLv3) for the rate-limit store, after checking Envoy ratelimit compatibility.

## Build vs. reuse (added 2026-11-18)
| Custom component | Job | Existing tools | Coverage | Verdict | Reason |
|---|---|---|---|---|---|
| `model-server/` (FastAPI, KServe V1 protocol) | Load an exact MLflow version in skops format, refuse gate-failed versions, export metrics | KServe sklearn/xgboost servers (pickle/joblib); **MLServer** with its MLflow runtime (Apache-2.0, repo active, but last release 1.7.1 was June 2025); `mlflow models serve` | partial | **JUSTIFIED BUILD** | Stock servers don't load skops with named trusted types or check the gate. MLServer's slow release cadence weakens it as a drop-in; whether its MLflow runtime handles skops is still unchecked. |
| `release-guard/` | Automatic canary analysis and rollback | KServe 0.21 native canary (traffic split, manual promotion); Argo Rollouts + Gateway API plugin; Flagger | partial | **JUSTIFIED BUILD** | See 0006: adds analysis and avoids fighting Argo CD. |
| `schema/serving.schema.json` + `scripts/validate.py` + `charts/model-endpoint` (the paved road) | One file per model → validated → endpoint | Backstage software templates; Score (workload spec); Kratix / Crossplane compositions; KServe itself | partial | **JUSTIFIED BUILD** (thin) | JSON Schema + a Helm chart + an ApplicationSet is the minimal, common form of a paved road. At real scale a team would put a Backstage template in front of it. |
| `llm-gateway/` | Keys, budgets, fallback | Agent Router (used) | full | ✔ already reused (config only) | — |
| `llm-gateway/mock-provider` | Stand-in hosted provider that can fail | A real provider API key | — | **JUSTIFIED BUILD** | No API key in the lab; swapping it for Claude is a backend and a credential. |
| `terraform/modules/*` | Platform cluster, per-team namespaces | terraform-aws-modules EKS and VPC (wrapped) | full | ✔ **WRAP** already | Thin modules over the community ones. |

## Decisions

### 0001 KServe in Standard mode — **KEEP**
- **In use:** KServe v0.21.0 · **Latest:** v0.21.0 (2026-09-25) · **Licence:** Apache-2.0
- **Job:** turns a serving file into a Deployment, autoscaler and HTTPRoute.
- **Currency:** current. Standard mode gained canary support (0.20, #5672) and HTTPRoute canary splitting (0.21, #5912); KEDA is the documented autoscaling path in Standard mode.
- **Alternatives today:** KServe Serverless mode (Knative: scale-to-zero, more systems to run); plain Deployments plus own chart (less to learn, no inference protocol or ecosystem); Seldon Core 2 (BSL licence since 2024); BentoML/Ray Serve (Python-first, own deployment model).
- **Practitioner view:** KServe is fine for classic models; LLM serving pushes teams to specialised runtimes (r/mlops 2026 thread). Security/governance gaps come from loose model storage, not KServe itself (r/mlops).
- **Fit:** Standard mode avoids Knative/Istio on a 7.5 GB laptop. ✔
- **Trigger to revisit:** a KServe release changing Standard-mode defaults; LLM workloads (look at LLMInferenceService / llm-d).
- **Sources:** [KServe v0.21.0 release](https://github.com/kserve/kserve/releases/tag/v0.21.0), [v0.20.0 release](https://github.com/kserve/kserve/releases/tag/v0.20.0), [KEDA autoscaler docs](https://kserve.github.io/website/docs/model-serving/predictive-inference/autoscaling/keda-autoscaler), [r/mlops production ML infrastructure in 2026](https://www.reddit.com/r/mlops/comments/1r1hcgr/whats_your_production_ml_infrastructure_in_2026/)

### 0002 Gateway API on Envoy Gateway — **WATCH**
- **In use:** Envoy Gateway v1.9.3 · **Latest:** v1.10.0 (2026-11-06; Gateway API 1.6.x) · **Licence:** Apache-2.0
- **Currency:** one minor behind. The v1.9.2 notes carry CVE-2026-35189 guidance; v1.9.3 is after that.
- **Alternatives:** kgateway, Istio gateway, NGINX Gateway Fabric, Traefik. Not ingress-nginx: retirement confirmed (announced 2025-11-11, best-effort maintenance ended March 2026).
- **Why WATCH:** upgrading to 1.10 is coupled to Agent Router, which v1.2.1 builds against Envoy Gateway v1.9.2.
- **Trigger:** an Agent Router release supporting Envoy Gateway 1.10, or a security fix only in 1.10.
- **Sources:** [Envoy Gateway v1.10.0](https://github.com/envoyproxy/gateway/releases/tag/v1.10.0), [Agent Router v1.2.1 notes](https://github.com/theagentrouter/agent-router/releases/tag/v1.2.1), [Ingress NGINX retirement](https://kubernetes.io/blog/2025/11/11/ingress-nginx-retirement/), [Steering/SRC statement 2026-01-29](https://www.kubernetes.io/blog/2026/01/29/ingress-nginx-statement/)

### 0003 Version pinned in Git, not an alias — **KEEP**
- **Job:** what runs is what was reviewed; rollback is a revert.
- **Best practice:** matches GitOps practice. A r/mlops thread on KServe + S3 describes a rollback failing because model files had no real versioning scheme, which is the failure this decision prevents.
- **Alternatives:** follow the registry alias (`@champion`), faster but bypasses review; the KServe `storageUri` with a mutable path.
- **Sources:** [r/mlops: security and governance gaps in KServe + S3](https://www.reddit.com/r/mlops/comments/1nf2yzo/the_security_and_governance_gaps_in_kserve_s3/)

### 0004 A small custom model server — **KEEP** (alternatives not researched in depth)
- **In use:** FastAPI + mlflow-skinny 3.18.0 (latest) + skops; KServe V1 protocol.
- **Job:** loads MLflow 3's skops format with named trusted types, refuses gate-failed versions, exports metrics.
- **Alternatives:** KServe sklearn/xgboost servers (expect joblib/pickle); **MLServer** with its MLflow runtime (not evaluated here, gap); `mlflow models serve`.
- **Trigger:** if MLServer's MLflow runtime handles skops models and gate checks via a hook, the custom server could go.

### 0005 One ApplicationSet over `serving/*.yaml` — **KEEP**
- **In use:** Argo CD v3.5.7 · **Latest:** v3.6.1 (2026-11-04).
- **Practitioner view:** GitHub Actions for build, Argo CD for deploy is the common pattern (r/mlops 2026).
- **Sources:** [Argo CD releases](https://github.com/argoproj/argo-cd/releases)

### 0006 Canary at the route, by a small guard — **CHANGE (the recorded reason)**
- **What changed:** the README says "KServe's own canary needs its serverless mode (Knative)". Since **KServe 0.20** Standard mode has canary predictors, and **0.21** splits traffic on the HTTPRoute by weight, gated on canary readiness (#5672, #5912, #5984).
- **What KServe's native canary does *not* do:** no metric analysis, no automatic promotion or rollback (both are spec edits), no autoscaling on canaries ("deferred" in #5672).
- **Why the guard still stands:** it adds the automatic analysis and rollback. It also avoids a real conflict: KServe's canary percentage lives in the InferenceService spec, which Argo CD syncs from Git, so an automatic controller changing it would fight Argo CD unless that field is excluded from sync.
- **Other alternatives:** Argo Rollouts with the Gateway API traffic-router plugin (edits HTTPRoute weights, which suits Gateway API; the plugin is listed as alpha in at least one vendor guide), and Flagger (both would also manage the Deployment KServe owns).
- **Proposed:** fix the README/ADR wording; optionally the comparison experiment (action 2).
- **Sources:** [KServe #5672](https://github.com/kserve/kserve/pull/5672), [#5912](https://github.com/kserve/kserve/pull/5912), [v0.21.0 notes](https://github.com/kserve/kserve/releases/tag/v0.21.0), [Gateway API plugin docs](https://rollouts-plugin-trafficrouter-gatewayapi.readthedocs.io/), [API7 guide (alpha status)](https://docs.api7.ai/ingress-controller/canary-releases/argo-rollouts)

### 0007 Guard reads pod `/metrics` directly — **OUT OF SCOPE**
- Production would query Prometheus (aggregated across replicas, finer histograms, history). The lab avoids running Prometheus for the guard. Already listed under "Not built yet".

### 0008 Platform owns probes, security, labels — **KEEP**
- A standard platform-engineering pattern ("paved road"). Nothing has changed.

### 0009 Scale to zero on a schedule (KEDA cron) — **KEEP**
- **In use:** KEDA 2.20.2 · **Latest:** v2.21.1 (2026-11-15).
- **Reason re-checked:** the KEDA HTTP add-on still calls itself beta and not recommended for production; its maintainers point to a commercial scaler for production. Pod metrics can't trigger scale-from-zero (no pod at zero), so request-driven scale-up needs an external signal (Red Hat llm-d docs).
- **WATCH item:** KServe documents `autoscalerClass: keda` for Standard mode. The chart uses `external` plus its own ScaledObject; switching might simplify it if cron triggers are supported (action 5).
- **Sources:** [KEDA HTTP add-on](https://github.com/kedacore/http-add-on), [KServe KEDA docs](https://kserve.github.io/website/docs/model-serving/predictive-inference/autoscaling/keda-autoscaler), [Red Hat: KServe autoscaling with KEDA](https://developers.redhat.com/articles/2025/09/23/how-set-kserve-autoscaling-vllm-keda)

### 0010 OpenCost, grouped by a team label — **KEEP**
- **In use:** chart 2.5.33 · **Latest:** 2.5.34 (OpenCost v1.121.4) · CNCF incubating.
- **Practitioner view:** sparse in this run; the lab already hit the two classic pitfalls (default prices, label allowlist) and documented them.
- **Sources:** [opencost-helm-chart releases](https://github.com/opencost/opencost-helm-chart/releases), [r/kubernetes: OpenCost to CNCF incubating](https://www.reddit.com/r/kubernetes/comments/1ggjcso/opencost_advances_to_cncf_incubating_status/)

### 0011 Agent Router on the existing Envoy Gateway — **KEEP / WATCH**
- **In use:** v1.2.1 · **Latest:** v1.2.1 (2026-11-06) · Apache-2.0 · renamed from Envoy AI Gateway and joined the Agentic AI Foundation (Sept 2026); the 1.x compatibility commitment continues and CRDs/API group are unchanged.
- **Alternatives:** **LiteLLM** (most used, quickest start; users report maintenance overhead and one upgrade that took down routing in production), **agentgateway** (Linux Foundation; recommended repeatedly in a 2026 r/kubernetes thread on Kubernetes LLM gateways, including by a maintainer), Kong AI Gateway, managed gateways.
- **Community split:** Kubernetes-native teams lean agentgateway or Envoy-based; app teams lean LiteLLM.
- **WATCH:** agentgateway's momentum; revisit if MCP/agent features matter more (plan 03).
- **Sources:** [Agent Router v1.2.1](https://github.com/theagentrouter/agent-router/releases/tag/v1.2.1), [AAIF: Agent Router joins](https://aaif.io/blog/agent-router-joins-aaif), [r/kubernetes: LLM gateway for Kubernetes](https://www.reddit.com/r/kubernetes/comments/1uboank/how_would_you_design_an_llm_gateway_for/), [r/LLMDevs: LiteLLM alternatives after prod outage](https://www.reddit.com/r/LLMDevs/comments/1v2mbno/litellm_alternatives_after_prod_outage_anyone/), [r/LLMDevs: evaluated 5 AI gateways](https://www.reddit.com/r/LLMDevs/comments/1u91jk0/my_team_evaluated_5_ai_gateways_for_deployment/)

### 0012 Terraform: EKS + Pod Identity modules — **KEEP**
- **In use:** terraform-aws-eks 21.28.1 (latest 21.30.0), terraform-aws-vpc 6.7.2 (latest 6.8.0), AWS provider ~> 6.72 (latest 6.73.0).
- **Gap:** EKS 1.34 support window not checked this run.

### Supporting tools
| Tool | In use | Latest | Verdict |
|---|---|---|---|
| cert-manager | v1.20.5 | v1.21.3 | KEEP (check the support window when bumping) |
| metrics-server | chart 3.13.1 | app v0.9.1 | KEEP (chart latest not checked) |
| Prometheus (community `prometheus` chart) | 29.47.1 | not checked | KEEP |
| MLflow | 3.18.0 | 3.18.0 | KEEP |
| Ollama | 0.40.13 | v0.40.16 | KEEP |
| Redis (rate-limit store) | 8.2.4 | 8.10.3 | **WATCH**: tri-licence RSALv2/SSPLv1/AGPLv3 since Redis 8; fine for a lab; Valkey (BSD-3) is the permissive fork |

## Gaps
- MLServer's MLflow runtime was not evaluated (0004).
- EKS 1.34 support dates and the Prometheus/metrics-server chart latest versions were not checked.
- Envoy ratelimit compatibility with Valkey was not checked.
- Reddit threads carry no visible dates in the reader output; IDs suggest 2025–2026.
- No practitioner research on ApplicationSet or Terraform modules at this depth.
