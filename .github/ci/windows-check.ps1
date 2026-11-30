# Roda num PowerShell novo, com o perfil carregado: confere o que o `role init` deixou e usa o Granted de verdade.
# Chamado pelo job "windows-integracao" do CI, uma vez no Windows PowerShell 5.1 e outra no PowerShell 7.
$ErrorActionPreference = 'Stop'
"Edicao: $($PSVersionTable.PSEdition) $($PSVersionTable.PSVersion)"

if (-not (Get-Command role -CommandType Function -ErrorAction SilentlyContinue)) { throw 'o perfil nao carregou a funcao role' }
$assume = (Get-Command assume.ps1 -CommandType ExternalScript).Source
"assume.ps1: $assume"
role --version
role granted --version
if ($LASTEXITCODE -ne 0) { throw "role granted --version saiu com $LASTEXITCODE" }

# Perfil de mentira: o credential_process imprime credenciais temporarias que nao valem nada.
$dir = Join-Path $env:RUNNER_TEMP ("rr-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$cred = Join-Path $dir 'cred.ps1'
Set-Content -LiteralPath $cred -Value @'
Write-Output '{"Version":1,"AccessKeyId":"AKIAIOSFODNN7EXAMPLE","SecretAccessKey":"wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY","SessionToken":"token-de-mentira","Expiration":"2099-01-01T00:00:00Z"}'
'@
$posix = $cred -replace '\\', '/'
Set-Content -LiteralPath (Join-Path $dir 'config') -Value "[profile ci-fake]`ncredential_process = powershell -NoProfile -ExecutionPolicy Bypass -File $posix`nregion = us-east-1`n"
$env:AWS_CONFIG_FILE = (Join-Path $dir 'config')
$env:AWS_SHARED_CREDENTIALS_FILE = (Join-Path $dir 'credentials')

"--- saida crua do assumego (campos 0 a 12; as credenciais sao de mentira)"
$env:SHELL = 'ps'
$ErrorActionPreference = 'Continue'  # o Windows PowerShell 5.1 trata o stderr redirecionado de um programa nativo como erro
$raw = & assumego.exe ci-fake 2>$null
$ErrorActionPreference = 'Stop'
$fields = @("$raw" -split '\s+')
for ($i = 0; $i -lt $fields.Count; $i++) { "  $i = $($fields[$i])" }

"--- role assume ci-fake (o assume.ps1 do Granted, de verdade)"
role assume ci-fake
if ($LASTEXITCODE -ne 0) { throw "role assume saiu com $LASTEXITCODE" }
# Com ExportCredsToAWS o Granted grava as chaves no arquivo de credenciais (perfil -exported) em vez de so exporta-las
if ($env:AWS_PROFILE -notin 'ci-fake', 'ci-fake-exported') { throw "AWS_PROFILE inesperado: '$env:AWS_PROFILE'" }
"AWS_PROFILE=$env:AWS_PROFILE"

# Um perfil com credential_process nao traz a data de vencimento (o Granted imprime None no campo 6); os perfis SSO de verdade trazem.
# Para o `role sso` seguir o caminho dos SSO, um invólucro chama o assume.ps1 REAL e so acrescenta o vencimento que falta.
$shim = Join-Path $dir 'assume-shim.ps1'
Set-Content -LiteralPath $shim -Value @"
& '$assume' @args
`$code = `$LASTEXITCODE
if (-not `$env:AWS_CREDENTIAL_EXPIRATION) { `$env:AWS_CREDENTIAL_EXPIRATION = (Get-Date).ToUniversalTime().AddHours(1).ToString('o') }
exit `$code
"@
$global:_AwsAssume = $shim

"--- role sso ci-fake (assume, compartilha a sessao e troca para o perfil -exported)"
role sso ci-fake
if ($env:AWS_PROFILE -ne 'ci-fake-exported') { throw "AWS_PROFILE esperado ci-fake-exported, veio '$env:AWS_PROFILE'" }
if ($env:AWS_ACCESS_KEY_ID) { throw 'as credenciais nao deveriam ficar no terminal depois do role sso' }
$roleHome = Join-Path $env:APPDATA 'roleroster'
$state = [IO.File]::ReadAllText((Join-Path $roleHome 'state\current_profile')).Trim()
if ($state -ne 'ci-fake-exported') { throw "current_profile esperado ci-fake-exported, veio '$state'" }
$session = [IO.File]::ReadAllText((Join-Path $roleHome 'state\session'))
if ($session -notmatch 'renew=1') { throw "a sessao devia renovar sozinha: $session" }
$credentials = [IO.File]::ReadAllText($env:AWS_SHARED_CREDENTIALS_FILE)
if ($credentials -notmatch '\[ci-fake-exported\]') { throw 'o Granted nao gravou o perfil ci-fake-exported' }

"--- role sso --unset"
role sso --unset
if (Test-Path (Join-Path $roleHome 'state\current_profile')) { throw 'o --unset devia apagar o current_profile' }

"--- role doctor"
role doctor
"ok"
