# Changelog

Segue o [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e o [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [Não lançado]

## [1.9.0] - 2026-12-15

### Alterado
- Os avisos da renovação automática vêm **desligados** por padrão. Quem nunca rodou `role notices` passa a não ver mais "Renovando as credenciais..." nem o fim da janela de 12 h; quem já escolheu `on` ou `off` mantém a escolha.
- O `role notices off` agora desliga também o aviso "A renovação automática (12 h) terminou; rode role sso para continuar." (antes ele continuava aparecendo, apesar de a mensagem do comando dizer que `off` só escondia a linha de andamento). As falhas continuam aparecendo sempre.

## [1.8.0] - 2026-12-10

### Adicionado
- O `role init` e o `role fix` oferecem instalar o fzf, deixando claro que ele é **opcional**: ele só melhora a busca de perfis, e sem ele o roleroster usa um seletor próprio. A resposta padrão é "Sim", nada é instalado sem a sua resposta, o `--yes` sozinho não instala e, sem terminal para perguntar, só avisa. No macOS com Homebrew roda `brew install fzf`. No Linux, no Windows e no macOS sem Homebrew baixa o binário do fzf 0.75.0 do GitHub dele, confere o SHA-256 fixado no pacote (os 6 hashes batem com o `checksums.txt` da release) e copia para `~/.local/bin` (no Windows, `%LOCALAPPDATA%\roleroster\bin`), sem `sudo` e sem administrador. `role init --fzf` instala sem perguntar, e `--no-fzf` não oferece.
- O roleroster acha o fzf instalado por ele mesmo que a pasta não esteja no `PATH`.
- O `role uninstall` oferece remover o fzf só quando há uma cópia na pasta de programas do roleroster, desmarcado de início. Um fzf do Homebrew ou do `apt` não aparece.

### Alterado
- O `role fix` pergunta antes de instalar também a AWS CLI, que é opcional (antes o `role doctor --fix` a instalava sem perguntar). Quem só instala algo opcional tem "Sim" como padrão, e quem apaga algo tem "Não".
- O aviso do `doctor` sobre o fzf diz que o seletor de reserva é o do roleroster (dizia o do Granted) e aponta para o `role fix`.

## [1.7.0] - 2026-12-10

### Adicionado
- `role fix` (também `role -F` e `role --fix`): aplica os consertos que o `role doctor` achou. Os que apagam ou reescrevem algo do usuário mostram o plano e perguntam antes, com "Não" como padrão, sem opção de pular a pergunta e sem rodar quando não há terminal. O `role doctor --fix` continua igual. Os consertos novos vivem na pasta `src/roleroster/fixes/`, um módulo por problema, e o CONTRIBUTING.md diz como somar um.
- Primeiro conserto da pasta: o `~/.aws/credentials` que esconde um perfil do roleroster. O Granted lê esse arquivo mesmo com `AWS_SHARED_CREDENTIALS_FILE` apontando para outro (testado no Granted 0.40.0, até com `/dev/null`), e uma seção com o nome de um perfil do config e com `role_arn`, `source_profile`, `credential_process` ou `sso_session` vence a do config. Quem usava o awscli antes tinha o `role sso` falhando em um perfil com `failed to get shared config profile` e a mensagem citando um perfil que não existe. O `role doctor` e o `role sync` avisam, e o `role fix` tira a seção depois de guardar uma cópia (`credentials.bak-<data e hora>`, permissão 600), sem mostrar nenhum valor do arquivo. Seções só com chaves de acesso não entram.
- O `role doctor` aponta para o `role fix` no lugar do `role doctor --fix`.

## [1.6.0] - 2026-12-10

### Adicionado
- Suporte ao Python 3.9 e ao 3.10, que antes exigiam o 3.11. Quem estava no Ubuntu 22.04 (Python 3.10) ou no Debian 11 (Python 3.9) não conseguia instalar: o `pip` ignorava todas as versões do roleroster por causa do `Requires-Python`. O Python 3.8 e os anteriores continuam fora (já saíram de suporte, e o `keyring` e o `questionary` pedem o 3.9). Abaixo do 3.11, o roleroster instala o `tomli` para ler o preset.
- O CI roda a suíte no Python 3.9 e no 3.10 (Ubuntu), além do 3.11 e do 3.14 nos três sistemas.
- README: o que fazer quando o `pip` diz `No matching distribution found`. O `pipx` usa o Python com que foi instalado, não o `python` do PATH, e `pipx environment --value PIPX_DEFAULT_PYTHON` mostra qual é. A saída é `pipx install --python "$(which python3)" roleroster` ou `uv tool install roleroster`.

### Corrigido
- O teste do vigia do Chrome chamava o `ps` de verdade e falhava onde ele não existe (a imagem slim do Docker). Passa a usar uma leitura simulada.

## [1.5.3] - 2026-12-03

### Corrigido
- O vigia do Chrome do `role console` só agia numa instância com mais de 60 s de vida, então fechar a janela logo depois de abrir deixava o ícone na Dock por uns 75 s. Agora o vigia age numa instância com mais de 15 s (as 3 leituras seguidas, uns 15 s, já cobrem uma janela ainda abrindo), e o ícone sai uns 15 a 30 s depois de fechar, mesmo logo após abrir. O encerramento na abertura do próximo `role console` continua esperando 60 s.

## [1.5.2] - 2026-12-03

### Corrigido
- O vigia da 1.5.1 não encerrava o Chrome do `role console` depois que a janela fechava no X. O macOS guarda, para cada janela que o Chrome fecha, uma janela fantasma de tamanho normal e fora da tela, e o roleroster a contava como janela de verdade. Agora uma instância visitante é "sem janela" quando não tem nenhuma janela visível e nenhum processo `renderer` (o Chrome que perdeu a última janela só tem os processos `gpu` e `utility`). Uma janela minimizada ou em outro Space continua com os renderers dela e não é encerrada. O encerramento na abertura do próximo `role console` usa a mesma regra.
- Ao atualizar, um vigia da versão anterior que já estava rodando ficava com a trava e mantinha o defeito antigo. O `role console` agora encerra o vigia de outra versão e sobe o da atual. O vigia grava a versão dele na trava (`~/.config/roleroster/browser/.vigia.lock`).

## [1.5.1] - 2026-12-03

### Corrigido
- No macOS, fechar no X a janela do `role console` (modo Visitante) deixava o Chrome vivo, com o ícone na Dock, até o próximo `role console`. Agora um vigia encerra a instância visitante cerca de 15 s depois da última janela fechar. Há um só vigia por máquina (uma trava em `~/.config/roleroster/browser/.vigia.lock`), ele sobe junto com a janela, confere a cada 5 s e sai sozinho quando não resta nenhuma instância visitante. Encerra uma instância só depois de 3 leituras seguidas sem janela (uma janela minimizada ou em outro Space conta como janela), e vale o que já valia: só processo da pasta `browser/visitante-*` do roleroster, com mais de 60 s, nunca o seu navegador, e nada acontece se não der para listar os processos ou as janelas. O encerramento na abertura do próximo `role console` continua, como segunda camada. Fora do macOS o navegador já sai com a última janela e o vigia não sobe.

## [1.5.0] - 2026-12-03

### Adicionado
- `role uninstall`: remove desta máquina o que o roleroster criou, com uma lista para marcar o quê. Marcados de início: a configuração (o `.env`, o preset, o estado e o cache), o token do cofre, o bloco do shell, os arquivos da AWS do roleroster, os logins guardados pelo Granted e o pacote, que sai por último pelo `pipx` ou pelo `uv` (no Windows, o comando fica para você rodar). Desmarcados: o Granted e a AWS CLI, que saem quando foi o roleroster que os instalou ou quando vieram do Homebrew ou do `winget`. Mostra o que vai sair e pede confirmação, com "Não" de padrão. O `uninstall` do Granted continua em `role granted uninstall`.
- `role clean-setup`: apaga a configuração inteira para começar do zero com `role init`. O pacote, o Granted e a AWS CLI ficam. No fim, mostra o `role init --preset <origem>` do preset que estava instalado.
- `role clean-cache`: limpa a sessão compartilhada, as credenciais `-exported`, o cache do sync e os tokens SSO e as credenciais em cache do Granted (`granted sso-tokens clear --all` e `granted cache clear --all`). O próximo `role sso` pede o login de novo, e a configuração não muda.
- README: como instalar o preset da DreamSquad (o `dreamsquad.toml` do repositório privado `dreamsquad-team/roleroster-presets`), direto do repositório ou de um clone local, e quando usar cada forma.
- Depois de instalar um preset (`role preset` ou `role init --preset`), o roleroster avisa o que a configuração atual responde diferente dele (o perfil base, a conta, o role e o portal SSO) e sugere o `role clean-setup`, porque as respostas valem mais que o preset.

### Alterado
- O `role uninstall` e o `role clean-setup` apagam o config da AWS do roleroster inteiro, inclusive os perfis escritos à mão na seção MANUAL. Um config que não é só do roleroster (o `~/.aws/config` ou outro caminho escolhido) vai para um backup ao lado, e do arquivo de credenciais dele saem só as `-exported`.
- Depois do `role uninstall` e do `role clean-setup`, o terminal atual esquece as variáveis que vieram do `.env` apagado (os arquivos da AWS e as preferências do navegador), para a configuração seguinte não pular passos.

### Corrigido
- Uma configuração cancelada no meio (Ctrl-C, ou três respostas inválidas) gravava o que já tinha sido respondido. Uma segunda tentativa, por exemplo com um preset, não perguntava de novo e mantinha as respostas da primeira, como um role errado no perfil base. Agora a configuração em passos (o primeiro `role sso`, o `role setup` e o `role squads`) só grava no fim: o `.env`, o config da AWS, o token e o navegador do Granted.
- O `role init` cancelado no meio gravava o preset já aceito, e um Ctrl-C mostrava um traceback. Agora o preset e o bloco do shell só são gravados no fim, e o cancelamento só avisa.

## [1.4.0] - 2026-12-01

### Alterado
- As abreviações do roleroster no `role sso`, no `role console` e no `role sync` são todas maiúsculas: `-I` (inclui os inativos) e `-N` (não renova) se juntam a `-R`, `-S`, `-U`, `-B` e `-T`. As minúsculas ficam para o `assume` do Granted, que recebe tudo o que não é do roleroster (`-r` região, `-s` serviço, `-t` terminal, `-u` URL). O `-i` e o `-n` continuam valendo até a 2.0, sem aparecer na ajuda.
- `role cache` virou `role cache-time`, e o `role cache` volta a ser só o do Granted. O `role cache <duração>` da 1.3.0 continua funcionando até a 2.0.
- A ajuda dos subcomandos (`role sync -h`, `role init -h` e os outros) está em português, com `uso: role sync`, e sem as flags internas. Um argumento desconhecido é apontado pelo subcomando (`role sync: erro: ...`).

### Corrigido
- `role -help`, `role -version` e `role -v` mostravam a ajuda ou a versão do Granted, porque ele aceita essas flags com um traço só. Agora todas as grafias (`-h`, `--help`, `-help`, `help`, `-v`, `-V`, `--version`, `-version` e `version`) são do roleroster, e a versão traz a do Granted na linha de baixo. As do Granted sozinhas: `role granted -h` e `role granted -v`.
- `role sso -h` e `role console -h` mostravam a ajuda do `assume` do Granted, sem as opções do roleroster. Agora mostram as do roleroster e apontam `role assume -h` para as do Granted, inclusive fora da função de shell. Com `-help`, o `role sso` ainda fazia o sync e abria o seletor antes de mostrar a ajuda.

## [1.3.0] - 2026-12-01

### Adicionado
- Cache do Confluence. O `role sso` e o `role console` usam os perfis já gravados no config dentro do tempo escolhido: a cada uso (sem cache), 10 min, 30 min, 1 h, 12 h ou 24 h, com 12 h de padrão. A primeira configuração pergunta, e quem já usa o roleroster responde uma vez no próximo `role sso`. `role cache [duração]` muda o tempo, o preset pode fixá-lo (`[confluence] cache = "12h"`), `role sso -R` (`--refresh`, também no `role console`) busca na hora e o `role sync` sempre busca. Mudar os squads, o preset ou o perfil base, ou usar `-i`, faz a busca seguinte ir ao Confluence.
- Se a busca não encontra o perfil digitado e os perfis vieram do cache, o roleroster busca no Confluence e procura de novo.
- Sync incremental: o roleroster guarda a versão de cada página e só baixa o corpo das que mudaram desde a última leitura. Um sync sem mudanças faz só as requisições da listagem.
- `role sso -` (e `role console -`) volta ao perfil usado antes do último, como o `cd -`. Na busca, os perfis usados por último aparecem primeiro.
- Tab no zsh, no bash e no fish: comandos, flags e nomes dos perfis.
- Sem o fzf, o roleroster mostra um seletor próprio, com filtro, em vez de cair no seletor do Granted, também no PowerShell. Sem terminal, o seletor do Granted continua valendo.
- Um comando digitado errado (`role sycn`) recebe uma sugestão, em vez da ajuda inteira do Granted.
- O `role status` mostra quando foi o último sync e o tempo do cache. O `role doctor` confere o tempo do cache.
- Novas tentativas, com espera curta, quando o Confluence responde 429, 502, 503 ou 504.

### Alterado
- `role cache` passa a ser do roleroster. `role cache list` e `role cache clear` continuam indo ao Granted, como o `role granted cache`.
- As falhas de rede dizem a causa (certificado não confiável, endereço não encontrado, conexão recusada, tempo esgotado, conexão cortada), e a de certificado aponta o `SSL_CERT_FILE`.
- Mensagens que estavam sem acento.

### Corrigido
- O sync mostrava um traceback, em vez de "Sync ignorado", quando a resposta não era JSON (um proxy ou a página de login da rede no caminho), quando a conexão caía no meio da resposta ou quando o JSON vinha sem os campos esperados. Uma falha ao gravar o config também passa a só avisar.
- O `role sso` mostrava um traceback quando o arquivo de config da AWS não existia.
- Qualquer comando `role` mostrava um traceback quando a pasta do script de shell não aceitava escrita. Agora ele avisa e segue com o script antigo.
- PowerShell: o `-s`, o `-t` e o `-u` do assume (serviço, terminal e URL) viravam o `-S`, o `-T` e o `-U` do roleroster, porque o PowerShell ignora a caixa. Agora a comparação respeita a caixa.
- O preset era lido de novo duas vezes por página do Confluence durante o sync.
- O README dizia que as pastas das janelas visitantes saíam depois de 2 dias. Desde a 1.2.0 elas saem quando nenhum processo as usa há 5 minutos.

## [1.2.0] - 2026-11-30

### Adicionado
- Suporte ao Windows, no PowerShell: o Windows PowerShell 5.1 e o PowerShell 7. O `role init` grava o bloco no perfil `CurrentUserAllHosts` de cada edição instalada, com a função `role` (`sso`, `console`, `assume`) e a renovação automática no prompt, num `roleroster.ps1` que faz o mesmo que o `roleroster.sh`. Também baixa o Granted 0.40.0 para o Windows (zip, x86_64 e arm64, com o SHA-256 fixado) em `%LOCALAPPDATA%\roleroster\bin`, sem administrador, oferece a AWS CLI pelo `winget` e, com a sua confirmação, libera os scripts locais (`RemoteSigned`, só para o seu usuário) quando a política do PowerShell é `Restricted`.
- Os navegadores são achados no Windows (Chrome, Brave, Edge, Chromium e Firefox) e o modo Visitante abre a janela sem depender do terminal.
- O `role doctor` confere a integração com o PowerShell, a política de execução e o `assume.ps1`.
- O CI roda a suíte no Windows (Python 3.11 e 3.14) e tem um job que faz o `role init` de verdade, instala o Granted real e testa o `assume` nos dois PowerShell.

### Corrigido
- Leitura e gravação de arquivos de texto sempre em UTF-8: no Windows o Python usa a página de código local, que estragaria os acentos do config da AWS e do preset. A saída redirecionada também passa a ser UTF-8, para os símbolos (✔ ✖ ›) não derrubarem o comando.
- O modo Visitante deixava um Chrome invisível vivo a cada `role console` no macOS: fechar a última janela não encerra o programa, e a instância ficava no mesmo ícone do Dock e com o mesmo ID do seu Chrome. Antes de abrir uma janela nova, o roleroster agora encerra (SIGTERM) as instâncias visitantes dele que ficaram sem janela. Só mexe em processo cujo comando leva a pasta `~/.config/roleroster/browser/visitante-*`, nunca no seu navegador, e não encerra nada se não conseguir listar as janelas ou os processos, se a instância tem menos de 60 s ou se ainda há uma janela de verdade. Fora do macOS o navegador já sai junto com a última janela, e nada é encerrado.
- A pasta de dados de uma janela visitante só é apagada quando nenhum processo a usa. Uma pasta abandonada sai depois de 5 minutos parada, não mais depois de 2 dias, e uma janela ainda aberta nunca perde a pasta.

## [1.1.0] - 2026-11-30

### Adicionado
- O preset pode vir de um arquivo dentro de um repositório git: `role init --preset git@github.com:empresa/presets.git#empresa.toml` (também `ssh://` e `https://...git`, com `@ref` opcional para branch ou tag). O roleroster chama o `git` da máquina (`clone --depth 1`, só `https` e `ssh`), então valem as credenciais que o git do usuário já tem, sem `gh` e sem token. O clone temporário é apagado depois da leitura.
- `role preset --update` (`-u`): o roleroster lembra a origem do preset (`preset.source`, ao lado do `preset.toml`), busca de novo, mostra as linhas que mudaram e pede confirmação. Se nada mudou, não pergunta. Presets instalados por versões anteriores não têm origem guardada, então a primeira vez pede `role preset <origem>`.

## [1.0.1] - 2026-11-30

### Adicionado
- O Chromium entra na lista de navegadores (macOS e Linux, comandos `chromium` e `chromium-browser`), com o modo visitante. O Granted o grava como `CHROMIUM`.

### Corrigido
- Documentação dos perfis do preset (`[[aws.profiles]]`): o sync reescreve o bloco a partir da cópia do preset instalada na máquina, então uma mudança no arquivo da empresa só chega a quem roda `role preset <arquivo>` de novo. O texto anterior sugeria que chegava sozinha.

## [1.0.0] - 2026-11-27

Primeira versão estável. A interface (`role sso`, `role console`, `role init`, `role preset`, `role doctor` e as variáveis do `.env`) segue o versionamento semântico daqui em diante.

### Alterado
- O `role init` não guarda mais cópia do rc do shell (`backup/.zshrc.prev`). O bloco tem 3 linhas e `role init --uninstall` o remove por inteiro. A pasta `backup` deixou de existir, e o `--uninstall` também apaga a pasta do script quando ela fica vazia (o `.env` e o estado ficam).
- Num terminal que já tem o roleroster ligado, o `role init` recarrega o script na hora (zsh, bash e fish), sem pedir terminal novo. Na primeira instalação o aviso ficou numa linha: "Abra um terminal novo para usar o role." Um programa filho não consegue mudar o shell que o chamou, então a primeira vez precisa do terminal novo.
- Classificação do pacote no PyPI: de Alpha para Production/Stable, com o Python 3.14 listado.

## [0.4.1] - 2026-11-27

### Removido
- O `role sync` não guarda mais a cópia `backup/config.prev` do config da AWS a cada uso. Só o bloco gerado muda, e o resto do arquivo fica como estava. O `role init` continua guardando o rc do shell antes de editá-lo.

## [0.4.0] - 2026-11-27

### Adicionado
- O preset aceita perfis SSO diretos (`[[aws.profiles]]` com `name`, `account_id`, `role` e `region` opcional), para a empresa entregar contas como Sandbox e Production a todo mundo. O sync grava esses perfis num bloco próprio do config da AWS (`# >>> preset ... <<<`) e o reescreve a cada uso, então mudar o preset muda os perfis de quem o instalou e remover um perfil do preset o remove do config. Um perfil escrito à mão com o mesmo nome vence, e um perfil do Confluence com o mesmo nome cede ao do preset. `role preset` mostra os perfis antes de pedir a confirmação.

## [0.3.0] - 2026-11-27

### Adicionado
- Suporte ao fish 3.2 ou superior, no macOS e no Linux. O `role init` detecta o fish (ou use `--shell fish`), grava o bloco em `~/.config/fish/config.fish` e copia o `roleroster.fish`, que faz o mesmo que o `roleroster.sh`: `role sso`, `console` e `assume`, o aviso de Granted ausente e a renovação automática antes de cada prompt. Testado no fish 3.6 e no 4.0.
- `role init` e `role doctor --fix` oferecem instalar a AWS CLI (opcional). No macOS com Homebrew usam `brew install awscli`. No Linux baixam o instalador oficial da versão 2.42.5, conferem o SHA-256 fixado no pacote e instalam em `~/.local/aws-cli`, sem `sudo`. `--aws-cli` instala sem perguntar, `--no-aws-cli` não oferece, e `--yes` sozinho não a instala.

### Alterado
- A mensagem "precisa do shell" também cita o `source` do fish.
- CI: `actions/checkout` e `actions/setup-python` na versão 7, `actions/upload-artifact` na 7 e `actions/download-artifact` na 8. O CI instala o fish para rodar os testes dele.

## [0.2.1] - 2026-11-27

### Corrigido
- Sem o Granted, `role sso`, `role console` e `role assume` terminavam com `no such file or directory: .../assume`. Agora avisam "O Granted não está instalado. Rode role init para instalar." e `sso` e `console` param logo depois do sync, antes de pedir o perfil.
- `role sync`, `role squads` e `role setup` (portanto o primeiro `role sso`) oferecem instalar o Granted quando ele falta, e não só o `role init`.
- Um Granted instalado depois que o terminal abriu é reconhecido no uso seguinte, sem abrir outro terminal.
- O navegador escolhido no roleroster (que fica no `.env`) é regravado no config do Granted quando o config não o tem, por exemplo se o Granted foi instalado depois da escolha ou o `~/.granted` foi apagado. Antes, o Granted fazia as perguntas de primeira execução dele ("Use Firefox as default Granted browser?") no meio do `role sso`. O `role doctor` avisa e o `--fix` regrava.

## [0.2.0] - 2026-11-27

### Adicionado
- `role init` e `role doctor --fix` instalam o Granted quando ele falta, sempre com confirmação (`role init --yes` aceita sem perguntar). No macOS com Homebrew usam o `brew`. No Linux, e no macOS sem Homebrew, baixam o binário da release 0.40.0, conferem o SHA-256 fixado no pacote e copiam `granted`, `assume` e `assumego` para `~/.local/bin`, sem `sudo`.
- O script de shell reconhece o Granted em `~/.local/bin` e acrescenta essa pasta ao `PATH` quando precisa.

### Alterado
- README reescrito com as formas de instalação (uv, pipx, pip em ambiente virtual, GitHub e código-fonte), instalação do Granted por sistema, atualização, remoção e problemas comuns.
- O aviso de Granted ausente mostra o comando de instalação do seu sistema e aponta para `role init`.

## [0.1.0] - 2026-11-27

### Adicionado
- Comando `role` (e `roleroster`): `sso`, `console`, `assume`, `sync`, `squads`, `setup`, `status`, `browser`, `notices`, `token`, `doctor`, `preset` e `init`. O que não é do roleroster vai para o Granted.
- Sincronização dos perfis de Switch Role das páginas do Confluence para o `~/.aws/config` (bloco gerado, seção manual preservada).
- Onboarding em passos, com perguntas só do que não dá para adivinhar.
- Preset de empresa (TOML) para dispensar perguntas que a empresa já sabe: `role preset` e `role init --preset`.
- Navegador do console e do login SSO (Chrome, Brave, Firefox, Edge) e três modos de abrir as contas: perfil fixo, visitante (janela isolada) e um perfil por conta.
- Renovação automática das credenciais, com `role notices on|off` para silenciar a linha de andamento.
- Token do Confluence no cofre do sistema (Keychain, Credential Manager, Secret Service), com `.env` como alternativa.
- `role doctor` com `--fix` e `--online`.
- Suporte a zsh e bash (3.2 ou superior) em macOS e Linux.
