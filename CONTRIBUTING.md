# Contribuindo

## Ambiente

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
```

Requer Python 3.9 ou superior (o código não pode usar o que veio depois: `tomllib`, `datetime.UTC` e `zip(strict=True)` ficam de fora, e o CI roda o 3.9 e o 3.10), e zsh, bash e fish instalados para os testes de shell (eles pulam o que não existir). O fish mínimo é o 3.2. Os testes do PowerShell (`tests/test_powershell.py`) usam o `pwsh` (e, no Windows, também o `powershell` 5.1) e pulam se não houver nenhum. No Windows os testes de zsh, bash e fish pulam, e valem os do PowerShell: use `py -m venv .venv`, `.venv\Scripts\pip install -e .[dev]` e `.venv\Scripts\python -m pytest`.

## Regras que os testes protegem

- **Nenhum teste toca no seu computador.** `tests/conftest.py` troca o `HOME`, a pasta do roleroster e o cofre por versões temporárias. Não chame o Granted, o Keychain ou a rede de dentro de um teste sem isso.
- **Nenhum dado de empresa no pacote.** O teste `NoCompanyDataInThePackageTest` falha se um nome de empresa, URL ou ID entrar em `src/`. Valores de uma empresa vão em um preset, fora deste repositório.
- **Um script de shell para zsh e bash** (`src/roleroster/shell/roleroster.sh`, bash 3.2+) e outro para o fish (`roleroster.fish`). No primeiro, use só o que os dois shells entendem; o que é específico fica nos blocos por shell. Uma mudança de comportamento vale para os dois arquivos, e as mesmas classes de teste em `tests/test_shell.py` rodam em zsh, bash e fish.
- **Pegadinha do fish:** `set` e `set -e` não zeram o `$status`. Uma função que termina neles devolve o erro de um comando anterior, então termine com `return 0` quando o status importar.
- **Um script para o PowerShell** (`src/roleroster/shell/roleroster.ps1`), que serve ao Windows PowerShell 5.1 e ao PowerShell 7: sem `??`, ternário nem `&&`. Tudo é global (`function global:`, `$global:`), porque o `role init` o recarrega de dentro da função `role`. Quem chama o `roleroster` ou o `assume` devolve o resultado numa variável global, nunca com `return`: o que um programa imprime entra no retorno da função. Nunca capture o stdout de um programa que mostra um seletor: no Windows ele desenha na tela pelo handle do stdout, e por isso o `pick` devolve o nome num arquivo (`--output`). O arquivo do repositório não tem BOM; o `role init` grava a cópia com BOM, que o 5.1 exige para ler acentos. A mesma mudança de comportamento vale para os três scripts, e `tests/test_powershell.py` espelha os testes do `test_shell.py`.
- **Windows:** leia e grave texto sempre com `encoding="utf-8"` (o padrão do Python no Windows é a página de código local) e use `paths.CAPTURE_TEXT` no `subprocess.run`. Nos testes, `tests/support.py` traz `POSIX_ONLY` (para o que assume zsh, `chmod` ou caminhos com `/`) e `assert_mode` (que só confere permissão onde ela existe).
- **Mensagens:** português, sem travessão, com `✔` (feito), `!` (aviso), `✖` (erro) e `›` (informação).

## Somar um conserto ao `role fix`

Cada problema com conserto automático vive num módulo de `src/roleroster/fixes/`. O módulo tem uma função `check()` que devolve uma lista de `Result` (de `fixes/base.py`): `OK`, `WARN` ou `FAIL`, o texto, uma dica e, se houver conserto, o `fix` (uma função sem argumentos que conserta e devolve o que fez). Ponha o `check` em `CHECKS`, em `fixes/__init__.py`, e o `role doctor` passa a mostrá-lo e o `role fix` a aplicá-lo. Regras:

- **O que apaga ou reescreve algo do usuário** leva `destructive=True` e, em `plan`, as linhas que dizem o que vai mudar. O `role fix` mostra o plano e pergunta com "Não" como padrão. Não crie `--yes` para isso, e não rode sem terminal.
- **Antes de apagar, guarde uma cópia** com permissão 600 se o arquivo puder ter segredo, e nunca imprima um valor do arquivo (nem na mensagem do conserto).
- **Um `Result` por item**, como uma seção por perfil, para cada um perguntar sozinho.
- **Teste a pergunta:** sim aplica, não deixa o arquivo igual, sem terminal não pergunta nem mexe, e Ctrl-C cancela. `tests/test_fixes.py` tem o molde.

## Subir a versão do Granted

O roleroster instala o Granted 0.40.0 com o SHA-256 fixado em `src/roleroster/granted_install.py`. Para testar outra versão, atualize `VERSION` e os 6 valores de `SHA256` com os hashes do `checksums.txt` da release (`granted_<versão>_<sistema>_<arquitetura>.tar.gz`), rode os testes e confirme o download real num contêiner Linux. O Windows tem 2 hashes a mais (`granted_<versão>_windows_x86_64.zip` e `..._arm64.zip`), conferidos pelo job `windows-integracao` do CI, que instala o Granted de verdade. O `role doctor` compara a versão instalada com essa constante.

## Subir a versão do fzf

O fzf instalado pelo `role init` e pelo `role fix` tem versão e SHA-256 fixados em `src/roleroster/fzf_install.py`. Para testar outra versão, atualize `VERSION` e os 6 valores de `SHA256` com os hashes do `fzf_<versão>_checksums.txt` da release (`fzf-<versão>-<sistema>_<arq>.tar.gz`, e `.zip` no Windows). Confira cada hash baixando o arquivo e rodando `shasum -a 256`, em vez de confiar só no `checksums.txt`, rode os testes e confirme o download real num Linux e no macOS (`python -c "from roleroster import fzf_install; fzf_install.install_binary(...)"` numa pasta descartável).

## Subir a versão da AWS CLI

A AWS CLI instalada no Linux tem versão e SHA-256 fixados em `src/roleroster/awscli_install.py`. Para testar outra versão, atualize `VERSION` e os 2 valores de `SHA256` (baixe `awscli-exe-linux-x86_64-<versão>.zip` e `awscli-exe-linux-aarch64-<versão>.zip` em awscli.amazonaws.com e rode `shasum -a 256`), rode os testes e confirme o `role init --aws-cli` num contêiner Linux.

## Fluxo

1. Abra uma issue descrevendo o problema ou a ideia.
2. Faça a mudança com testes. `ruff check .` precisa passar, e a cobertura não pode cair de 85% (`pytest --cov`).
3. Atualize o `CHANGELOG.md`.
4. Abra o pull request.
