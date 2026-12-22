# The LLM gateway: Redis for budgets, Envoy Gateway with the Agent Router extension, the two
# providers, and one API key per team. Keys are generated here, kept in .local/llm-keys.json,
# and put in the cluster as a Secret; they never go into Git. Safe to re-run.
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "lib.ps1")
Push-Location $script:RepoRoot
try {
    Write-Output "mock hosted provider image"
    $null = Invoke-Native "docker" @("build", "-q", "-t", "llm-mock-provider:dev", "llm-gateway/mock-provider")
    $null = Invoke-Kind load docker-image llm-mock-provider:dev --name mlops

    Write-Output "Redis (token budget counters)"
    $null = Invoke-Kubectl apply -f llm-gateway/redis.yaml

    Write-Output "Envoy Gateway $script:EnvoyGatewayVersion with the Agent Router extension and rate limiting"
    $null = Invoke-Helm upgrade --install eg oci://docker.io/envoyproxy/gateway-helm --version $script:EnvoyGatewayVersion `
        -n envoy-gateway-system --create-namespace --wait --timeout 5m -f deploy/platform/values/envoy-gateway.yaml

    Write-Output "Agent Router $script:AgentRouterVersion (formerly Envoy AI Gateway)"
    $null = Invoke-Helm upgrade --install aieg-crd oci://docker.io/envoyproxy/ai-gateway-crds-helm `
        --version $script:AgentRouterVersion -n envoy-ai-gateway-system --create-namespace --wait
    $null = Invoke-Helm upgrade --install aieg oci://docker.io/envoyproxy/ai-gateway-helm `
        --version $script:AgentRouterVersion -n envoy-ai-gateway-system --create-namespace --wait --timeout 5m
    $null = Invoke-Kubectl -n envoy-gateway-system rollout restart deployment/envoy-gateway
    $null = Invoke-Kubectl -n envoy-gateway-system rollout status deployment/envoy-gateway --timeout=180s

    Write-Output "gateway, budgets, fallback, providers"
    $null = Invoke-Kubectl apply -f llm-gateway/gateway.yaml

    $keysFile = Join-Path $script:LocalDir "llm-keys.json"
    if (-not (Test-Path $keysFile)) {
        $keys = [ordered]@{}
        foreach ($team in "credit-risk", "fraud") { $keys[$team] = "sk-lab-" + [guid]::NewGuid().ToString("N") }
        [IO.File]::WriteAllText($keysFile, ($keys | ConvertTo-Json))
    }
    $keys = Get-Content $keysFile -Raw | ConvertFrom-Json
    $literals = @($keys.PSObject.Properties | ForEach-Object { "--from-literal=$($_.Name)=$($_.Value)" })
    $secret = Invoke-Native "kubectl" (@("--kubeconfig", $script:Kubeconfig, "-n", "llm", "create", "secret", "generic",
            "team-api-keys") + $literals + @("--dry-run=client", "-o", "yaml"))
    $tmp = Join-Path $script:LocalDir "team-api-keys.yaml"
    [IO.File]::WriteAllText($tmp, ($secret -join "`n"))
    $null = Invoke-Kubectl apply -f $tmp
    Remove-Item $tmp
    $null = Invoke-Kubectl -n llm rollout status deployment/hosted-provider --timeout=180s
    Write-Output "waiting for the local model to download (first run only)"
    $null = Invoke-Kubectl -n llm rollout status deployment/ollama --timeout=900s
    Write-Output "LLM gateway ready; team keys in .local/llm-keys.json"
} finally { Pop-Location }
