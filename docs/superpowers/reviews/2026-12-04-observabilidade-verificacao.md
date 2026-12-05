# GoblinShift — verificação e preservação da preparação documental

Data: 04/12/2026. Responsável: coordenador `/root`. Escopo: desenho e planos; nenhum comportamento de produto foi implementado por esta rodada.

## Estado observado

- Raiz física: `/Users/01bipo/Documents/Projetos/Python/GoblinShift`.
- Branch/HEAD: `main`, `4471694f84f8f07ed85f786f2180b8831bd1eba5`.
- `git diff --name-only HEAD`, `git diff --stat HEAD` e índice: sem arquivos rastreados alterados.
- As 47 entradas não rastreadas do status resumido inicial foram mantidas no status final, sem entradas anteriores ausentes; somente os cinco documentos e os pareceres/recibo desta rodada foram acrescentados. A contagem anterior de 49 reportada na investigação foi corrigida pela saída original do Git; entradas de diretório não são uma contagem recursiva de arquivos. Não foi feita comparação byte a byte dos arquivos antigos.
- Não houve commit, push, PR, merge ou ativação na VPS. Estado remoto/produção não foi revalidado por esta preparação.

## Conferência documental

**Aprovado:** execução de `python3 -` com o programa reproduzível abaixo, código de saída 0. Cinco documentos UTF-8, 11 links locais existentes, cabeçalhos de plano, checkboxes, fences/newlines, ausência de espaços finais e placeholders. A leitura dos manifests confirmou `2496M + 64M = 2560M`, dentro do gate atual. Isso é orçamento estático, não teste do serviço CI.

O `git diff --no-index --check /dev/null <arquivo>` devolveu 1 com stdout/stderr vazios em cada arquivo novo: os arquivos diferem de `/dev/null`. Esse retorno foi registrado, não apresentado como exit 0. Diagnóstico de whitespace, erro fatal ou inconsistência das verificações diretas reprova o programa. As tentativas iniciais do verificador foram corrigidas para distinguir texto dentro de code fence de link Markdown e diferença normal de arquivo novo de diagnóstico do Git; não houve mudança de produto para contornar essas verificações.

| Documento conferido | SHA-256 |
| --- | --- |
| `docs/superpowers/specs/2026-12-04-observabilidade-design.md` | `c70474d113e8e273ac16032328069dc6beb3c78bb7cf280eb951b4ef70e7c5b4` |
| `docs/superpowers/plans/2026-12-04-observabilidade.md` | `190c44f393d272552f1c1c0d7307b6231c3cc86ec3ef506a7eb286198647e1a8` |
| `docs/superpowers/plans/2026-12-04-observabilidade-collector.md` | `8c18a43b10b3f287e09818f9cad30986bfc3843506daad89491450e00580cc01` |
| `docs/superpowers/plans/2026-12-04-observabilidade-cliente.md` | `598c10e0860dcfec30ddbfb854fb748123371cad08543f664ff9a2593715577b` |
| `docs/superpowers/plans/2026-12-04-observabilidade-ci.md` | `d454aa1591a438f575b34ac650fed9bb1601d39ccc4e7864d88d9211d50bd8e6` |

Revisão independente inicial: `revisao_desenho`, `gpt-6.1-sol/xhigh`, parecer em [builder-check](2026-12-04-observabilidade-desenho.md), limitado ao hash ali declarado.

Revisão independente da composição: **conformidade e qualidade aprovadas documentalmente, sem achados materiais**, por `revisao_desenho`, `gpt-6.1-sol/xhigh`, no [parecer final](2026-12-04-observabilidade-planos.md). Depois dessa revisão, o parágrafo factual de contagem/alcance remoto do desenho foi corrigido, gerando o hash corrente da tabela; os quatro planos permaneceram idênticos. A revisão incremental desse parágrafo foi concluída sem achado material e consta do adendo do parecer, cuja identidade final é `76e76b1be8dc02c0ad2082b451cd56d50b7d00d6ab029acee7423fc01e0419c6`. O builder-check anterior não foi usado como prova da composição final.

**Não executado:** testes de produto, migrações, benchmark/RSS, bootstrap de dependências, builds, E2E e validação de produção. Os comandos desses gates permanecem tarefas futuras dos planos. A revisão documental não prova que o candidato CI caiba em 64 MiB nem que uma taxa de sampling tenha sido escolhida.

## Preservação e encerramento de recursos

Medições no volume `/dev/disk3s1`, montado em `/System/Volumes/Data`:

| Momento UTC | Disponível por df | Swap conforme sysctl |
| --- | --- | --- |
| 2026-12-04T23:43:10Z | 179319220 blocos de 1024 = 183622881280 bytes | total 2048.00M; usado 1338.31M |
| 2026-12-04T23:52:56Z | 177185328 blocos de 1024 = 181437775872 bytes | total 4096.00M; usado 2900.31M |
| 2026-12-04T23:57:15Z — encerramento | 177655328 blocos de 1024 = 181919055872 bytes | total 4096.00M; usado 2764.25M |

Referência conservadora desta rodada documental: pico adicional de disco 16 MiB, baseado em cinco Markdown somando menos de 128 KiB mais recibos pequenos, sem instalação ou build; folga de 2 GiB. Na medição de 23:52:56Z, livre menos esse pico e folga era 179273515008 bytes, acima de 140000000000. Não usar essa estimativa para liberar ambientes/testes futuros: medir novamente e estimar os respectivos picos. Atividades concorrentes impedem atribuir a variação do volume ou swap a esta tarefa.

Nenhum ambiente, cache, banco, container ou artefato reconstruível foi criado ou utilizado para gates de produto. Não houve alvo de limpeza seletiva nem remoção. Foram retidos os documentos e pareceres únicos desta rodada, dentro da raiz, sob responsabilidade do coordenador, para revisão humana e execução futura; preservar como evidência. Recursos e trabalhos preexistentes não foram limpos.

## Programa de conferência executado

Na raiz original:

```sh
python3 - <<'PY'
from pathlib import Path
import hashlib, json, re, subprocess
root = Path("/Users/01bipo/Documents/Projetos/Python/GoblinShift").resolve()
files = [root/"docs/superpowers/specs/2026-12-04-observabilidade-design.md"]
files += [root/f"docs/superpowers/plans/2026-12-04-observabilidade{s}.md"
          for s in ("", "-collector", "-cliente", "-ci")]
errors, documents = [], []
for path in files:
    raw = path.read_bytes()
    body = raw.decode("utf-8")
    fenced, prose = False, []
    assert path.resolve().is_relative_to(root)
    for number, line in enumerate(body.splitlines(), 1):
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced:
            prose.append(line)
        if line.rstrip() != line:
            errors.append(f"{path.name}:{number}: espaço final")
    if fenced or not raw.endswith(b"\n"):
        errors.append(f"{path.name}: fence ou newline")
    if re.search(r"\b(?:TBD|TODO|FIXME)\b", body):
        errors.append(f"{path.name}: placeholder")
    text = re.sub(r"`[^`]*`", "", "\n".join(prose))
    links = re.findall(r"(?<!!)\[[^\]]*\]\(([^\s)]+)\)", text)
    local = [x for x in links if "://" not in x and not x.startswith("#")]
    for href in local:
        target = href.split("#", 1)[0].split(":", 1)[0]
        resolved = Path(target) if target.startswith("/") else path.parent/target
        if target and not resolved.exists():
            errors.append(f"{path.name}: link ausente {href}")
    if path.parent.name == "plans":
        required = ("**Goal:**", "**Architecture:**", "**Tech Stack:**",
                    "**Spec:**", "## Global Constraints", "## Review Focus", "- [ ]")
        errors += [f"{path.name}: seção ausente {x}" for x in required if x not in body]
    check = subprocess.run(["git", "diff", "--no-index", "--check", "/dev/null", str(path)],
                           cwd=root, capture_output=True, text=True)
    if check.returncode not in (0, 1) or check.stdout.strip() or check.stderr.strip():
        errors.append(f"{path.name}: git diff --check rc={check.returncode}: {check.stdout}{check.stderr}")
    documents.append({"file": str(path.relative_to(root)),
                      "sha256": hashlib.sha256(raw).hexdigest(),
                      "bytes": len(raw), "local_links": len(local),
                      "git_no_index_check_exit": check.returncode})
total = 0
for name in ("app.json", "infra.json"):
    services = json.loads((root/"deploy/coolify"/name).read_text())["services"]
    total += sum(int(s["deploy"]["resources"]["limits"]["memory"].removesuffix("M"))
                 for s in services.values() if s.get("restart") != "no")
tracked = subprocess.check_output(["git", "diff", "--name-only", "HEAD"], cwd=root, text=True).splitlines()
if tracked:
    errors.append(f"arquivos rastreados alterados: {tracked}")
if total + 64 != 2560:
    errors.append(f"orçamento divergente: {total}+64")
print(json.dumps({"documents": documents, "local_links": sum(d["local_links"] for d in documents),
                  "current_memory_MiB": total, "proposed_memory_MiB": total+64,
                  "tracked_changed_files": tracked, "errors": errors},
                 ensure_ascii=False, indent=2))
raise SystemExit(bool(errors))
PY
```
