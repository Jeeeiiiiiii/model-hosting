# GitOps for model endpoints: a lab Git repo (chart + serving/), its server, and the ApplicationSet.
#
#   scripts/gitops.ps1                         set up and publish
#   scripts/gitops.ps1 -Publish -Message "…"   only publish charts/ and serving/ (what merging a PR does)
#
# Argo CD itself is installed by ../model-signoff/scripts/gitops.ps1 on the same cluster.
param([switch]$Publish, [string]$Message = "Publish serving")
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "lib.ps1")
$gitops = Join-Path $script:LocalDir "gitops"
$bare = Join-Path $gitops "hosting-gitops.git"
$work = Join-Path $gitops "work"
function Invoke-Git { Invoke-Native git (@("-C", $work, "-c", "core.autocrlf=false", "-c", "user.name=Steven Carreon",
        "-c", "user.email=82487395+Jeeeiiiiiii@users.noreply.github.com") + $args) }

New-Item -ItemType Directory -Force $gitops | Out-Null
if (-not (Test-Path $bare)) {
    $null = Invoke-Native git @("-c", "core.autocrlf=false", "init", "-q", "--bare", "-b", "main", $bare)
    $null = Invoke-Native git @("-c", "core.autocrlf=false", "clone", "-q", $bare, $work)
}
foreach ($dir in "charts", "serving") {
    $target = Join-Path $work $dir
    if (Test-Path $target) { Remove-Item -Recurse -Force $target }
    Copy-Item -Recurse (Join-Path $script:RepoRoot $dir) $target
}
$null = Invoke-Git add -A
if (git -C $work status --porcelain) {
    $null = Invoke-Git commit -q -m $Message
    $null = Invoke-Git push -q origin main
    Write-Output "published: $(git -C $work log -1 --format='%h %s')"
} else { Write-Output "serving unchanged" }
if ($Publish) { return }

$server = docker ps -a --filter "name=^hosting-git$" --format "{{.State}}"
if (-not $server) {
    $null = Invoke-Native docker @("build", "-q", "-t", "lab-git-server:dev", (Join-Path $script:RepoRoot "deploy\kind\git-server"))
    $null = Invoke-Native docker @("run", "-d", "--name", "hosting-git", "--network", "kind", "--restart=no",
        "-v", "${bare}:/srv/hosting-gitops.git:ro", "lab-git-server:dev")
} elseif ($server -ne "running") { $null = Invoke-Native docker @("start", "hosting-git") }

$null = Invoke-Kubectl apply -f deploy/argocd/applicationset.yaml
Write-Output "Argo CD ApplicationSet watches serving/ in the lab repo"
