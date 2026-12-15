# Roleroster

Mantém os perfis de Switch Role do `~/.aws/config` sincronizados com as páginas do Confluence da empresa e usa o [Granted](https://docs.granted.dev) para o acesso. Em vez de copiar à mão o perfil de cada cliente, você roda `role sso`, escolhe a conta na busca e já está logado, com a credencial renovando sozinha por até 12 h.

Funciona em macOS, Linux e Windows. No macOS e no Linux, com zsh, bash 3.2 ou superior ou fish 3.2 ou superior. No Windows, com o PowerShell (o Windows PowerShell 5.1 que já vem no sistema e o PowerShell 7).

## Em 30 segundos

```sh
uv tool install roleroster     # ou pipx install roleroster
role init                      # liga o shell e oferece instalar o Granted se faltar
# abra um terminal novo
role sso                       # primeira vez: configuração em passos, depois escolha o perfil
```

Na DreamSquad, troque o `role init` por `role init --preset git@github.com:dreamsquad-team/roleroster-presets.git#dreamsquad.toml` (veja "Na DreamSquad", em Preset da sua empresa).

No Windows são os mesmos comandos, num terminal do PowerShell. Veja a seção "No Windows" mais abaixo.

O resto deste documento traz cada passo com as variações por sistema e por forma de instalação.

## O que você precisa

| Item | Obrigatório | Observação |
|---|---|---|
| macOS, Linux ou Windows (x86_64 ou arm64) | sim | no macOS e no Linux com zsh, bash ou fish; no Windows com o PowerShell |
| Python 3.9 ou superior | sim | o `uv` baixa o Python sozinho se faltar |
| Granted 0.40 | sim | o `role init` instala, com a sua confirmação. Veja a seção Instalar o Granted |
| Token de API do Atlassian | sim | o roleroster abre a página para gerar e guarda o token no cofre do sistema |
| fzf | não | melhora a busca de perfis. Sem ele, o roleroster usa um seletor próprio, com filtro. O `role init` e o `role fix` oferecem instalar |
| AWS CLI | não | o roleroster não a usa. Você a usa depois do login, com os perfis que ele criou. O `role init` oferece instalar |

O comando `role doctor` confere tudo isso e mostra o que falta.

## Instalar o roleroster

Escolha uma forma. Todas instalam o mesmo pacote e os comandos `role` e `roleroster`.

### Com uv (recomendado)

```sh
uv tool install roleroster                  # instala
uv tool install roleroster==1.0.0           # uma versão específica
uv tool upgrade roleroster                  # atualiza
uv tool uninstall roleroster                # remove
```

Sem o `uv`, instale pelo [guia oficial](https://docs.astral.sh/uv/getting-started/installation/). No macOS com Homebrew, `brew install uv`.

### Com pipx

```sh
pipx install roleroster
pipx upgrade roleroster
pipx uninstall roleroster
```

Sem o `pipx`, no macOS use `brew install pipx && pipx ensurepath`. No Linux, use o gerenciador da distribuição (`sudo apt install pipx`) ou `python3 -m pip install --user pipx`. Depois do `pipx ensurepath`, abra um terminal novo.

### Com pip, num ambiente virtual

Para quem não usa `uv` nem `pipx`. O `pip install` direto no Python do sistema costuma ser bloqueado em macOS e Linux recentes (PEP 668), então use um ambiente próprio:

```sh
python3 -m venv ~/.roleroster-venv
~/.roleroster-venv/bin/pip install roleroster
mkdir -p ~/.local/bin
ln -sf ~/.roleroster-venv/bin/role ~/.local/bin/role
ln -sf ~/.roleroster-venv/bin/roleroster ~/.local/bin/roleroster
```

Confira que `~/.local/bin` está no seu `PATH`. Para atualizar, rode `~/.roleroster-venv/bin/pip install -U roleroster`. Para remover, apague `~/.roleroster-venv` e os dois links.

### Direto do GitHub

Para testar uma versão que ainda não saiu no PyPI, ou uma branch:

```sh
uv tool install git+https://github.com/dreamsquad-team/roleroster@v1.0.0
pipx install git+https://github.com/dreamsquad-team/roleroster@main
```

### A partir do código-fonte

```sh
git clone https://github.com/dreamsquad-team/roleroster.git
cd roleroster
uv tool install .          # ou: pipx install .
```

Para desenvolver, veja a seção Desenvolvimento.

## Instalar o Granted

O roleroster mantém os perfis, e o Granted faz o login SSO e o `assume`. Ele não está no PyPI, então o `pip`, o `uv` e o `pipx` não o instalam.

O jeito mais curto é deixar o roleroster instalar:

```sh
role init            # pergunta antes de instalar
role init --yes      # instala sem perguntar
role doctor --fix    # também instala, se o Granted estiver faltando
```

O roleroster escolhe o caminho pelo sistema.

| Sistema | O que ele faz |
|---|---|
| macOS com Homebrew | `brew tap fwdcloudsec/granted` e `brew install fwdcloudsec/granted/granted` |
| macOS sem Homebrew | baixa o binário da release 0.40.0 no GitHub e copia para `~/.local/bin` |
| Linux (x86_64 ou arm64) | baixa o binário da release 0.40.0 no GitHub e copia para `~/.local/bin`, sem `sudo` |
| Windows (x86_64 ou arm64) | baixa o zip da release 0.40.0 no GitHub e copia `granted.exe`, `assumego.exe` e `assume.ps1` para `%LOCALAPPDATA%\roleroster\bin`, sem administrador |

No download, o roleroster confere o SHA-256 do arquivo contra o valor fixado dentro do pacote. Se o hash não bater, nada é instalado. Sem terminal para perguntar, ele não instala sozinho e mostra o que fazer.

### Instalar o Granted à mão

macOS:

```sh
brew tap fwdcloudsec/granted
brew install fwdcloudsec/granted/granted
```

Linux, sem `sudo`, no mesmo formato que o roleroster usa:

```sh
V=0.40.0
ARCH=$(uname -m); [ "$ARCH" = aarch64 ] && ARCH=arm64      # x86_64 ou arm64
curl -fsSL -o /tmp/granted.tar.gz \
  "https://github.com/fwdcloudsec/granted/releases/download/v${V}/granted_${V}_linux_${ARCH}.tar.gz"
mkdir -p ~/.local/bin
tar -xzf /tmp/granted.tar.gz -C ~/.local/bin granted assume assume.fish
ln -sf granted ~/.local/bin/assumego
```

Se preferir pacote do sistema (`.deb`, `.rpm`), veja as instruções do [Granted](https://docs.granted.dev/getting-started). O roleroster funciona com qualquer um deles, desde que `granted` e `assume` estejam no `PATH` ou em `~/.local/bin`.

Para conferir: `granted --version` deve mostrar a versão. O roleroster foi testado com a 0.40.0. Em outra versão o `role doctor` mostra um aviso, e a versão é o primeiro suspeito se algo estranhar.

## Instalar a AWS CLI (opcional)

O roleroster não usa a AWS CLI. Ela serve para você trabalhar com os perfis depois do login. O `role init` pergunta se quer instalar, e a resposta padrão é sim. O `role fix` também oferece, e pergunta antes de instalar.

```sh
role init                 # pergunta "Instalar a AWS CLI agora?"
role init --aws-cli       # instala sem perguntar
role init --no-aws-cli    # não oferece
role fix                  # também instala, se ela estiver faltando (pergunta antes)
```

O `--yes` sozinho não instala a AWS CLI, porque ela é opcional. Sem terminal para perguntar, o roleroster só avisa que o `--aws-cli` existe.

| Sistema | O que ele faz |
|---|---|
| macOS com Homebrew | `brew install awscli` |
| Linux (x86_64 ou arm64) | baixa o instalador oficial da versão 2.42.5, confere o SHA-256 fixado no pacote e roda o `aws/install` dele em `~/.local/aws-cli`, com o link em `~/.local/bin`, sem `sudo` |
| Windows | `winget install -e --id Amazon.AWSCLI` (o Windows pede a permissão de administrador) |
| macOS sem Homebrew | mostra o [guia da AWS](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) |

Instalação manual:

```sh
brew install awscli          # macOS
winget install -e --id Amazon.AWSCLI   # Windows
```

No Linux, siga o [guia da AWS](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html).

## Instalar o fzf (opcional)

O fzf é opcional e só melhora a busca de perfis. Sem ele, o roleroster mostra um seletor próprio: digitar filtra, as setas escolhem e Enter confirma. O `role init` pergunta se quer instalar, com "Sim" como resposta padrão, e o `role fix` também oferece e pergunta antes. Nada é instalado sem a sua resposta.

```sh
role init                 # pergunta "Instalar o fzf agora?"
role init --fzf           # instala sem perguntar
role init --no-fzf        # não oferece
role fix                  # também oferece, se ele estiver faltando (pergunta antes)
```

O `--yes` sozinho não instala o fzf, porque ele é opcional. Sem terminal para perguntar, o roleroster só avisa que o `--fzf` existe.

| Sistema | O que ele faz |
|---|---|
| macOS com Homebrew | `brew install fzf` |
| Linux, Windows e macOS sem Homebrew (x86_64 ou arm64) | baixa o binário da versão 0.75.0 do [GitHub do fzf](https://github.com/junegunn/fzf/releases), confere o SHA-256 fixado no pacote e copia `fzf` para `~/.local/bin` (no Windows, `fzf.exe` para `%LOCALAPPDATA%\roleroster\bin`), sem `sudo` e sem administrador |
| outra arquitetura | mostra o [guia do fzf](https://github.com/junegunn/fzf#installation) |

O roleroster acha o fzf nessa pasta mesmo que ela não esteja no `PATH`. Se você prefere o gerenciador do seu sistema, instale por ele:

```sh
brew install fzf             # macOS
sudo apt install fzf         # Debian e Ubuntu
sudo dnf install fzf         # Fedora
winget install fzf           # Windows
```

## Ligar o shell e configurar

```sh
role init
```

O `role init` grava um bloco de 3 linhas no arquivo de configuração do seu shell, que `role init --uninstall` remove por inteiro. O arquivo depende do shell e do sistema. Num terminal que já tem o roleroster ligado, o `role init` recarrega o script na hora. Na primeira vez, abra um terminal novo.

| Shell | macOS | Linux |
|---|---|---|
| zsh | `~/.zshrc` | `~/.zshrc` |
| bash | `~/.bash_profile` | `~/.bashrc` |
| fish | `~/.config/fish/config.fish` | `~/.config/fish/config.fish` |

No Windows o shell é o PowerShell, e o bloco vai para o perfil de cada edição instalada (veja "No Windows").

Use `--shell bash`, `--shell zsh` ou `--shell fish` para escolher, `--rc <arquivo>` para outro arquivo e `--dry-run` para só ver o bloco. O fish usa um script próprio, `roleroster.fish`, que faz o mesmo que o `roleroster.sh` do zsh e do bash. Abra um terminal novo (ou rode `source ~/.zshrc`, `source ~/.config/fish/config.fish` no fish) e execute:

```sh
role sso
```

Na primeira vez o roleroster conduz a configuração em 6 passos e leva cerca de 2 minutos. Nada é gravado até o último passo: se você cancelar (Ctrl-C), a próxima tentativa começa do zero. Os passos: onde gravar os perfis, acesso SSO, navegador, Confluence, squads e de quanto em quanto tempo buscar no Confluence. Ele só pergunta o que não dá para adivinhar. Os arquivos da AWS ficam isolados (`config_roleroster` e `credentials_roleroster`) a menos que você escolha outros. Para mudar valores que usam o padrão, rode `role setup --advanced`.

Os comandos `sso`, `console` e `assume` mudam o terminal atual, por isso vivem numa função de shell. Eles só existem depois do `role init` e de um terminal novo.

No zsh, no bash e no fish, o Tab completa os comandos, as flags e os nomes dos perfis (`role sso acm<Tab>`). No zsh isso depende do `compinit`, que o oh-my-zsh e afins já ligam. No PowerShell ainda não há Tab.

## No Windows

O roleroster funciona no **PowerShell**: o Windows PowerShell 5.1, que já vem no sistema, e o PowerShell 7 (`pwsh`). O `cmd.exe` e o Git Bash não são suportados.

```powershell
pipx install roleroster        # ou: uv tool install roleroster
role init                      # instala o Granted, liga o PowerShell e libera os scripts locais
# abra um terminal novo do PowerShell
role sso
```

O que o `role init` faz no Windows:

- Baixa o Granted 0.40.0 (conferindo o SHA-256) para `%LOCALAPPDATA%\roleroster\bin`, sem administrador. O script do roleroster põe essa pasta no `PATH` de cada terminal.
- Grava o bloco de 3 linhas no perfil `CurrentUserAllHosts` de cada PowerShell instalado (`Documents\WindowsPowerShell\profile.ps1` e `Documents\PowerShell\profile.ps1`, ou onde o OneDrive redirecionou os Documentos). Assim o terminal do Windows, o do VS Code e o ISE carregam o `role`.
- Se o Windows PowerShell estiver com a política `Restricted` (o padrão do Windows 10 e 11), ele **pergunta** e roda `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned`: só para o seu usuário, e continua exigindo assinatura nos scripts baixados. Sem isso o perfil não carrega. Se uma regra da sua organização controla a política, peça ao TI para liberar scripts locais.

Os arquivos ficam em `%APPDATA%\roleroster` (o `.env`, o preset e o estado). Os arquivos da AWS ficam em `~\.aws\config_roleroster` e `credentials_roleroster`, como nos outros sistemas, e o token do Confluence vai para o Credential Manager do Windows.

O `role console` com o modo Visitante abre uma janela do Chrome, Brave, Edge ou Chromium com os dados num diretório temporário. O Windows fecha o navegador junto com a última janela, então não sobra processo. O `role doctor` confere tudo, inclusive a política de execução.

## Preset da sua empresa

Sem preset, o roleroster pergunta a URL do portal SSO, a conta e o role do perfil base e a pasta raiz do Confluence. Uma empresa pode distribuir um arquivo TOML que responde essas perguntas de antemão. Veja o modelo em [examples/preset.example.toml](https://github.com/dreamsquad-team/roleroster/blob/main/examples/preset.example.toml).

```sh
role init --preset ~/Downloads/empresa.toml               # arquivo local
role init --preset https://exemplo.com/roleroster.toml    # uma URL https pública
role init --preset git@github.com:empresa/presets.git#empresa.toml   # um arquivo de um repositório git
role preset                                               # mostra o preset instalado
role preset --update                                      # busca de novo, da origem em que foi instalado
role preset -r                                            # remove
```

O preset define só URLs, nomes e as convenções das páginas do Confluence, como o título da seção com os perfis, o prefixo das pastas de projetos inativos e o tempo do cache do Confluence (`cache = "12h"`, que dispensa a pergunta). Ele também pode trazer perfis SSO diretos, como Sandbox e Production, com uma seção `[[aws.profiles]]` por perfil (`name`, `account_id`, `role` e, opcional, `region`). Esses perfis entram num bloco próprio do arquivo de config da AWS, que o sync reescreve a cada uso a partir da cópia do preset instalada na máquina. O roleroster guarda a origem do preset, e `role preset --update` busca de novo dela, mostra as linhas que mudaram e pede confirmação (se nada mudou, não pergunta nada). Depois disso o perfil aparece no `role sso` seguinte. Um perfil escrito à mão com o mesmo nome vence. O roleroster mostra o conteúdo e pede confirmação antes de instalar, e `--yes` pula a pergunta. Instale só presets que a sua empresa publicou.

Num repositório privado, use a forma `repo.git#arquivo` (ou `repo.git#arquivo@ref`, com uma branch ou tag). O roleroster roda `git clone --depth 1` com o git da sua máquina, então vale o acesso que o seu git já tem (chave SSH, keychain ou Git Credential Manager), sem `gh` e sem token no roleroster. O clone é temporário, fora das suas pastas: se você escolhe a chave SSH por pasta (`includeIf "gitdir:..."` no `~/.gitconfig`), essa regra não vale para ele, e o jeito é um alias de host no `~/.ssh/config` ou `GIT_SSH_COMMAND="ssh -i ~/.ssh/minha_chave -o IdentitiesOnly=yes" role preset ...`. Só `https` e `ssh` são aceitos, o clone é descartado depois da leitura, e o arquivo tem o limite de 64 KB. O que você responde no onboarding vale mais do que o preset.

### Na DreamSquad

O preset da DreamSquad é o arquivo [`dreamsquad.toml`](https://github.com/dreamsquad-team/roleroster-presets/blob/main/dreamsquad.toml) do repositório privado [dreamsquad-team/roleroster-presets](https://github.com/dreamsquad-team/roleroster-presets). Só quem é da organização no GitHub abre esses links e consegue instalar. Há duas formas.

Direto do repositório. O roleroster busca o arquivo com o seu git, e `role preset --update` traz as mudanças depois:

```sh
role init --preset git@github.com:dreamsquad-team/roleroster-presets.git#dreamsquad.toml
role init --preset https://github.com/dreamsquad-team/roleroster-presets.git#dreamsquad.toml   # pelo login HTTPS do git
```

Com o repositório clonado na sua máquina:

```sh
git clone git@github.com:dreamsquad-team/roleroster-presets.git ~/roleroster-presets
role init --preset ~/roleroster-presets/dreamsquad.toml
```

Na forma clonada, o `role preset --update` lê o arquivo da sua pasta, então rode `git -C ~/roleroster-presets pull` antes dele.

Prefira a forma clonada se o seu git escolhe a chave SSH da DreamSquad pela pasta (`includeIf "gitdir:..."` no `~/.gitconfig`). Na forma direta, o clone temporário fica fora das suas pastas, a regra não vale, e o git tenta a outra chave, que não tem acesso ao repositório. Clone numa pasta coberta pela regra, passando a chave da DreamSquad no primeiro clone:

```sh
GIT_SSH_COMMAND="ssh -i ~/.ssh/<chave da DreamSquad> -o IdentitiesOnly=yes" \
  git clone git@github.com:dreamsquad-team/roleroster-presets.git ~/Desktop/DreamSquad/roleroster-presets
role init --preset ~/Desktop/DreamSquad/roleroster-presets/dreamsquad.toml
```

Depois disso, o `git pull` dentro da pasta já usa a chave certa pela regra.

Se você já configurou sem o preset, as suas respostas continuam valendo mais que ele, e o roleroster avisa ao instalar o que fica diferente. Para usar só o preset, rode `role clean-setup` antes do `role init --preset`.

## Comandos

```
role sso [termos]       sincroniza, escolhe o perfil com busca e assume (renova sozinho por até 12 h)
role console [termos]   sincroniza, escolhe o perfil com busca e abre o console
role sso -              volta ao perfil usado antes do último (também no console)
role assume <perfil>    o assume do Granted, neste terminal
role sync | cache-time | squads | setup | status | browser | token | notices | doctor | fix | preset | init
role clean-cache | clean-setup | uninstall   limpa ou remove (veja Limpar ou remover)
role granted <comando>  qualquer comando do Granted; o que não for do roleroster também vai para ele
role -h                 esta ajuda; role sso -h e role console -h mostram as opções de cada um
role -v                 a versão do roleroster e a do Granted
role fix | -F | --fix   conserta o que o role doctor achou (o que apaga algo pergunta antes)
```

`sso` e `console` aceitam `-R` (busca no Confluence agora, sem o cache), `-I` (inclui projetos inativos) e `-S` (escolhe os squads). `sso` aceita ainda `-N` (não renova sozinho), `-U` (limpa o terminal e as credenciais), `-B` (refaz o trecho inicial do config) e `-T` (até quando a credencial vale). Todas também têm a forma longa, como `--refresh` e `--inactives`.

As abreviações do roleroster são sempre maiúsculas. As minúsculas são do `assume` do Granted, que recebe tudo o que não é do roleroster: `role sso acme -r sa-east-1` escolhe a região e `role console acme -s ec2` abre o console do EC2. `role assume -h` lista as opções do Granted. O `-i` e o `-n` das versões até a 1.3 continuam valendo.

Na busca, os perfis usados por último aparecem primeiro. `role sso -` alterna entre os dois últimos, como o `cd -`.

### Consertar com o role fix

O `role doctor` mostra o que está errado, e o `role fix` (ou `role -F`, ou `role --fix`) aplica o conserto de cada item que tem um. Os consertos que mudam só o que o roleroster criou, como o script de shell ou a permissão do `.env`, rodam direto. Os que apagam ou reescrevem algo seu mostram o que vai mudar e perguntam antes, com "Não" como resposta padrão. Não existe `--yes` para eles, e sem terminal para responder o `role fix` pula o item e avisa.

O primeiro desses consertos é o `~/.aws/credentials` que esconde um perfil do roleroster (veja Problemas comuns). Ele guarda uma cópia do arquivo ao lado (`credentials.bak-<data e hora>`, permissão 600), tira só a seção do perfil que colide e não mostra nenhum valor do arquivo. Os outros perfis do `credentials` ficam como estavam. Para desfazer, copie a cópia de volta por cima do arquivo.

### Cache do Confluence

O `role sso` e o `role console` não buscam no Confluence a cada uso. Dentro do tempo escolhido, eles usam os perfis já gravados no config e o comando começa na hora, inclusive sem rede. Depois desse tempo, o sync baixa só as páginas que mudaram desde a última leitura.

```sh
role cache-time       # mostra o tempo atual e deixa escolher outro
role cache-time 1h    # sempre, 10m, 30m, 1h, 12h ou 24h (até 24 h)
role sso -R           # busca agora, sem o cache (também no role console)
role sync             # busca agora, sempre
```

A primeira configuração pergunta o tempo, e o padrão é 12 h. `sempre` desliga o cache. Se a busca não encontra o perfil que você digitou e os perfis vieram do cache, o roleroster busca no Confluence e procura de novo, então um cliente novo aparece sem `-R`. Mudar os squads, o preset ou o perfil base, ou usar `-I`, também faz a busca seguinte ir ao Confluence. O `role status` mostra quando foi o último sync.

O `role cache` é o do Granted (as credenciais guardadas por ele, com `list` e `clear`).

### Token do Confluence

O token fica no cofre do sistema: Keychain no macOS, Secret Service no Linux e Credential Manager no Windows. Sem cofre disponível, cai no `.env` com permissão 600. O comando `role token` troca o token, e `role doctor --fix` move para o cofre um token que ainda esteja no `.env`.

O e-mail precisa ser o da conta Atlassian. Se o Confluence recusar o token, o roleroster pergunta o e-mail de novo antes da próxima tentativa, porque um erro de digitação ali é a causa mais comum.

### Avisos de renovação

Os avisos da renovação automática vêm **desligados**: a renovação roda em silêncio. `role notices on` liga a linha "Renovando as credenciais..." e o aviso de fim da janela de 12 h, e `role notices off` volta ao silêncio. As falhas aparecem sempre, com os avisos ligados ou não.

### Navegador e console

Na primeira configuração, ou depois com `role browser`, você escolhe o navegador do console e o do login SSO (Chrome, Brave, Firefox, Edge ou Chromium) e como as contas abrem no console.

| Modo | O que faz |
|---|---|
| Perfil fixo (padrão) | todas as contas abrem num mesmo perfil do navegador, de nome `AWS` |
| Visitante | cada `role console` abre uma janela isolada, num diretório de dados descartável. Não cria perfil, e várias contas ficam abertas ao mesmo tempo. Só Chrome, Brave, Edge e Chromium |
| Um perfil por conta | o padrão do Granted, que cria um perfil do navegador para cada conta |

O Firefox ignora o modo. O Granted abre cada conta num container e precisa da [extensão do Granted](https://addons.mozilla.org/en-GB/firefox/addon/granted). As janelas do modo visitante ficam em `ROLEROSTER_HOME/browser`. A pasta de dados de uma janela é apagada na abertura seguinte, quando nenhum processo a usa há 5 minutos. Uma janela ainda aberta nunca perde a pasta.

## Onde ficam os arquivos

Tudo fica em `ROLEROSTER_HOME`, que por padrão é `~/.config/roleroster` (ou `$XDG_CONFIG_HOME/roleroster`).

| Caminho | Conteúdo |
|---|---|
| `.env` | URL, e-mail e squads do Confluence, e o token se não houver cofre (permissão 600) |
| `preset.toml` | o preset da empresa, se você instalou um |
| `state/` | sessão compartilhada entre terminais, cache do sync (`sync.json`, `pages.json`) e os perfis usados por último |
| `shell/` | script que o `role init` liga no rc do shell |
| `browser/` | janelas do modo visitante |

Para testar sem encostar nos seus arquivos, aponte tudo para uma pasta temporária com `export ROLEROSTER_HOME=/tmp/rr_teste`.

## Atualizar

Atualize o pacote pelo mesmo gerenciador que instalou (`uv tool upgrade roleroster` ou `pipx upgrade roleroster`). Na primeira execução depois do upgrade, o roleroster atualiza sozinho o script de shell e avisa para abrir um terminal novo.

## Limpar ou remover

Três comandos, do mais leve para o mais forte. Todos mostram o que vai sair antes de fazer, e `--yes` pula a pergunta.

```sh
role clean-cache     # o login não funciona mais: limpa a sessão e os logins guardados
role clean-setup     # a configuração quebrou: apaga tudo para começar do zero com role init
role uninstall       # remove o roleroster e o que ele criou, escolhendo o quê
```

| Comando | O que sai | O que fica |
|---|---|---|
| `role clean-cache` | a sessão compartilhada entre os terminais, as credenciais `-exported`, o cache do sync e os tokens SSO e as credenciais em cache do Granted | toda a configuração. O próximo `role sso` pede o login de novo |
| `role clean-setup` | o `.env`, o preset, o estado, o token do cofre, o bloco do shell, os arquivos da AWS do roleroster e os logins guardados pelo Granted | o pacote, o Granted e a AWS CLI. Depois, `role init` (ou `role init --preset <origem>`) e `role sso` |
| `role uninstall` | o que você marcar: os itens do `clean-setup` (marcados), o Granted e a AWS CLI (desmarcados) e o pacote (marcado, por último) | o que você desmarcar |

O config da AWS do roleroster (`~/.aws/config_roleroster`) sai inteiro, inclusive os perfis que você escreveu à mão na seção MANUAL: num problema de configuração, ele pode ser justamente a causa. Se no onboarding você escolheu o `~/.aws/config` (ou outro caminho), ele não é só do roleroster: vai para um backup ao lado (`config.roleroster-<data>.bak`), que nenhuma ferramenta lê, e do arquivo de credenciais saem só as `-exported`. Suas chaves ficam.

O `role uninstall` oferece remover o fzf só se houver uma cópia em `~/.local/bin` (ou `%LOCALAPPDATA%\roleroster\bin`), desmarcado de início: um fzf do Homebrew ou do `apt` não é do roleroster e não aparece. Remove o Granted e a AWS CLI quando foi o roleroster que os instalou (em `~/.local/bin`, `~/.local/aws-cli` e `%LOCALAPPDATA%\roleroster\bin`) ou quando vieram do Homebrew ou do `winget`. Instalados de outro jeito, ele só avisa. O pacote sai por último, pelo `pipx` ou pelo `uv`. No Windows, um programa não apaga a si mesmo enquanto roda, então o `role uninstall` termina mostrando o `pipx uninstall roleroster` para você rodar. Instalado com `pip` num ambiente virtual, apague a pasta dele e os links `role` e `roleroster`.

O `role uninstall` não volta a política de execução do PowerShell, que é uma configuração do Windows e pode servir a outros scripts seus. Se você usou `role init --rc <arquivo>`, rode `role init --uninstall --rc <arquivo>` para tirar o bloco desse arquivo. Depois de qualquer um dos três, abra um terminal novo.

`role init --uninstall` continua existindo e tira só o bloco do shell.

## Problemas comuns

`No matching distribution found for roleroster` e `Requires-Python` na lista de versões ignoradas. O Python do `pip` ou do `pipx` é mais antigo que o 3.9. Atenção: o `pipx` usa o Python com que ele mesmo foi instalado, não o `python` do seu PATH, então o `python --version` pode mostrar um novo e o `pipx` continuar num antigo. `pipx environment --value PIPX_DEFAULT_PYTHON` mostra qual ele usa. Escolha outro: `pipx install --python "$(which python3)" roleroster` (ou o caminho do Python novo). Ou use o `uv`, que baixa um Python novo sozinho: `uv tool install roleroster`.

`role sso precisa do shell do roleroster`. O terminal onde você rodou ainda não carregou o bloco do `role init`. Abra um terminal novo ou rode `source ~/.zshrc` (`source ~/.bash_profile` no bash do macOS, `source ~/.config/fish/config.fish` no fish). Se você usa um terminal que restaura a sessão, abra uma aba criada depois do `role init`.

`O Confluence recusou o token`. Confira o e-mail da conta Atlassian e se o token foi copiado inteiro. O token novo se gera em https://id.atlassian.com/manage-profile/security/api-tokens, com "Create API token" e sem scopes.

`sem conexão com o Confluence: certificado do servidor não confiável`. A rede inspeciona o TLS (proxy corporativo) e o Python não conhece o certificado da empresa. Exporte `SSL_CERT_FILE` com o caminho do certificado raiz da empresa (em PEM) no rc do shell, ou peça o arquivo ao TI.

Um perfil novo do Confluence não aparece. Rode `role sso -R` (ou `role sync`) para buscar agora. Se você digitou o nome e ele não estava no cache, o roleroster já busca sozinho.

`Granted não está instalado`. Rode `role init` (ou `role fix`) para instalar, ou veja a seção Instalar o Granted à mão. Se o `role doctor` achar o Granted mas o `granted` não abre no terminal, falta `~/.local/bin` no `PATH`. Acrescente `export PATH="$PATH:$HOME/.local/bin"` ao rc do shell.

O `pipx` ou o `uv` instalou uma versão antiga logo depois de um release. O índice do PyPI e o cache do `pip` levam alguns minutos para mostrar a versão nova. Instale sem cache, ou fixe a versão:

```sh
pipx install --pip-args="--no-cache-dir" roleroster==1.0.0
uv tool install --no-cache roleroster==1.0.0
```

Se já instalou a antiga, use `pipx install --force ...` ou `uv tool install --reinstall ...` com os mesmos argumentos. Confira com `role --version`.

`role: command not found`. Depois de `pipx install` ou `uv tool install`, o `~/.local/bin` precisa estar no `PATH`. Rode `pipx ensurepath` ou `uv tool update-shell` e abra um terminal novo.

No Windows, `A execução de scripts foi desabilitada neste sistema` ao abrir o PowerShell. A política de scripts do Windows PowerShell é `Restricted` e o perfil com o `role` não carrega. Rode `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned` (o `role init` e o `role fix` também oferecem isso) e abra um terminal novo. Se uma regra da organização controla a política, peça ao TI para liberar scripts locais.

No Windows, `o termo 'role' não é reconhecido`. Abra um PowerShell (não o Prompt de Comando, que não é suportado), rode `pipx ensurepath` e abra um terminal novo. Se o `role` existir mas o `role sso` disser que precisa do shell, rode `role init`.

O `role sso` continua falhando no login mesmo com o config certo. Os logins guardados podem ser de uma tentativa anterior (um role errado, por exemplo): o Granted guarda as credenciais pelo nome do perfil, e corrigir o config não as invalida. Rode `role clean-cache` e tente de novo.

A configuração ficou confusa (uma tentativa sem o preset e outra com ele, um perfil base errado). Rode `role clean-setup` e depois `role init --preset <origem>`. Uma configuração cancelada no meio (Ctrl-C) não grava nada, então a próxima tentativa começa do zero. Quando você instala um preset depois de já ter configurado, o roleroster avisa o que as suas respostas mudam em relação a ele, porque elas valem mais que o preset.

`failed to load assume role ... of profile dreamsquad, failed to get shared config profile` num perfil só, enquanto os outros funcionam. O Granted lê o `~/.aws/credentials` padrão mesmo com `AWS_SHARED_CREDENTIALS_FILE` apontando para outro arquivo (testado no Granted 0.40.0, até com `/dev/null`). Quem já usava o awscli pode ter ali uma seção com o nome de um perfil do roleroster e com `role_arn` ou `source_profile`, e essa definição vence a do config. O `role doctor` e o `role sync` avisam, e o `role fix` tira a seção (pergunta antes e guarda uma cópia). Seções só com chaves de acesso não entram nesse caso.

Qualquer outro caso: rode `role doctor`. Ele confere a instalação, a configuração e o Confluence, e `role fix` aplica os consertos automáticos. Com `--online`, ele também testa o token no Confluence.

## Segurança

O roleroster não envia dados para lugar nenhum além do seu Confluence, dos downloads do Granted (GitHub) e da AWS CLI (awscli.amazonaws.com) e, se você instalar um preset por URL ou repositório, do endereço que você mesmo informou (o `git` da sua máquina faz o clone e cuida das credenciais). O token fica no cofre do sistema ou no `.env` com permissão 600. A instalação do Granted e da AWS CLI só acontece com a sua confirmação, e cada arquivo baixado é conferido pelo SHA-256 fixado no pacote. Um preset é mostrado por inteiro antes de entrar. Para relatar uma vulnerabilidade, use o [relato privado do GitHub](https://github.com/dreamsquad-team/roleroster/security/advisories/new).

## Desenvolvimento

```sh
git clone https://github.com/dreamsquad-team/roleroster.git
cd roleroster
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/ruff check .
.venv/bin/python -m pytest --cov
```

Os testes não tocam nos seus arquivos: rodam com um `HOME` temporário. Veja [CONTRIBUTING.md](https://github.com/dreamsquad-team/roleroster/blob/main/CONTRIBUTING.md) e o [CHANGELOG](https://github.com/dreamsquad-team/roleroster/blob/main/CHANGELOG.md).

## Licença

MIT. Veja [LICENSE](https://github.com/dreamsquad-team/roleroster/blob/main/LICENSE).
