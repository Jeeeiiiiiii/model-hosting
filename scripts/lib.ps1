# Shared paths and helpers. Dot-source it.
# The platform runs on the kind cluster "mlops" created by ../model-signoff (it serves that project's models).
$script:RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$script:LocalDir = Join-Path $script:RepoRoot ".local"
$script:Kubeconfig = if ($env:KUBECONFIG_MLOPS) { $env:KUBECONFIG_MLOPS } else {
    (Resolve-Path (Join-Path $script:RepoRoot "..\model-signoff\.local\kubeconfig.yaml")).Path }
$script:KindExe = Join-Path $env:LOCALAPPDATA "Programs\kind\kind.exe"

$script:CertManagerVersion = "v1.20.5"
$script:EnvoyGatewayVersion = "v1.9.3"
$script:KServeVersion = "v0.21.0"
$script:MetricsServerVersion = "3.13.1"   # Helm chart version
$script:KedaVersion = "2.20.2"
$script:PrometheusChartVersion = "29.47.1"
$script:OpenCostChartVersion = "2.5.33"
$script:AgentRouterVersion = "v1.2.1"

function Invoke-Native([string]$Exe, [string[]]$Arguments) {
    $ErrorActionPreference = "Continue"
    $output = & $Exe @Arguments 2>&1 | ForEach-Object { "$_" }
    if ($LASTEXITCODE -ne 0) { throw "$Exe $($Arguments -join ' ') failed: $($output -join "`n")" }
    $output
}
function Invoke-Kind { Invoke-Native $script:KindExe $args }
function Invoke-Kubectl { Invoke-Native "kubectl" (@("--kubeconfig", $script:Kubeconfig) + $args) }
# Helm with its own repository list and cache, so repos added elsewhere on this machine
# (a broken one made every install fail) don't affect this project.
New-Item -ItemType Directory -Force $script:LocalDir | Out-Null
$env:HELM_REPOSITORY_CONFIG = Join-Path $script:LocalDir "helm-repositories.yaml"
$env:HELM_REPOSITORY_CACHE = Join-Path $script:LocalDir "helm-cache"
function Invoke-Helm { Invoke-Native "helm" (@("--kubeconfig", $script:Kubeconfig) + $args) }
