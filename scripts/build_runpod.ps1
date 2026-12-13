[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidatePattern('^[a-z0-9][a-z0-9._/-]*$')]
    [string]$Repository,
    [switch]$Probe,
    [switch]$Push,
    [ValidatePattern('^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,100}$')]
    [string]$Tag = 'v22-r13-1'
)
$ErrorActionPreference = 'Stop'
function Invoke-StudioDocker {
    & docker @args
    if ($LASTEXITCODE -ne 0) { throw "Docker $($args[0]) failed (exit $LASTEXITCODE)." }
}
if ($Probe) {
    $Tag += '-probe'
    $recipe = 'Dockerfile.probe'
    $python = 'python'
} else {
    $recipe = 'Dockerfile'
    $python = '/elevation-studio-pod/.venv/bin/python'
}
$image = "$($Repository):$Tag"
$container = 'studio-smoke-' + [guid]::NewGuid().ToString('N')
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    Invoke-StudioDocker version
    Invoke-StudioDocker buildx build --platform linux/amd64 --load -f $recipe -t $image .
    $platform = Invoke-StudioDocker image inspect --format '{{.Os}}/{{.Architecture}}' $image
    if ($platform -ne 'linux/amd64') { throw "Unexpected image architecture $platform" }
    Write-Host "Starting an isolated local container for $image"
    $id = Invoke-StudioDocker run --detach --network none --name $container -e SERVERLESS_MODE=http -e PORT=8765 -e PORT_HEALTH=8765 -e DOWNLOAD_MODELS=0 -e DOWNLOAD_GDRIVE_PRODUCTS=0 -e DATA_DIR=/tmp/alex-check $image
    try {
        $check = @"
import sys,time,json
from urllib.request import build_opener, ProxyHandler
http=build_opener(ProxyHandler({}))
def get(path):
    with http.open('http://127.0.0.1:8765/'+path, timeout=3) as response:
        assert response.status==200
        return response.read()
deadline=time.monotonic()+40
while True:
    try:
        get('ping')
        break
    except OSError:
        if time.monotonic()>deadline:
            raise
        time.sleep(.25)
page=get('')
if sys.argv[1]=='Dockerfile.probe':
    assert json.loads(page)['service']=='alex-probe-r13-github'
else:
    assert b'ALEX' in page
    status=json.loads(get('api/health'))
    assert status['engine']=='idle' and status['active_project'] is None, status
    assert json.loads(get('api/projects'))['projects']==[]
    print(status)
print('Container HTTP check passed')
"@
        $check | & docker exec -i $id $python - $recipe
        if ($LASTEXITCODE -ne 0) { throw 'Container startup check failed. Skipping publication.' }
    } finally {
        try { & docker logs --tail 50 $id } finally { Invoke-StudioDocker rm -f $id | Out-Null }
    }
    if ($Push) {
        Invoke-StudioDocker push $image
        Invoke-StudioDocker buildx imagetools inspect $image
        Write-Host "Published $image. Check the digest above before editing RunPod."
    } else {
        Write-Host "Local checks complete for $image. Nothing was pushed."
    }
} finally {
    Pop-Location
}
