# ADR 022. Backup externo do PostgreSQL por timer do systemd, cifrado com age

- **Estado:** Aceito (fatia 8, parte 1, 2026-10-14). O horário e o sorteio do item 1 da Decisão foram substituídos em 2026-11-09 (ver a atualização dessa data, no fim).
- **Plano:** [3.8](../GoblinShiftPlan.md#s3-8) (Backups), [3.7](../GoblinShiftPlan.md#s3-7) (alerta de causa "backup diário que falhou")
- **Relacionado:** [ADR 011](011-vps-kvm2-compartilhada.md) (VPS compartilhada), [ADR 013](013-openobserve-telemetria.md) (telemetria na VPS)

## Contexto

O plano pede dump diário cifrado do PostgreSQL em armazenamento de outro provedor, com 30 dias de retenção e restauração testada todo mês. O backup semanal e os snapshots da Hostinger ficam no mesmo provedor e não bastam (regra 3-2-1). Já há dado real na VPS desde a fatia 3. O alvo é o Backblaze B2 (API S3, 10 GB gratuitos, chave de aplicação com capacidades finas), escolhido no plano das fatias 7 e 8; os dados saem do Brasil, o que entra no aviso de privacidade.

Três decisões: **onde agenda**, **como cifra e envia** e **onde restaura**.

## Decisão

1. **Agendamento: timer do systemd no host** (`goblinshift-pg-backup.timer`, 06:00 UTC, por volta das 03h de Brasília, com `RandomizedDelaySec=30min` e `Persistent=true`), que roda `deploy/backup/pg-backup.sh` (substituído: ver as atualizações de 2026-11-05 e 2026-11-09) como o usuário `goblinshift`. O backup independe da aplicação: continua rodando com a API, o worker ou a manutenção quebrados, que é quando ele mais importa.
2. **Dump, cifra e envio só com ferramentas do host:** `docker exec` no container do PostgreSQL roda `pg_dump --format=custom`, o `age` cifra para a chave pública versionada em `deploy/backup/age-recipients.txt` e o `curl` envia com assinatura AWS SigV4 (`--aws-sigv4`). A credencial entra pelo stdin do curl, nunca pela linha de comando. A VPS usa uma **chave de aplicação só de escrita** (`writeFiles`, sem `readFiles`, `listFiles`, `deleteFiles`, `writeFileRetentions`, `writeFileLegalHolds` nem `bypassGovernance`): uma VPS invadida não lê nem apaga os backups. Só escrever, porém, bastaria para sobrescrever um dump pelo nome ou escondê-lo (o `hide` do B2 exige só `writeFiles`). Por isso:
   - **o bucket tem Object Lock com retenção padrão em modo compliance de 30 dias**: toda versão enviada fica imutável e impossível de apagar por 30 dias, inclusive pela conta dona do bucket. Um dump escondido ou sobrescrito continua recuperável pela listagem de versões, com uma chave de administração usada só nesse caso;
   - **o nome do dump leva 128 bits aleatórios** depois do instante UTC (`goblinshift-<instante>-<32 hex>.dump.age`), que continua ordenando os nomes, e nenhum log mostra o nome inteiro, só o instante.

   A expiração em 30 dias é regra de ciclo de vida do bucket (esconder aos 30 dias, apagar 1 dia depois), que só age quando a retenção já venceu.
3. **Restauração mensal fora da VPS:** o workflow `restore-check.yml` do GitHub Actions baixa o dump mais recente com uma chave só de leitura, decifra com a chave privada (secret do environment `backup-restore`), restaura num `postgres:18.6-trixie` efêmero (a mesma imagem do `compose.yaml`) com um papel sem superusuário, dono só do banco de destino (o dump vem de fora do runner e, restaurado por superusuário, poderia rodar `COPY ... TO PROGRAM` onde está a chave privada), e confere: destino vazio antes; dump escolhido pelo instante de envio que o S3 grava (`LastModified`), não pelo nome, que a chave da VPS escreve como quiser, recusando datas futuras além de 1 h de folga; dump com menos de 26 h; **retenção em compliance de pelo menos 30 dias** a partir do envio, lida no HEAD do objeto (`x-amz-object-lock-mode` e `-retain-until-date`; a chave de leitura precisa de `readFileRetentions`); `alembic_version` conhecida pelo código; contas e execuções acima de zero. Isso prova também que a chave privada guardada fora da VPS funciona.
4. **Alertas pelo healthchecks.io**, fora da VPS: o backup pinga `/start`, sucesso ou `/fail` no check "backup diário" (período de 1 dia, tolerância de 2 h); a restauração faz o mesmo no check "restauração mensal" (período de 31 dias). Sem ping de sucesso, o healthchecks avisa sozinho, inclusive se a VPS inteira cair.

## Alternativas descartadas

| Alternativa | Prós | Motivo da recusa |
|---|---|---|
| Serviço no Compose (container com cron, como o `supercronic`) | Fica junto da pilha; sobe e desce com `docker compose` | Mais uma imagem para manter e fixar por digest; o container precisaria do socket do Docker ou da senha do banco e das ferramentas `age`/`curl`; para quando a pilha para. O timer do host não tem nenhum desses custos |
| Ciclo no processo `maintenance` | Reaproveita um processo existente, com telemetria pronta | Acopla o backup à saúde da aplicação: o processo que falha é o mesmo que deveria salvar o banco. Exigiria `pg_dump` e `age` na imagem da aplicação |
| GitHub Actions puxando o dump por SSH | Nada agendado na VPS | A chave de deploy da CI só executa `deploy.sh` (forced command); abrir outro comando amplia a superfície de quem invade o GitHub. O dump trafegaria em claro até o runner |
| `rclone` ou CLI da AWS para o upload | Upload multipart, retomada | Pacote a mais no host; o `rclone` faz HEAD e listagem por padrão, que a chave só de escrita não permite. Um PUT do curl com SigV4 cobre até 5 GB, folga grande sobre um banco de 10 GiB comprimido |
| `gpg` em vez de `age` | Disponível em todo lugar | Configuração e chaves bem mais complexas; o `age` tem um formato só, chaves curtas e está no Ubuntu 24.04 |

## Consequências

- **Chave privada é ponto único de perda:** perdê-la perde todos os backups. Fica em dois lugares fora da VPS (gerenciador de senhas e secret `BACKUP_AGE_IDENTITY`). A restauração mensal prova que a cópia do GitHub funciona.
- **Enquanto `age-recipients.txt` não tiver chave, o backup falha de propósito** e avisa pelo healthchecks.io, em vez de enviar texto claro.
- **O dump passa por um arquivo temporário** (`PrivateTmp`), porque o S3 não aceita corpo chunked num PUT simples. Ele já sai cifrado do pipe, então nunca toca o disco em claro.
- **Revisão "conhecida", não "igual à da `main`":** uma migração que entra na `main` depois do último dump não reprova a restauração; uma revisão que o código não conhece, sim.
- **Testes locais usam o SeaweedFS** como S3 (as imagens do MinIO deixaram de ser publicadas), com três identidades que imitam as chaves do B2: a da VPS só escreve, a da restauração só lê e lista. O teste não prova a ausência de `deleteFiles`, que é configuração da chave no B2.
- **A retenção em compliance não volta atrás:** nem a conta dona do bucket encurta o prazo ou apaga uma versão antes dos 30 dias. Um prazo configurado errado para mais só se corrige esperando, e os dados de uma conta excluída continuam nos dumps por até 30 dias (já era assim com o ciclo de vida). O custo de armazenamento dos 30 dias é fixo.
- **Dados fora do Brasil:** o B2 tem datacenters nos EUA e na UE; o aviso de privacidade e a revisão jurídica precisam tratar disso (plano das fatias 7 e 8, 2.1).

## Como verificar

- `uv run pytest tests/backup`: backup e restauração reais contra PostgreSQL e S3 locais, com o bucket de teste sob o mesmo Object Lock (dump cifrado, sem texto claro no objeto, nome com sufixo aleatório fora dos logs, credencial recusada, dump que falha, destinatário ausente, configuração incompleta, dump velho, dump com data futura, dump sem Object Lock, revisão desconhecida, chave errada, destino não vazio), com os pings conferidos num healthchecks falso; a escolha do dump e a leitura da retenção têm testes próprios (`tests/backup/test_dump_check.py`).
- **O workflow da restauração separa dependências e segredos:** as revisões do Alembic são calculadas num job sem secrets (o `uv sync` instala código do PyPI), que as repassa por `outputs`; o job do environment `backup-restore` só faz checkout (sem credencial persistida), instala o `age` pelo apt e roda os scripts versionados. As actions são fixadas por SHA. O PostgreSQL efêmero sobe por `docker run` com `log_error_verbosity=terse` e `log_min_error_statement=panic`, e o script redireciona o stderr do `pg_restore` e do `psql`: o log do Actions é público.
- **Passo pendente, fora do repositório:** o environment `backup-restore` precisa da política de branches "só `main`"; sem ela, um workflow de outro ref também receberia a chave privada.
- **Passo pendente, fora do repositório:** criar o bucket no B2 com Object Lock e retenção padrão em compliance de 30 dias, e as duas chaves com exatamente as capacidades acima. A restauração mensal reprova enquanto isso não estiver feito.
- Na VPS, depois de `sudo bash deploy/backup/install.sh` com a configuração preenchida: `sudo systemctl start goblinshift-pg-backup.service` e o objeto aparece no bucket; o check "backup diário" fica verde.
- A primeira execução manual do workflow `restore-check.yml` termina verde, e o resultado vai para o README.
- Para restaurar o PostgreSQL em produção a partir de um dump do B2, siga o [roteiro de restauração](../runbooks/restauracao.md).

## Atualização de 2026-11-05: script fora do checkout

A publicação passou para o Coolify, e `/srv/goblinshift/app` virou uma cópia parada. Ela era o único caminho que o timer usava. O `deploy/backup/install.sh` agora copia `pg-backup.sh`, `lib.sh` e `age-recipients.txt` para `/usr/local/lib/goblinshift/backup`, do root, e a unit executa dali, com o mesmo `User=goblinshift`.

- **Ordem:** o código entra no destino antes da unit. Uma cópia recusada deixa a unit anterior funcionando.
- **Diretório dividido:** o `deploy/acceptance/install.sh` também usa esse diretório, para o `lib.sh`. Os dois instaladores trocam só os próprios arquivos.
- **Custo:** mudança no backup ou chave `age` nova só chega ao timer quando o instalador roda de novo, a partir de um checkout temporário da `main` (README, "Checkout temporário na VPS"). O código do timer deixa de ser gravável pelo usuário da aplicação.
- **Compliance:** `systemctl cat goblinshift-pg-backup.service` mostra `ExecStart=/usr/local/lib/goblinshift/backup/pg-backup.sh`, e `tests/backup/test_install.py` roda esse script com `/srv/goblinshift/app` removido.

## Atualização de 2026-11-09: backup às 03:05 UTC

Por ordem do dono, às 04:45 UTC de 2026-11-09, a janela noturna da VPS ficou assim: auto-update do Coolify em `0 3 * * *` UTC, `goblinshift-pg-backup` às 03:05 UTC e `openclaw-daily-backup-2026` às 03:20 UTC. O timer versionado passa a `*-*-* 03:05:00 UTC` (00:05 de Brasília), e o `RandomizedDelaySec` passa a `0min`: a VPS já roda sem sorteio, e o horário fixo mantém o backup antes do job das 03:20 UTC. `Persistent=true` não muda.

- **Drop-in na VPS:** a troca foi feita com `10-janela-noturna.conf`, que sobrepõe o timer instalado. O `deploy/backup/install.sh` não mexe nele: remova o arquivo à mão, com `systemctl daemon-reload`, depois que o instalador levar este timer à VPS.
- **Alerta:** o check "backup diário" continua com 1 dia de período e 2 h de tolerância, ou 26 h entre sucessos. Em regime, os sucessos ficam a 24 h um do outro, mais a diferença de duração entre um dump e outro.
- **Restauração:** o `restore-check.yml` roda no dia 1, às 10:23 UTC, e o dump escolhido terá cerca de 7 h, abaixo das 26 h exigidas.
- **Compliance:** `tests/backup/test_backup_config.py` fixa o `OnCalendar` e o `RandomizedDelaySec` e confere este registro. Na VPS, `systemctl cat goblinshift-pg-backup.timer` mostra o horário efetivo.

## Atualização de 2026-11-14: conferência antes do upload e marcador do último upload bom

O `pg_dump` de um volume recriado vazio, com o esquema refeito pelo migrate, sai com status 0. Sem conferência, esse dump viraria o backup bom do dia, e só a restauração mensal perceberia.

- **Conferência:** o `pg-backup.sh` exige a tabela `alembic_version` e ao menos uma linha em `app_user`. O `pg_dump` usa o mesmo snapshot que a conferência, mesmo quando a purga do banco roda em paralelo. Se faltar esquema ou conta no snapshot, o script sai com erro e pinga `/fail`.
- **O que continua aberto:** o ciclo de vida do bucket expira cada dump aos 30 dias (mais 1 para apagar), sem olhar se existe um dump bom mais novo. Depois de 31 dias seguidos de `/fail`, o último dump bom some. Guardar o último bom não cabe no script, porque a chave do host só escreve e não lista nem apaga. Fica como decisão e aplicação do dono, por retenção do Object Lock ou por regra de ciclo de vida.
- **Marcador:** para os `/fail` repetidos não passarem em silêncio, o script grava `/var/lib/goblinshift-backup/last-upload-ok` só depois que o PUT recebe HTTP 200 da API S3. O conteúdo é apenas o instante UTC do upload (`2026-11-14T03:05:42Z`), sem bucket nem chave.
  - O diretório vem do `StateDirectory=goblinshift-backup` da unit, com `StateDirectoryMode=0700`. O arquivo tem modo 0600 e pertence ao usuário do serviço, então só ele e o root o leem.
  - A gravação passa por um temporário e um rename, então uma falha antes do fim deixa o marcador anterior intacto.
  - Até o daemon-reload da reinstalação, a unit antiga ainda pode chamar o script novo sem `STATE_DIRECTORY`. Nesse caso, um PUT aceito preserva o ping de sucesso e gera um aviso no journal. A nova unit fornece o diretório e habilita a gravação do marcador.
  - Quem lê o marcador fica fora deste repositório: a conferência de estado do host, que alerta quando ele passa de 2 dias. É um segundo sinal, independente do healthchecks.io. Enquanto essa leitura não estiver ligada no host, o marcador é gravado, mas ninguém o confere.
  - Se o `date` ou o `mv` do marcador falharem depois do PUT aceito, o script pinga `/fail` com o dump já no bucket. A escolha é conservadora: o alerta prefere um falso positivo a um marcador que não reflete o último upload.
- **Custo:** como o resto do backup, a mudança só chega ao timer quando o `deploy/backup/install.sh` roda de novo, a partir de um checkout temporário da `main`.
- **Compliance:** `tests/backup/test_pg_backup.py` cobre:
  - o banco migrado sem contas e o banco sem esquema, que não enviam nada;
  - o marcador gravado com modo 0600 e só o instante;
  - o marcador intacto quando o upload falha.

  `tests/backup/test_backup_config.py` fixa o `StateDirectory` da unit. `tests/backup/test_install.py` roda o script instalado, confere o dono e o modo do marcador e simula a unit antiga após falha no daemon-reload. Os testes de upload exercitam falhas de `date` e `mv` depois de criar o temporário.

## Atualização de 2026-11-28: unit endurecida e repetição limitada depois de falha

- **Problema:** o timer dispara às 03:05 UTC, logo depois da atualização da plataforma. Uma falha passageira nesse horário, como o Docker reiniciando, perdia o backup do dia. A unit também tinha menos endurecimento que a da aceitação (`deploy/acceptance/goblinshift-acceptance.service`).
- **Repetição:** `Restart=on-failure` com `RestartSec=15min`, limitada por `StartLimitIntervalSec=6h` e `StartLimitBurst=4`. Uma falha ganha até 3 novas tentativas, de 15 em 15 minutos. Se as 4 partidas falharem, a unit para de repetir e fica `failed` até o timer do dia seguinte. Cada tentativa que falha pinga `/fail` no healthchecks.io. O healthchecks.io só notifica quando o estado muda: falhas seguidas geram um alerta, e uma tentativa que dá certo depois pinga sucesso e gera a notificação de recuperação.
- **Endurecimento:** `UMask=0077`, `CapabilityBoundingSet=` vazio (o serviço roda como `goblinshift` e não precisa de nenhuma capability), `PrivateDevices`, `ProtectKernelTunables`, `ProtectKernelModules`, `ProtectKernelLogs`, `ProtectControlGroups`, `ProtectClock`, `ProtectHostname`, `RestrictNamespaces`, `RestrictRealtime`, `LockPersonality`, `SystemCallArchitectures=native` e `RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6` (socket do Docker e `curl`). `ProtectSystem` continua `full`, e não `strict`, porque o socket do Docker fica em `/run`.
- **Diferença para a aceitação:** a unit da aceitação permite `AF_NETLINK` por causa do `getaddrinfo` do glibc. O backup fica sem ele. Se o journal mostrar falha de resolução de nome depois da reinstalação, a correção é acrescentar `AF_NETLINK` à unit e ao `tests/backup/test_backup_config.py`.
- **Custo:** a unit nova só vale depois que o dono roda o `deploy/backup/install.sh` de novo na VPS, a partir de um checkout temporário da `main`. Na sequência, ele roda `systemd-analyze verify` e `systemd-analyze security goblinshift-pg-backup.service`.
- **Compliance:** `tests/backup/test_backup_config.py` fixa o endurecimento e os limites da repetição.
