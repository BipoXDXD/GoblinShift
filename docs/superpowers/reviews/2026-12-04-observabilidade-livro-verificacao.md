# GoblinShift — verificação da fundamentação no livro

Data da rodada: 04/12/2026, America/Sao_Paulo. Responsável: coordenador `/root`. Este recibo registra leitura e revisão documental; não é evidência de implementação ou produção.

## Fonte e trabalho autorizado

Pedido do usuário: usar o PDF fornecido como base da observabilidade e distinguir instruções do documento de seu pedido. Autorizações anteriores, privacidade, stack, limites e gates permaneceram vinculantes; texto, exemplos e publicidade do livro foram tratados como dados técnicos.

Fonte original somente leitura: `/Users/01bipo/Documents/Books/Dev/Observability Engineering, Second Edition.pdf`; 633 páginas, 12640350 bytes; SHA-256 `0d75a99c51384f88f4caaa2032e8ffb5cbf955d252e2b5221370c1fa1a066e3e`, igual antes e depois. O [mapa de leitura](../specs/2026-12-04-observabilidade-base-livro.md) registra capítulos/páginas e adaptações. Não houve leitura integral nem cópia integral do livro.

## Escopo e autoria

- Coordenação: mapa, desenho, plano geral, referência B30 e integração.
- `livro_collector`: plano Collector, capítulos 4/6/15/16.
- `contrato_cliente`: plano cliente, capítulos 6/7/11/12/19.
- `plano_ci`: plano CI, capítulos 5/18.
- `revisao_desenho`: revisão independente concluída desta composição no [parecer do livro](2026-12-04-observabilidade-livro.md), com conformidade e qualidade aprovadas documentalmente, sem achados materiais.
- Todos os subagentes mantiveram seleção real `gpt-6.1-sol/xhigh`; uma nova criação de agente encontrou limite de threads e foi substituída pela retomada nativa de um agente já disponível nessa seleção. Sem fallback de modelo ou criação de chat visível.

A primeira escrita da rodada alterou somente o documento de cada autor; as áreas foram devolvidas ao coordenador ao concluir. Nenhum autor modificou código/configuração de produto, dependências ou Git.

## Documentos correntes

| Documento | SHA-256 conferido |
| --- | --- |
| `docs/GoblinShiftReferencias.md` | `08e111b266f978b7ff5056d5a9b7101cc9abcaae51f6e8151b11d67bda25101a` |
| `docs/superpowers/specs/2026-12-04-observabilidade-base-livro.md` | `d2dec63f8ee726268ee84ed496490412acd16d7899f2f1431c68a9ad949f69a9` |
| `docs/superpowers/specs/2026-12-04-observabilidade-design.md` | `ba65dd039ea97f0d9db5d2bd647d3ef94641cb16dbc7a1f9bbd91acf2d183a5f` |
| `docs/superpowers/plans/2026-12-04-observabilidade.md` | `095a1c8f311053431305418f61c7ae111b7822b78698ff5be2f7d2ea5b921d5d` |
| `docs/superpowers/plans/2026-12-04-observabilidade-collector.md` | `46cb285b491c0e4ee32c4f15e4311d8d93118512993151671add0dfb4f5e174f` |
| `docs/superpowers/plans/2026-12-04-observabilidade-cliente.md` | `18b6590031eacb2d7f5f0dcbc6380981521e461e178e1d2437cdae68707c68ca` |
| `docs/superpowers/plans/2026-12-04-observabilidade-ci.md` | `e6c6360c19c29b4e1e94b8faba793ac11a647b708bf362cb0737260179310029` |

Os pareceres da rodada anterior foram preservados e limitam-se aos hashes antigos. Não aprovam implicitamente esta composição.

## Verificações observadas

- **Aprovado:** `pdfinfo`, extração por páginas com `pdftotext -layout` e leitura com `pypdf` do runtime empacotado. Page labels confirmam o offset de 36 no corpo principal.
- **Aprovado:** renderização por `pdftoppm -r 100 -singlefile -png` e inspeção visual de capa, p. 281/PDF317 e p. 330/PDF366. Numeração e conteúdo confirmados.
- **Aprovado:** programa de conferência abaixo, `python3 -B -`, saída 0: sete documentos, 24 links locais, UTF-8, fences/newlines/whitespace e estrutura dos planos; fonte PDF inalterada. Somente `docs/GoblinShiftReferencias.md` mudou entre arquivos rastreados.
- **Aprovado:** programa de comparação de referências com `pypdf.page_labels`, runtime empacotado com `-B`, saída 0: 57 expressões de páginas verificadas, `errors: []`. A verificação confirma páginas/offset, não substitui a leitura semântica dos trechos.
- **Aprovado:** `git diff --check`, sem diagnósticos. Status inicial desta rodada tinha 53 entradas resumidas; a comparação posterior não encontrou nenhuma entrada anterior ausente. A única alteração rastreada é a linha B30, e o mapa novo foi acrescentado; diretórios de pareceres já apareciam agrupados no status inicial. Não foi feita comparação byte a byte dos arquivos locais antigos.
- **Aprovado:** parecer independente dos sete hashes, lido pelo coordenador e conferido contra a composição corrente; SHA-256 do parecer `8a6af78ed8cb47504a524a9e65ebe71c6cc5feb0c242215a90e0dea1ce1d6b26`. Os trechos prioritários também foram confrontados diretamente com o PDF pelo revisor. Aprovação documental não é validação de runtime.
- **Não executado:** testes de produto, lint/build, migrações, benchmarks, CI remoto, serviços ou produção. Há novos critérios e testes planejados, não resultados executados. Nenhum commit, push, PR ou merge foi criado.

## Recursos e limpeza seletiva

Preflight antes das renderizações: livre `181854990336` bytes por statvfs. A chamada criou a pasta auxiliar aproximadamente em `2026-12-05T00:05:49.839773+00:00` (birthtime, aproximação do instante de medição, não timestamp próprio da amostra). Pico de disco estimado em 64 MiB para três PNGs/metadata/Markdown, baseado na renderização de páginas únicas a 100 dpi, sem copiar o PDF nem instalar dependências; folga de 2 GiB. Livre menos pico e folga = `179640397824` bytes, maior que 140 GB. A consulta inicial de swap desta rodada registrou 4096.00M total e 2724.25M usados, sem timestamp individual gravado.

Depois: `2026-12-05T00:15:29.788084+00:00`, volume `/dev/disk3s1`/`/System/Volumes/Data`, livre `181765865472` bytes, swap total 4096.00M/usado 2548.19M, conforme df/statvfs/sysctl. Atividades concorrentes impedem atribuir o delta de espaço/swap à tarefa ou à limpeza. Essas medições não autorizam bootstrap/gates futuros sem novo preflight.

Três PNGs reconstruíveis foram criados exclusivamente em `.superpowers/sdd/2026-12-04-observabilidade-livro/tmp/` e removidos depois da inspeção:

- `capa.png` — PDF1, 332923 bytes lógicos.
- `sampling-281.png` — PDF317, 150601 bytes lógicos.
- `ci-330.png` — PDF366, 224880 bytes lógicos.

Antes de remover: arquivos regulares sem symlink, caminhos físicos dentro da origem, nenhuma entrada rastreada e nenhum handle aberto (`lsof` saída1/stdout e stderr vazios). A soma lógica removida não é medida de blocos físicos liberados. Foram usados `Path.unlink()` apenas nesses três alvos e `rmdir()` na pasta tmp já vazia; fonte PDF, arquivos antigos e recursos compartilhados preservados. Conferência posterior: `temporary_files_remaining: []`.

Retidos: mapa, documentos revisados e pareceres/recibos únicos, dentro da origem, sob responsabilidade do coordenador para revisão humana e execução futura. Nenhum ambiente/cache reconstruível foi instalado ou retido por esta rodada.

## Programa estrutural executado

Na raiz original:

```sh
python3 -B - <<'PY'
from pathlib import Path
from urllib.parse import unquote
import json,re,hashlib,subprocess
root=Path("/Users/01bipo/Documents/Projetos/Python/GoblinShift").resolve()
pdf=Path("/Users/01bipo/Documents/Books/Dev/Observability Engineering, Second Edition.pdf")
files=[root/"docs/GoblinShiftReferencias.md",
       root/"docs/superpowers/specs/2026-12-04-observabilidade-base-livro.md",
       root/"docs/superpowers/specs/2026-12-04-observabilidade-design.md",
       *[root/f"docs/superpowers/plans/2026-12-04-observabilidade{s}.md" for s in ("","-collector","-cliente","-ci")]]
errors=[]; manifest=[]; link_count=0
for path in files:
    assert path.resolve().is_relative_to(root)
    raw=path.read_bytes(); body=raw.decode("utf-8"); fenced=False; prose=[]
    for n,line in enumerate(body.splitlines(),1):
        if line.startswith(chr(96)*3): fenced=not fenced
        elif not fenced:prose.append(line)
        if line.rstrip()!=line:errors.append(f"whitespace {path.name}:{n}")
    if fenced or not raw.endswith(b"\n"):errors.append(f"fence/newline {path.name}")
    text=re.sub(chr(96)+"[^"+chr(96)+"]*"+chr(96),"","\n".join(prose))
    for angled,plain in re.findall(r"(?<!!)\[[^\]]*\]\((?:<([^>]+)>|([^\s)]+))\)",text):
        href=angled or plain
        if "://" in href or href.startswith("#"):continue
        link_count+=1; target=unquote(href.split("#",1)[0])
        resolved=Path(target) if target.startswith("/") else path.parent/target
        if not resolved.exists():errors.append(f"link {path.name}:{target}")
    if path.parent.name=="plans":
        for token in ("**Goal:**","**Architecture:**","**Tech Stack:**","**Spec:**","## Global Constraints","## Review Focus","- [ ]"):
            if token not in body:errors.append(f"header {path.name}:{token}")
    manifest.append({"path":str(path.relative_to(root)),"sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw)})
tracked=subprocess.check_output(["git","diff","--name-only","HEAD"],cwd=root,text=True).splitlines()
if tracked!=["docs/GoblinShiftReferencias.md"]:errors.append(f"tracked inesperados:{tracked}")
if hashlib.sha256(pdf.read_bytes()).hexdigest()!="0d75a99c51384f88f4caaa2032e8ffb5cbf955d252e2b5221370c1fa1a066e3e":errors.append("PDF mudou")
print(json.dumps({"manifest":manifest,"local_links_checked":link_count,"source_pdf_unchanged":True,"tracked_changes":tracked,"errors":errors},ensure_ascii=False,indent=2))
raise SystemExit(bool(errors))
PY
```
