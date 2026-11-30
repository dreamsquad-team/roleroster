# roleroster no PowerShell (Windows PowerShell 5.1 e PowerShell 7): a funcao `role` e a renovacao
# automatica das credenciais.
# Ligado pelo `role init`, que grava no perfil do PowerShell um bloco com uma unica linha:
#   . '<pasta do roleroster>\shell\roleroster.ps1'
#
# So ficam aqui as funcoes que precisam alterar o terminal atual (AWS_PROFILE e as credenciais).
# A logica de verdade esta no pacote Python (comando `roleroster`).
#
# Tudo e definido no escopo global (function global:, $global:): o `role init` recarrega este arquivo
# de dentro da funcao `role`, e o que fosse local sumiria no fim dela.
#
#   role sso [termos] [flags]      sync dos perfis, escolha com busca e assume
#   role console [termos] [flags]  sync dos perfis, escolha com busca e abre o console
#   role assume ...                o assume do Granted, no terminal atual
#   -i, --inactives    inclui os projetos inativos (por padrao ficam de fora)
#   -n, --no-renew     (sso) nao renova as credenciais sozinho (por padrao renova por ate 12 h)
#   -U, --unset        (sso) limpa o terminal, o perfil compartilhado e as credenciais
#   -S, --squads       escolhe de quais squads listar os perfis
#   -B, --setup        (sso) refaz o trecho inicial do config (sso-session e perfil base)
#   -T, --status       (sso) ate quando a credencial vale
#   role <qualquer outro>          vai para o `roleroster` (sync, squads, status, init...) e,
#                                  se nao for dele, para o Granted
#
# O assume do Granted para PowerShell (assume.ps1) muda as variaveis de ambiente do processo, entao
# basta chama-lo: nao precisa de dot-sourcing (o `exit` dele so encerra o proprio script).

$global:_RoleLoads = 1 + [int]$global:_RoleLoads  # quantas vezes este arquivo foi lido neste terminal (os testes contam)
$global:_RoleIsWindows = [Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT
if ($env:ROLEROSTER_HOME) {
    $global:_RoleHome = $env:ROLEROSTER_HOME
} elseif ($global:_RoleIsWindows) {
    $global:_RoleHome = Join-Path $(if ($env:APPDATA) { $env:APPDATA } else { Join-Path $HOME 'AppData\Roaming' }) 'roleroster'
} else {
    $global:_RoleHome = Join-Path $(if ($env:XDG_CONFIG_HOME) { $env:XDG_CONFIG_HOME } else { Join-Path $HOME '.config' }) 'roleroster'
}
$global:_RoleState = Join-Path $global:_RoleHome 'state'
$global:_AwsStateFile = Join-Path $global:_RoleState 'current_profile'
$global:_AwsSessionFile = Join-Path $global:_RoleState 'session'
$global:_AwsRenewLock = Join-Path $global:_RoleState 'renew.lock'
$global:_AwsExportSuffix = '-exported'
$global:_AwsRenewMargin = 600    # renova quando faltam menos de 10 min para a credencial vencer
$global:_AwsRenewBackoff = 300   # depois de uma falha, este terminal espera 5 min para tentar de novo
if ($null -eq $global:_AwsRenewRetryAt) { $global:_AwsRenewRetryAt = 0 }
$global:_AwsNoRenew = $false
$global:_RoleUtf8 = New-Object System.Text.UTF8Encoding($false)

# ---------------------------------------------------------------- onde estao o Granted e o roleroster

# O role init instala o Granted numa pasta propria (sem administrador); o assume chama o assumego pelo PATH.
if ($global:_RoleIsWindows) {
    $global:_RoleLocalBin = Join-Path $(if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $HOME 'AppData\Local' }) 'roleroster\bin'
    $global:_RoleAssumego = 'assumego.exe'
} else {
    $global:_RoleLocalBin = Join-Path $HOME '.local/bin'
    $global:_RoleAssumego = 'assumego'
}
if ((Test-Path -LiteralPath (Join-Path $global:_RoleLocalBin $global:_RoleAssumego)) -and
    (@($env:PATH -split [IO.Path]::PathSeparator) -notcontains $global:_RoleLocalBin)) {
    $env:PATH = $env:PATH + [IO.Path]::PathSeparator + $global:_RoleLocalBin
}
# GRANTED_ALIAS_CONFIGURED evita que o Granted ofereca instalar o alias dele.
$env:GRANTED_ALIAS_CONFIGURED = 'true'

# Acha o assume.ps1 do Granted: no PATH ou na pasta do role init. Roda de novo antes de cada uso, porque o
# Granted pode ter sido instalado depois que este terminal abriu. Devolve $false se nao achou.
function global:_AwsFindAssume {
    $candidates = @()
    $found = Get-Command 'assume.ps1' -CommandType ExternalScript -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { $candidates += $found.Source }
    $candidates += (Join-Path $global:_RoleLocalBin 'assume.ps1')
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            $global:_AwsAssume = $candidate
            return $true
        }
    }
    $global:_AwsAssume = $candidates[-1]
    return $false
}
[void](_AwsFindAssume)

# O programa `roleroster` (e nao a funcao `role`, que chama este).
function global:_RoleBin {
    $found = Get-Command 'roleroster' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { return $found.Source }
    return 'roleroster'
}

function global:_AwsProfiles {
    & (_RoleBin) @args
}

# ---------------------------------------------------------------- mensagens

# Mesmo padrao do restante do roleroster: ok feito, fail erro, o resto informacao (cinza).
# Os simbolos Unicode so onde o terminal os mostra (Windows Terminal, VS Code, UTF-8); no resto, ASCII.
function global:_RoleSay {
    param([string]$Kind, [string]$Text)
    $unicode = $env:WT_SESSION -or $env:TERM_PROGRAM -or ([Console]::OutputEncoding.CodePage -eq 65001)
    switch ($Kind) {
        'ok' { $glyph = if ($unicode) { [string][char]0x2714 } else { '+' }; $color = 'Green' }
        'fail' { $glyph = if ($unicode) { [string][char]0x2716 } else { 'x' }; $color = 'Red' }
        default { $glyph = if ($unicode) { [string][char]0x203A } else { '>' }; $color = 'DarkGray' }
    }
    Write-Host $glyph -ForegroundColor $color -NoNewline
    Write-Host " $Text"
}

function global:_AwsNeedGranted {
    if ($global:_AwsAssume -and (Test-Path -LiteralPath $global:_AwsAssume)) { return $true }
    if (_AwsFindAssume) { return $true }
    _RoleSay 'fail' 'O Granted não está instalado. Rode role init para instalar.'
    return $false
}

# ---------------------------------------------------------------- .env

# Exporta AWS_CONFIG_FILE e AWS_SHARED_CREDENTIALS_FILE escolhidos no onboarding
# (ficam no .env), para a AWS CLI e o Granted lerem os mesmos arquivos do roleroster.
# O que ja estiver definido no terminal tem prioridade e nao e sobrescrito.
# As preferencias (ROLEROSTER_BROWSER, _CONSOLE_MODE, _CONSOLE_PROFILE, _RENEW_NOTICES) so
# existem no .env: sao sempre relidas, para `role browser` e `role notices` valerem na hora.
function global:_AwsLoadFiles {
    $envFile = Join-Path $global:_RoleHome '.env'
    if (-not (Test-Path -LiteralPath $envFile)) { return }
    foreach ($line in [IO.File]::ReadAllLines($envFile, $global:_RoleUtf8)) {
        $line = $line.TrimStart()
        if ($line.StartsWith('export ')) { $line = $line.Substring(7) }
        $split = $line.IndexOf('=')
        if ($split -lt 1) { continue }
        $key = $line.Substring(0, $split)
        $value = $line.Substring($split + 1) -replace '["'']', ''
        if ($value.StartsWith('~')) { $value = $HOME + $value.Substring(1) }
        switch ($key) {
            'AWS_CONFIG_FILE' { if (-not $env:AWS_CONFIG_FILE) { $env:AWS_CONFIG_FILE = $value } }
            'AWS_SHARED_CREDENTIALS_FILE' { if (-not $env:AWS_SHARED_CREDENTIALS_FILE) { $env:AWS_SHARED_CREDENTIALS_FILE = $value } }
            'ROLEROSTER_BROWSER' { $env:ROLEROSTER_BROWSER = $value }
            'ROLEROSTER_CONSOLE_MODE' { $env:ROLEROSTER_CONSOLE_MODE = $value }
            'ROLEROSTER_CONSOLE_PROFILE' { $env:ROLEROSTER_CONSOLE_PROFILE = $value }
            'ROLEROSTER_RENEW_NOTICES' { $env:ROLEROSTER_RENEW_NOTICES = $value }
        }
    }
}
_AwsLoadFiles

# ---------------------------------------------------------------- argumentos

# Flags que nao precisam de perfil: vao direto ao assume, sem sync nem busca.
function global:_AwsIsPassthrough {
    param([string[]]$Arguments)
    foreach ($argument in $Arguments) {
        if ($argument -in '--unset', '--un', '--help', '-h', '--version', '-v') { return $true }
    }
    return $false
}

# Sincroniza os perfis. So cancelar a configuracao (Ctrl-C, saida 130)
# interrompe o comando; qualquer outra falha so avisa e segue com o config atual.
#
# Os resultados das funcoes que chamam o roleroster ou o assume ficam em variaveis ($global:_RoleOk,
# $global:_RoleCode) e nao em `return`: o que um programa imprime entra no retorno da funcao, e capturar a
# saida tiraria o terminal dos programas interativos (a configuracao, o login).
function global:_AwsSync {
    param([string[]]$Arguments)
    _AwsProfiles sync @Arguments
    $global:_RoleCode = $LASTEXITCODE
    _AwsLoadFiles  # o onboarding pode ter acabado de gravar os arquivos da AWS
    $global:_RoleOk = ($global:_RoleCode -ne 130)
}

# Formas curtas das nossas flags, escolhidas para nao colidir com as do assume.
function global:_AwsExpandShort {
    param([string[]]$Arguments)
    $map = @{ '-S' = '--squads'; '-B' = '--setup'; '-T' = '--status'; '-U' = '--unset'; '-n' = '--no-renew' }
    $result = @()
    foreach ($argument in $Arguments) {
        if ($map.ContainsKey($argument)) { $result += $map[$argument] } else { $result += $argument }
    }
    return $result  # o chamador usa @(...): um item so ou nenhum continua sendo um array
}

# -i/--inactives e --no-renew sao nossas, nao do assume: saem dos argumentos.
# Devolve @{ Inactive = @() ou @('--inactives'); NoRenew = $bool; Rest = @(...) }.
function global:_AwsSplitFlags {
    param([string[]]$Arguments)
    $split = @{ Inactive = @(); NoRenew = $false; Rest = @() }
    foreach ($argument in $Arguments) {
        if ($argument -eq '-i' -or $argument -eq '--inactives') { $split.Inactive = @('--inactives') }
        elseif ($argument -eq '--no-renew') { $split.NoRenew = $true }
        else { $split.Rest += $argument }
    }
    return $split
}

# Os termos digitados (ate a primeira flag) viram a busca. Devolve o perfil escolhido seguido das flags
# (ou $null se o usuario cancelou). Sem fzf, repassa tudo ao seletor do Granted.
function global:_AwsChoose {
    param([string[]]$Inactive, [string[]]$Arguments)
    $terms = @()
    $index = 0
    while ($index -lt $Arguments.Count -and -not $Arguments[$index].StartsWith('-')) {
        $terms += $Arguments[$index]
        $index++
    }
    $flags = @($Arguments | Select-Object -Skip $index)
    $output = _AwsProfiles pick @Inactive @terms
    $code = $LASTEXITCODE
    switch ($code) {
        0 { $profile = (($output | ForEach-Object { "$_" }) -join "`n").Trim(); return @{ Args = @($profile) + $flags; Code = 0 } }
        3 { return @{ Args = $terms + $flags; Code = 0 } }
        default { return @{ Args = @(); Code = $code } }
    }
}

# ---------------------------------------------------------------- assume

# Assume o perfil e compartilha a sessao com todos os terminais e agentes: eles
# passam a usar o perfil "<perfil>-exported". $Kind: "new" (sso) ou "renewed" (renovacao).
function global:_AwsAssumeAndShare {
    param([string]$Kind, [string[]]$AssumeArgs)
    $global:_RoleOk = $false
    & $global:_AwsAssume @AssumeArgs
    if ($LASTEXITCODE -ne 0 -or -not $env:AWS_PROFILE) { return }

    $original = $env:AWS_PROFILE
    if ($original.EndsWith($global:_AwsExportSuffix)) { $original = $original.Substring(0, $original.Length - $global:_AwsExportSuffix.Length) }
    $exported = $original + $global:_AwsExportSuffix
    [void](New-Item -ItemType Directory -Force -Path $global:_RoleState)  # instalacao nova: a pasta so existiria depois do session-save
    [IO.File]::WriteAllText($global:_AwsStateFile, "$exported`n", $global:_RoleUtf8)
    _AwsProfiles prune-exported $exported

    $save = @('session-save', $original, "$env:AWS_CREDENTIAL_EXPIRATION")
    if ($Kind -eq 'renewed') { $save += '--renewed' } elseif ($global:_AwsNoRenew) { $save += '--no-renew' }
    _AwsProfiles @save

    foreach ($name in 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'AWS_CREDENTIAL_EXPIRATION', 'AWS_SESSION_EXPIRATION') {
        Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
    }
    $env:AWS_PROFILE = $exported
    $global:_RoleOk = $true
}

function global:_RoleSso {
    param([string[]]$Arguments)
    $Arguments = @(_AwsExpandShort $Arguments)
    if ($Arguments -contains '--squads') { _AwsProfiles squads; return }
    if ($Arguments -contains '--setup') { _AwsProfiles setup; return }
    if ($Arguments -contains '--status') { _AwsProfiles status; return }
    if (_AwsIsPassthrough $Arguments) {
        if (-not (_AwsNeedGranted)) { $global:LASTEXITCODE = 1; return }
        & $global:_AwsAssume @Arguments
        $code = $LASTEXITCODE
        if ($Arguments -contains '--unset' -or $Arguments -contains '--un') {
            Remove-Item -LiteralPath $global:_AwsStateFile, $global:_AwsSessionFile -Force -ErrorAction SilentlyContinue
            _AwsProfiles prune-exported
        }
        $global:LASTEXITCODE = $code
        return
    }

    $split = _AwsSplitFlags $Arguments
    _AwsSync $split.Inactive
    if (-not $global:_RoleOk) { $global:LASTEXITCODE = 130; return }
    if (-not (_AwsNeedGranted)) { $global:LASTEXITCODE = 1; return }
    $choice = _AwsChoose $split.Inactive $split.Rest
    if ($choice.Code -ne 0) { $global:LASTEXITCODE = $choice.Code; return }
    $global:_AwsNoRenew = $split.NoRenew
    _AwsAssumeAndShare 'new' $choice.Args
}

# Abre o console conforme ROLEROSTER_CONSOLE_MODE (escolhido em `role browser`):
#   profile  um perfil fixo do navegador (--bp); padrao
#   account  um perfil por conta (padrao do Granted)
#   guest    janela isolada a cada abertura, sem deixar perfil
# O Firefox ignora o modo: o Granted abre cada conta num container.
function global:_RoleOpenConsole {
    param([string[]]$Arguments)
    $mode = if ($env:ROLEROSTER_CONSOLE_MODE) { $env:ROLEROSTER_CONSOLE_MODE } else { 'profile' }
    if ($env:ROLEROSTER_BROWSER -eq 'firefox') { $mode = 'account' }
    switch ($mode) {
        'guest' { _RoleConsoleGuest $Arguments }
        'account' { & $global:_AwsAssume '-c' @Arguments }
        default {
            $browserProfile = if ($env:ROLEROSTER_CONSOLE_PROFILE) { $env:ROLEROSTER_CONSOLE_PROFILE } else { 'AWS' }
            & $global:_AwsAssume '--bp' $browserProfile '-c' @Arguments
        }
    }
}

# A URL do console vem do Granted (-u) e a janela e aberta pelo roleroster, que a recebe
# pelo stdin (ela leva credenciais temporarias; nao deve aparecer como argumento).
function global:_RoleConsoleGuest {
    param([string[]]$Arguments)
    # O assume.ps1 mostra a URL com Write-Host (fluxo de informacao): 6>&1 a captura.
    $lines = @(& $global:_AwsAssume @Arguments '-u' 6>&1 | ForEach-Object { "$_" })
    if ($LASTEXITCODE -ne 0) { return }
    $url = ''
    foreach ($line in $lines) { if ($line.Trim()) { $url = $line.Trim() } }  # a URL e a ultima linha; o assume pode avisar antes
    if (-not $url.StartsWith('https://')) {
        _RoleSay 'fail' 'O Granted não devolveu a URL do console; use role browser para outro modo.'
        $global:LASTEXITCODE = 1
        return
    }
    $url | & (_RoleBin) open-console
}

function global:_RoleConsole {
    param([string[]]$Arguments)
    $Arguments = @(_AwsExpandShort $Arguments)
    if ($Arguments -contains '--squads') { _AwsProfiles squads; return }
    if (_AwsIsPassthrough $Arguments) {
        if (-not (_AwsNeedGranted)) { $global:LASTEXITCODE = 1; return }
        & $global:_AwsAssume @Arguments
        return
    }
    $split = _AwsSplitFlags $Arguments
    _AwsSync $split.Inactive
    if (-not $global:_RoleOk) { $global:LASTEXITCODE = 130; return }
    if (-not (_AwsNeedGranted)) { $global:LASTEXITCODE = 1; return }
    $choice = _AwsChoose $split.Inactive $split.Rest
    if ($choice.Code -ne 0) { $global:LASTEXITCODE = $choice.Code; return }
    _RoleOpenConsole $choice.Args
}

function global:role {
    $arguments = @($args)
    $first = if ($arguments.Count -gt 0) { [string]$arguments[0] } else { '' }
    $rest = @($arguments | Select-Object -Skip 1)
    switch ($first) {
        'sso' { _RoleSso $rest }
        'console' { _RoleConsole $rest }
        'assume' {
            if (-not (_AwsNeedGranted)) { $global:LASTEXITCODE = 1; return }
            & $global:_AwsAssume @rest
        }
        'init' {
            $env:ROLEROSTER_SHELL_LOADED = '1'
            _AwsProfiles @arguments
            $code = $LASTEXITCODE
            Remove-Item -LiteralPath 'Env:ROLEROSTER_SHELL_LOADED' -ErrorAction SilentlyContinue
            # o script pode ter mudado: recarrega neste terminal, sem pedir terminal novo
            $script = Join-Path $global:_RoleHome 'shell\roleroster.ps1'
            if (Test-Path -LiteralPath $script) { . $script }
            $global:LASTEXITCODE = $code
        }
        default {
            _AwsProfiles @arguments
            $code = $LASTEXITCODE
            # preferencias gravadas no .env passam a valer neste terminal na hora
            if ($first -in 'browser', 'notices', 'setup') { _AwsLoadFiles }
            $global:LASTEXITCODE = $code
        }
    }
}

# ---------------------------------------------------------------- antes de cada prompt

# O terminal segue o perfil compartilhado. Sem o arquivo (depois de `role sso --unset`
# em outro terminal), larga o perfil exportado.
function global:_AwsFollowSharedProfile {
    if (-not (Test-Path -LiteralPath $global:_AwsStateFile)) {
        if ($env:AWS_PROFILE -and $env:AWS_PROFILE.EndsWith($global:_AwsExportSuffix)) { Remove-Item -LiteralPath 'Env:AWS_PROFILE' }
        return
    }
    $shared = ([IO.File]::ReadAllText($global:_AwsStateFile, $global:_RoleUtf8)).Trim()
    if ($shared -and $env:AWS_PROFILE -ne $shared) { $env:AWS_PROFILE = $shared }
}

# Renovacao automatica: um terminal por vez (trava) refaz o assume do perfil.
# Se o login SSO tiver vencido, o proprio assume abre o navegador.
# `role notices off` esconde so a linha de andamento; falhas e avisos continuam aparecendo.
function global:_AwsRenewLocked {
    param([string]$Profile)
    [void](New-Item -ItemType Directory -Force -Path $global:_RoleState)
    try {
        # CreateNew falha se o arquivo existe: so um terminal renova por vez
        $lock = [IO.File]::Open($global:_AwsRenewLock, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
        $lock.Dispose()
    } catch {
        # Trava velha, de um terminal que morreu no meio da renovacao (mais de 3 minutos).
        $item = Get-Item -LiteralPath $global:_AwsRenewLock -ErrorAction SilentlyContinue
        if ($item -and ((Get-Date) - $item.LastWriteTime).TotalMinutes -gt 3) {
            Remove-Item -LiteralPath $global:_AwsRenewLock -Force -ErrorAction SilentlyContinue
        }
        return
    }
    try {
        if ($env:ROLEROSTER_RENEW_NOTICES -ne '0') { _RoleSay 'note' "Renovando as credenciais de $Profile..." }
        $global:_AwsNoRenew = $false
        _AwsAssumeAndShare 'renewed' @($Profile)
        if (-not $global:_RoleOk) {
            _RoleSay 'fail' 'Não consegui renovar as credenciais; rode role sso. Nova tentativa neste terminal em 5 min.'
            $global:_AwsRenewRetryAt = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() + $global:_AwsRenewBackoff
        }
    } finally {
        Remove-Item -LiteralPath $global:_AwsRenewLock -Force -ErrorAction SilentlyContinue
    }
}

# Se faltam menos de 10 min para a credencial vencer e a janela de 12 h do ultimo sso
# ainda vale, renova. So le um arquivo pequeno.
function global:_AwsAutoRenew {
    if (-not (Test-Path -LiteralPath $global:_AwsSessionFile)) { return }
    $profileName = ''; $expiresText = ''; $untilText = ''; $renew = ''
    foreach ($line in [IO.File]::ReadAllLines($global:_AwsSessionFile, $global:_RoleUtf8)) {
        if ($line.StartsWith('profile=')) { $profileName = $line.Substring(8) }
        elseif ($line.StartsWith('expires=')) { $expiresText = $line.Substring(8) }
        elseif ($line.StartsWith('renew_until=')) { $untilText = $line.Substring(12) }
        elseif ($line.StartsWith('renew=')) { $renew = $line.Substring(6) }
    }
    if ($renew -ne '1' -or -not $profileName) { return }
    $expires = 0L; $until = 0L
    if (-not ([long]::TryParse($expiresText, [ref]$expires) -and [long]::TryParse($untilText, [ref]$until))) { return }
    $now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
    if (-not ($now -ge $expires - $global:_AwsRenewMargin -and $now -ge $global:_AwsRenewRetryAt)) { return }

    if ($now -ge $until) {
        _RoleSay 'note' 'A renovação automática (12 h) terminou; rode role sso para continuar.'
        $global:_AwsRenewRetryAt = $now + 3600  # avisa no maximo uma vez por hora
        return
    }
    _AwsRenewLocked $profileName
}

# ---------------------------------------------------------------- gancho do prompt

# Roda antes de o prompt aparecer e devolve o $? e o $LASTEXITCODE do comando do usuario,
# para nao atrapalhar o prompt dele (nem o de quem usa starship ou oh-my-posh).
function global:_RolePrompt {
    $succeeded = $?
    $code = $global:LASTEXITCODE
    try {
        _AwsFollowSharedProfile
        _AwsAutoRenew
    } catch {
        # o prompt nunca pode quebrar por causa da renovacao
    }
    $global:LASTEXITCODE = $code
    if ($succeeded) { $null = $true } else { Get-Item -LiteralPath '/roleroster-sem-erro' -ErrorAction SilentlyContinue }
}

# Embrulha o prompt uma unica vez (recarregar o script nao empilha o gancho).
if (-not $global:_RolePromptWrapped) {
    $global:_RolePromptWrapped = $true
    $global:_RoleOriginalPrompt = $null
    $found = Get-Command 'prompt' -CommandType Function -ErrorAction SilentlyContinue
    if ($found) { $global:_RoleOriginalPrompt = $found.ScriptBlock }
    function global:prompt {
        _RolePrompt
        if ($global:_RoleOriginalPrompt) { & $global:_RoleOriginalPrompt }
        else { "PS $($ExecutionContext.SessionState.Path.CurrentLocation)$('>' * ($NestedPromptLevel + 1)) " }
    }
}
_AwsFollowSharedProfile
