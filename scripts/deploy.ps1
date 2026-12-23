# Install the serving platform on the mlops cluster: cert-manager, Envoy Gateway (Gateway API),
# KServe in Standard mode, the shared Gateway, and the model-server image. Safe to re-run.
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "lib.ps1")
Push-Location $script:RepoRoot
try {
    Write-Output "model-server image"
    $revision = git describe --always --dirty --abbrev=40 "--exclude=*"
    if ($LASTEXITCODE -ne 0 -or -not $revision) { throw "can't tell which commit this is; the image would be unidentifiable" }
    $null = Invoke-Native "docker" @("build", "-q", "--build-arg", "REVISION=$revision", "-t", "model-server:dev", "model-server")
    $null = Invoke-Kind load docker-image model-server:dev --name mlops
    $null = Invoke-Native "docker" @("build", "-q", "-t", "release-guard:dev", "release-guard")
    $null = Invoke-Kind load docker-image release-guard:dev --name mlops

    Write-Output "cert-manager $script:CertManagerVersion (KServe's webhooks need certificates)"
    $null = Invoke-Kubectl apply --server-side --force-conflicts -f "https://github.com/cert-manager/cert-manager/releases/download/$script:CertManagerVersion/cert-manager.yaml"
    $null = Invoke-Kubectl -n cert-manager rollout status deployment/cert-manager-webhook --timeout=300s

    Write-Output "Envoy Gateway $script:EnvoyGatewayVersion (also installs the Gateway API CRDs)"
    $null = Invoke-Helm upgrade --install eg oci://docker.io/envoyproxy/gateway-helm --version $script:EnvoyGatewayVersion `
        -n envoy-gateway-system --create-namespace --wait --timeout 5m

    Write-Output "KServe $script:KServeVersion, Standard mode (plain Deployments + HPA, no Knative)"
    $null = Invoke-Helm upgrade --install kserve-crd oci://ghcr.io/kserve/charts/kserve-crd --version $script:KServeVersion --wait
    if (-not (kubectl --kubeconfig $script:Kubeconfig get namespace kserve --ignore-not-found 2>$null)) { $null = Invoke-Kubectl create namespace kserve }
    $null = Invoke-Kubectl apply -f deploy/platform/gateway.yaml
    $null = Invoke-Helm upgrade --install kserve oci://ghcr.io/kserve/charts/kserve-resources --version $script:KServeVersion `
        -n kserve --wait --timeout 5m `
        --set kserve.controller.deploymentMode=Standard `
        --set kserve.controller.gateway.ingressGateway.enableGatewayApi=true `
        --set kserve.controller.gateway.ingressGateway.kserveGateway=kserve/kserve-ingress-gateway
    Write-Output "metrics-server $script:MetricsServerVersion (the HPA needs CPU metrics)"
    # Chart by URL: `--repo` trips over unrelated broken repos in the local Helm cache.
    $null = Invoke-Helm upgrade --install metrics-server `
        "https://github.com/kubernetes-sigs/metrics-server/releases/download/metrics-server-helm-chart-$script:MetricsServerVersion/metrics-server-$script:MetricsServerVersion.tgz" `
        -n kube-system --wait --set "args={--kubelet-insecure-tls}"
    Write-Output "KEDA $script:KedaVersion (scale to zero outside a serving file's schedule)"
    $null = Invoke-Helm upgrade --install keda keda --repo https://kedacore.github.io/charts --version $script:KedaVersion `
        -n keda --create-namespace --wait --timeout 5m

    Write-Output "Prometheus + OpenCost (cost per team)"
    $null = Invoke-Helm upgrade --install prometheus prometheus --repo https://prometheus-community.github.io/helm-charts `
        --version $script:PrometheusChartVersion -n prometheus --create-namespace --wait --timeout 5m `
        -f deploy/platform/values/prometheus.yaml
    $null = Invoke-Helm upgrade --install opencost opencost --repo https://opencost.github.io/opencost-helm-chart `
        --version $script:OpenCostChartVersion -n opencost --create-namespace --wait --timeout 5m `
        -f deploy/platform/values/opencost.yaml

    Write-Output "release guard"
    $null = Invoke-Kubectl apply -f deploy/platform/release-guard.yaml
    $null = Invoke-Kubectl -n model-hosting-system rollout restart deployment/release-guard
    $null = Invoke-Kubectl -n model-hosting-system rollout status deployment/release-guard --timeout=120s
    Write-Output "serving platform ready"
} finally { Pop-Location }
