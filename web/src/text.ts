import { getEnCatalog, getLocale } from "./i18n/locale";

// Textos fixos da interface, num lugar só (D12: pt-BR em PT_BR_TEXT; EN em src/i18n/en.ts sob demanda).
// Voz (D11): literal em erros, rótulos e botões; uma frase leve sobre as goblins só no vazio, na
// espera e no sucesso, sempre depois da informação.

/** A lista do Histórico que acabou de chegar: quantas linhas, com filtro ou não, e se há mais. */
interface ListedRuns {
  readonly count: number;
  readonly filtered: boolean;
  readonly more: boolean;
}

const PT_BR_DATA = {
  field: {
    errorPrefix: "Erro: ",
  },
  reorder: {
    instructions:
      "Para mudar a ordem, use os botões Mover para cima e Mover para baixo, ou Alt + seta para cima e Alt + seta para baixo com o foco num deles. Também é possível arrastar.",
    moveUp: "Mover para cima",
    moveDown: "Mover para baixo",
    moved: (name: string, position: number, total: number) =>
      `${name} movido para a posição ${String(position)} de ${String(total)}.`,
  },
  errorSummary: {
    title: "Corrija os itens abaixo antes de continuar.",
    item: (label: string, message: string) => `${label}: ${message}`,
  },
  failure: {
    network: "Não foi possível falar com o servidor. Confira a conexão e tente de novo.",
    timeout: "O servidor demorou demais para responder. Tente de novo.",
    unexpected: "O servidor respondeu de um jeito inesperado. Tente de novo em instantes.",
    internal: "Houve um erro na interface. Recarregue a página e tente de novo.",
    requestId: (id: string) => `Código do pedido para suporte: ${id}`,
    // Contato geral dos Termos de Uso (item 1), o mesmo canal que o runbook de abuso responde.
    support: {
      address: "contato@goblinshift.dev",
      link: "Escrever para o suporte por e-mail",
      subject: (id: string) => `Suporte GoblinShift: pedido ${id}`,
      body: (id: string) => `Código do pedido: ${id}`,
    },
    problems: {
      BAD_REQUEST:
        "O pedido foi recusado por estar malformado. Recarregue a página e tente de novo.",
      JSON_INVALID:
        "O pedido foi recusado por estar malformado. Recarregue a página e tente de novo.",
      IDEMPOTENCY_KEY_INVALID: "O pedido foi recusado. Recarregue a página e tente de novo.",
      AUTHENTICATION_REQUIRED: "Sua sessão terminou. Entre de novo para continuar.",
      REAUTH_REQUIRED: "Por segurança, entre de novo para continuar.",
      INSUFFICIENT_SCOPE:
        "A chave usada não tem permissão para esta ação. Crie uma chave com o escopo necessário no Acesso.",
      // Sem "suporte": o envio de arquivos e a lista de exclusões mostram esta frase sem o link.
      FORBIDDEN: "Você não tem permissão para esta ação. Confira se entrou com a conta certa.",
      CSRF_FAILED:
        "A verificação de segurança da sessão falhou. Recarregue a página e tente de novo.",
      TERMS_NOT_ACCEPTED: "Para continuar, aceite a versão atual dos Termos de Uso.",
      NOT_FOUND:
        "Não encontramos este item. Ele pode ter sido removido ou ter expirado. Atualize a página e confira a lista.",
      METHOD_NOT_ALLOWED: "Esta ação não é aceita aqui. Recarregue a página e tente de novo.",
      REQUEST_TIMEOUT: "O envio demorou demais e foi interrompido. Tente de novo.",
      STATE_CONFLICT: "O estado mudou enquanto você agia. Atualize a página e tente de novo.",
      IDEMPOTENCY_IN_PROGRESS:
        "O pedido anterior ainda está sendo processado. Aguarde e tente de novo.",
      ACTIVE_RUN_LIMIT:
        "Você já tem uma execução em andamento. Espere ela terminar para começar outra.",
      GONE: "Isto expirou e não está mais disponível. Comece de novo pela Oficina.",
      PRECONDITION_FAILED: "Isto foi alterado em outro lugar. Atualize a página e tente de novo.",
      BODY_TOO_LARGE:
        "O arquivo ou o pedido passa do tamanho permitido. Confira os limites da receita e envie arquivos menores.",
      // O 415 vem do Content-Type do pedido, nunca do formato do arquivo escolhido.
      UNSUPPORTED_MEDIA_TYPE:
        "O pedido foi enviado num formato que o servidor não aceita. Recarregue a página e tente de novo.",
      VALIDATION_FAILED: "Alguns valores foram recusados. Confira os erros indicados.",
      IDEMPOTENCY_KEY_REUSED:
        "Este envio conflita com um pedido anterior. Recarregue a página e tente de novo.",
      INPUT_NOT_AVAILABLE:
        "Algum arquivo de entrada não está mais disponível. Envie os arquivos de novo.",
      RECIPE_VERSION_RETIRED:
        "Esta versão da receita foi retirada. Recarregue a página para usar a atual.",
      PRECONDITION_REQUIRED: "O pedido foi recusado. Recarregue a página e tente de novo.",
      QUOTA_EXCEEDED: "Você atingiu a cota da conta. Libere espaço ou espere a cota renovar.",
      RATE_LIMITED: "Muitos pedidos em pouco tempo. Aguarde um pouco e tente de novo.",
      INTERNAL_ERROR: "Erro interno no servidor. Tente de novo em instantes.",
      QUEUE_FULL: "A fila de execuções está cheia. Tente de novo mais tarde.",
      SERVICE_UNAVAILABLE: "O serviço está indisponível no momento. Tente de novo mais tarde.",
    },
    retryAfter: (seconds: number) => `Tente de novo em ${String(seconds)} s.`,
    retryAfterMinutes: (minutes: number) =>
      minutes === 1 ? "Tente de novo em 1 minuto." : `Tente de novo em ${String(minutes)} minutos.`,
  },
  locale: "pt-BR",
  i18n: {
    label: "Idioma",
    pt: { short: "PT", name: "Português (Brasil)" },
    en: { short: "EN", name: "English" },
  },
  theme: {
    summary: "Tema",
    legend: "Tema da interface",
    options: { system: "Sistema", light: "Claro", dark: "Escuro" },
  },
  layout: {
    navLabel: "Principal",
    skipToContent: "Pular para o conteúdo",
    brand: "GoblinShift",
    creditsLink: "Créditos",
    footerNavLabel: "Rodapé",
  },
  pwa: {
    installAction: "Instalar app",
    installing: "Instalando…",
    iosDialog: {
      title: "Instalar no iPhone ou iPad",
      lead: "Adicione o GoblinShift à Tela de Início pelo Safari para abrir direto como app.",
      steps: [
        "Toque no botão Compartilhar na barra do Safari.",
        "Escolha Adicionar à Tela de Início.",
        "Toque em Adicionar para abrir o GoblinShift como app.",
      ],
      close: "Entendi",
    },
  },
  pageTitles: {
    acceptTerms: "Aceite dos termos",
  },
  notice: {
    // O tipo escrito acompanha a cor da faixa: o aviso nunca depende só dela (WCAG 1.4.1).
    kinds: {
      incident: "Incidente de segurança",
      shutdown: "Encerramento do serviço",
      "terms-change": "Mudança nos termos",
    },
    regionLabel: (kind: string) => `Aviso: ${kind.toLowerCase()}`,
    // Diz o que fecha: "Fechar" sozinho é ambíguo para quem navega pelos botões (WCAG 2.4.6).
    // Só "Fechar" fica à vista, para não apertar o texto da faixa a 320 px; o complemento vai
    // para o leitor de tela, e o nome "Fechar aviso" contém o rótulo visível (WCAG 2.5.3).
    dismiss: { visible: "Fechar", screenReaderOnly: "aviso" },
  },
  connection: {
    // Texto pendente do OK do dono (#442, plano de front de 28/11).
    offline: "Sem conexão.",
    offlineDetail:
      "A página continua quando a internet voltar. Envios interrompidos podem ser enviados de novo.",
    back: "Conexão de volta.",
  },
  home: {
    title: "Arquivos em lote, limpos pelas goblins da oficina.",
    lead: "Escolha uma receita para começar.",
    recipesHeading: "Receitas",
    trySample: "Testar com um exemplo",
    orChoose: "ou escolha uma receita",
    openWorkbench: "Abrir a Bancada",
    // Completa o nome acessível do link sem repetir o título do cartão na tela.
    openWorkbenchOf: (recipe: string) => `da ${recipe}`,
    tryRecipeSample: "Testar exemplo",
    // Completa o nome acessível do link secundário de exemplo sem repetir o título do cartão na tela.
    tryRecipeSampleOf: (recipe: string) => `de ${recipe}`,
    quickStart: {
      heading: "Como começar em 3 passos",
      dismiss: "Ocultar guia",
      steps: [
        {
          title: "Teste sem enviar nada",
          description:
            "Todas as receitas têm arquivo de exemplo pronto para experimentar em 1 clique.",
        },
        {
          title: "Aplique ajustes prontos v3",
          description:
            "Use ajustes prontos como AVIF 1600, Grade 3x3 WebP ou Podcast MP3 mono sem configurar do zero.",
        },
        {
          title: "Baixe ou reutilize",
          description:
            "Saídas privadas por 24 h, reuso zero-copy entre receitas, CLI gs e webhooks HMAC.",
        },
      ],
    },
    summaries: {
      "csv-janitor":
        "Limpa tabelas CSV: codificação, espaços, duplicatas, colunas, caixa e filtros, sem adivinhar o significado dos dados.",
      "image-forge":
        "Reduz e converte imagens em lote, mantendo a proporção, e gera miniaturas se você quiser.",
      "downloads-detox":
        "Organiza uma pasta bagunçada: tira os repetidos, separa por tipo, inclusive PDF, WebP e GIF, e renomeia em ordem.",
      "pdf-press":
        "Junta, separa ou escolhe páginas de PDFs, com o mapa de cada página, sem abrir o arquivo no navegador.",
      "media-mill":
        "Extrai áudio de vídeos curtos, gera miniaturas ou tira de contato e converte clipes curtos para WebM VP9.",
    },
  },
  share: {
    title: "Arquivos compartilhados",
    loading: "Lendo os arquivos compartilhados.",
    received: (names: readonly string[]) =>
      `${names.length === 1 ? "1 arquivo recebido" : `${String(names.length)} arquivos recebidos`}: ${names.join(", ")}.`,
    chooseRecipe: "Escolha a receita para estes arquivos.",
    recipesLabel: "Receitas para estes arquivos",
    receivedHeading: "Arquivos recebidos",
    receivedHint: "Confira os arquivos que chegaram pelo Compartilhar antes de enviá-los.",
    sendReceived: "Enviar os arquivos recebidos",
    discardReceived: "Descartar",
    expired:
      "Os arquivos compartilhados expiraram ou já foram usados. Escolha os arquivos de novo.",
    unavailable:
      "Os arquivos compartilhados não chegaram: o GoblinShift ainda não estava pronto para recebê-los neste navegador. Escolha uma receita e os arquivos por aqui.",
  },
  notFound: {
    title: "Página não encontrada",
    lead: "O endereço pode estar errado, ou a página saiu do ar.",
    backHome: "Voltar à Oficina",
  },
  // Tela que não abriu (chunk que não carregou ou erro de render): o detalhe fica no console.
  routeFailure: {
    title: "Não foi possível abrir esta tela",
    pageTitle: "Erro ao abrir a tela",
    reload: "Recarregar a página",
    backHome: "Voltar à Oficina",
  },
  // Texto alternativo das goblins (ADR 030): diz quem é e como é; o estado já está no texto ao lado.
  art: {
    castHeading: "O elenco",
    // Palco 3D da abertura (ADR 038): uma goblin por vez, escolhida no seletor.
    stage: {
      label: (name: string) => `${name} em 3D`,
      hint: "Arraste ou use os botões para girar e inclinar. Com o foco aqui, as setas fazem o mesmo; Home volta à pose inicial.",
      castLabel: "Escolha a goblin",
      turnLabel: "Girar e inclinar",
      turnLeft: "Girar para a esquerda",
      turnRight: "Girar para a direita",
      tiltUp: "Inclinar para ver de cima",
      tiltDown: "Inclinar para ver de baixo",
      spin: "Giro automático",
      reset: "Pose inicial",
    },
    goblins: {
      rubia: {
        name: "Rúbia",
        alt: "Rúbia, goblin da oficina, de maria-chiquinhas vermelhas e vestido preto de renda.",
      },
      lua: { name: "Lua", alt: "Lua, goblin de cabelo preto, com um sininho dourado no pescoço." },
      nyx: { name: "Nyx", alt: "Nyx, goblin de cabelo preto com pontas rosa e vestido preto." },
      ferrugem: {
        name: "Ferrugem",
        alt: "Ferrugem, goblin de cabelo laranja volumoso e roupa de couro preto.",
      },
      jade: { name: "Jade", alt: "Jade, goblin de cabelo castanho, blusa mostarda e calça jeans." },
      fagulha: {
        name: "Fagulha",
        alt: "Fagulha, goblin ruiva de cabelo cacheado, com espartilho de couro e luvas pretas.",
      },
    },
  },
  workbench: {
    title: (recipe: string) => `Bancada: ${recipe}`,
    systemPresets: {
      title: "Ajustes prontos",
      hint: "Preenchem o formulário; você pode mudar antes de executar.",
      applied: (name: string) => `Ajuste pronto ${name} aplicado.`,
      names: {
        "podcast-mp3-mono": "Podcast MP3 mono",
        "storyboard-3x3-webp": "Grade 3x3 WebP",
        "clip-webm-720p": "Clipe WebM 720p",
        "audio-lossless-flac": "Áudio FLAC sem perdas",
      },
    },
    olderVersionLoaded: (version: number) =>
      `Vieram da versão ${String(version)} da receita e abriram na versão atual com os mesmos valores.`,
    backHome: "Oficina",
    filesHeading: "Arquivos de entrada",
    chooseFiles: "Escolher arquivos",
    chooseFilesHint:
      "Pode escolher vários de uma vez, soltar aqui ou colar com Ctrl+V (⌘V no Mac).",
    pasted: (count: number) =>
      count === 1 ? "1 arquivo colado." : `${String(count)} arquivos colados.`,
    pasteTooMany: (count: number, max: number) =>
      `Você colou ${String(count)} arquivos; esta receita aceita até ${String(max)} por execução. Nada foi enviado: cole menos arquivos de cada vez.`,
    dropHere: "Solte para adicionar.",
    trySample: "Testar com arquivo de exemplo",
    sampleLoading: "Baixando o exemplo…",
    sampleLoaded: (names: string) => `Exemplo na lista: ${names}.`,
    sampleFailed:
      "Não deu para baixar o arquivo de exemplo. Tente de novo ou escolha os seus arquivos.",
    sampleGuide: {
      withPresets:
        "Arquivo de exemplo carregado. Escolha um ajuste pronto abaixo (opcional) ou ajuste os parâmetros e clique em Executar.",
      withoutPresets:
        "Arquivo de exemplo carregado. Revise os parâmetros abaixo e clique em Executar.",
      dismiss: { visible: "Ocultar", screenReaderOnly: "aviso" },
    },
    chooseFolder: "Escolher pasta",
    folderAdded: (count: number) =>
      count === 1
        ? "1 arquivo da pasta adicionado."
        : `${String(count)} arquivos da pasta adicionados.`,
    folderTooBig: (max: number) =>
      `A pasta tem mais de ${String(max)} arquivos; esta receita aceita até ${String(max)} por execução. Escolha uma pasta menor ou os arquivos um a um.`,
    folderTooManyEntries:
      "A pasta tem pastas e itens demais para ler de uma vez. Escolha uma pasta menor ou os arquivos um a um.",
    pasteCanceled: "Colagem cancelada: a Bancada está ocupada.",
    folderEmpty: "A pasta não tem arquivos para enviar.",
    folderSkipped: (count: number) =>
      `${String(count)} arquivo(s) oculto(s) ou de sistema ficaram de fora.`,
    folderUnreadable: (count: number) =>
      count === 1
        ? "1 item não pôde ser lido e ficou de fora."
        : `${String(count)} itens não puderam ser lidos e ficaram de fora.`,
    filesChosen: (count: number) =>
      count === 0
        ? "Nenhum arquivo escolhido"
        : count === 1
          ? "1 arquivo escolhido"
          : `${String(count)} arquivos escolhidos`,
    orderLabel: "Ordem de processamento",
    noFilesYet: "A bancada está vazia",
    noFilesYetHint:
      "Os arquivos aparecem aqui, na ordem em que serão processados. Escolha os arquivos e use Executar para começar.",
    limitsHint: (maxInputs: number, maxTotal: string | null, maxFile: string | null) =>
      [
        maxTotal === null
          ? `Até ${String(maxInputs)} arquivos por execução.`
          : `Até ${String(maxInputs)} arquivos por execução, somando no máximo ${maxTotal}.`,
        maxFile === null ? null : `Cada arquivo com até ${maxFile}.`,
      ]
        .filter((sentence) => sentence !== null)
        .join(" "),
    parametersHeading: "Parâmetros",
    run: "Executar",
    creatingRun: "Criando a execução.",
    loadingCatalog: "Carregando a receita.",
    recipeUnavailable:
      "Esta receita não está disponível no momento. Recarregue a página ou tente mais tarde.",
    uploadBoundDropped: "As páginas escolhidas dependem dos arquivos enviados; escolha-as de novo.",
    upload: {
      waiting: "Na fila de envio",
      sending: (percent: number) => `Enviando: ${String(percent)}%`,
      progressLabel: (name: string) => `Envio de ${name}`,
      confirming: "Confirmando o recebimento",
      ready: "Enviado",
      canceled: "Cancelado",
      retry: "Enviar de novo",
      remove: "Remover",
      announceReady: (name: string) => `${name} enviado.`,
      announceFailed: (name: string) => `Falha ao enviar ${name}.`,
      // `errors[].code` do 422 do envio do conteúdo; o front não conhece o teto comum em bytes.
      contentErrors: {
        // Formatos que `processing/media_mill/signature.py` reconhece; MKV (DocType `matroska`) não.
        signature_mismatch: "Arquivos grandes só são aceitos se forem vídeo MP4, MOV ou WebM.",
        size_mismatch: "O arquivo chegou com tamanho diferente do esperado. Envie de novo.",
      },
    },
    removal: {
      titleOne: (name: string) => `Remover ${name}?`,
      bodyOne:
        "O arquivo sai do lote e é excluído do servidor. Para usá-lo de novo, escolha-o outra vez.",
      titleAll: (count: number) => `Remover os ${String(count)} arquivos?`,
      bodyAll:
        "Todos os arquivos saem do lote e são excluídos do servidor. Para usá-los de novo, escolha-os outra vez.",
      confirm: "Remover",
      confirmAll: "Remover todos",
      cancel: "Cancelar",
      removeAll: "Remover todos",
      deletionFailedOne: (name: string) => `Não foi possível excluir ${name} do servidor.`,
      deletionFailedMany: (count: number) =>
        `Não foi possível excluir ${String(count)} arquivos do servidor.`,
      deletionFailedHintOne:
        "O arquivo já saiu do lote e não entra na execução. Sem a exclusão, o servidor o apaga sozinho em até 24 horas.",
      deletionFailedHintMany:
        "Os arquivos já saíram do lote e não entram na execução. Sem a exclusão, o servidor os apaga sozinho em até 24 horas.",
      retryDeletion: "Tentar excluir de novo",
    },
    serverFieldErrors: {
      missing: "Campo obrigatório.",
      string_too_short: "Preencha este campo.",
      too_short: "Informe pelo menos um item.",
      too_long: "Há itens demais neste campo.",
      string_too_long: "O texto passa do tamanho permitido.",
      greater_than_equal: "O valor fica abaixo do mínimo permitido.",
      less_than_equal: "O valor passa do máximo permitido.",
      int_type: "Informe um número inteiro.",
      bool_type: "Escolha sim ou não.",
      string_pattern_mismatch: "O valor não está no formato pedido.",
      enum: "Escolha uma das opções.",
      literal_error: "Escolha uma das opções.",
      extra_forbidden: "Este campo não é aceito.",
      fallback: "O servidor recusou este valor. Confira o formato pedido na descrição do campo.",
    },
    errors: {
      noFiles: "Escolha pelo menos um arquivo.",
      uploading: "Espere o envio dos arquivos terminar.",
      failedFiles: "Remova ou envie de novo os arquivos que falharam.",
      tooManyFiles: (max: number) => `Use no máximo ${String(max)} arquivos.`,
      tooManyBytes: (total: string, max: string) =>
        `Os arquivos somam ${total}; o máximo por execução é ${max}.`,
      fileTooLarge: (name: string, size: string, max: string) =>
        `${name} tem ${size}; o máximo por arquivo nesta receita é ${max}.`,
    },
    waitingConnection: "Esperando a conexão. A execução começa quando a internet voltar.",
    draftRestored: "Seus ajustes voltaram. Os arquivos precisam ser enviados de novo.",
  },
  run: {
    title: "Execução",
    loading: "Carregando a execução.",
    // A tela da execução não tem lista, e atualizar traz o mesmo 404: o caminho é o Histórico.
    notFound:
      "Não encontramos esta execução. Ela pode ter sido removida ou ter expirado. Procure as suas execuções no Histórico.",
    recipe: "Receita",
    status: "Estado",
    phase: "Fase",
    attempt: "Tentativa",
    progress: "Arquivos processados",
    progressValue: (processed: number, total: number) => `${String(processed)} de ${String(total)}`,
    queueAhead: "Execuções à frente na fila",
    stepsLabel: "Etapas da execução",
    // Rótulos curtos das etapas; a frase da fase atual aparece grande, acima delas.
    steps: {
      inspecting: "Inspecionar",
      processing: "Processar",
      packaging: "Empacotar",
      finalizing: "Finalizar",
    },
    stepDone: "(concluída)",
    failureReason: "Motivo",
    newRun: "Nova execução nesta receita",
    items: {
      heading: "Arquivos da execução",
      listLabel: "Arquivos, na ordem de entrada",
      entry: (position: number) => `Arquivo ${String(position)}`,
      summary: (parts: {
        inputs: string;
        ok: string;
        rejected: string;
        duplicates: string;
        outputs: string;
      }) =>
        `${parts.inputs}: ${parts.ok}, ${parts.rejected}, ${parts.duplicates}. ${parts.outputs}.`,
      nouns: {
        inputs: ["arquivo", "arquivos"],
        ok: ["processado", "processados"],
        rejected: ["rejeitado", "rejeitados"],
        duplicates: ["repetido", "repetidos"],
        outputs: ["arquivo gerado", "arquivos gerados"],
      },
      statuses: {
        pending: "Aguardando",
        ok: "Processado",
        rejected: "Rejeitado",
        duplicate: "Repetido",
      },
      okWithWarnings: "Processado com aviso",
      unknownStatus: "Estado desconhecido",
      unknownRejection: (code: string) => `Motivo desconhecido (${code}).`,
      unknownWarning: (code: string) => `Aviso desconhecido (${code}).`,
      rejections: {
        UNSUPPORTED_FORMAT: "O formato do arquivo não é aceito por esta receita.",
        UNSUPPORTED_BIT_DEPTH: "A profundidade de cor da imagem não é aceita.",
        UNSUPPORTED_COLOR_PROFILE:
          "O perfil de cor da imagem não é aceito; só sRGB e Display P3. Exporte a imagem em sRGB e envie outra vez.",
        IMAGE_TOO_LARGE: "A imagem passa de 24 megapixels ou de 8192 px num dos lados.",
        CSV_STRUCTURE_INVALID:
          "A estrutura do CSV é inválida (aspas, colunas ou codificação). Salve o CSV de novo em UTF-8 e envie outra vez.",
        FIELD_LIMIT_EXCEEDED:
          "A tabela passa do limite de registros, de colunas ou do tamanho de um campo.",
        MEDIA_TOO_LARGE:
          "O vídeo passa de 300 s, de 1920 × 1080 ou de 60 fps, tem áudio mais longo que o vídeo, gera arquivo grande demais ou demorou demais para processar.",
        AUDIO_LIMIT_EXCEEDED: "A faixa de áudio passa de 48 kHz ou de 2 canais.",
        AUDIO_STREAM_NOT_FOUND: "O vídeo não tem a faixa de áudio pedida.",
        TRIM_OUT_OF_RANGE: "O início do trecho fica depois do fim do vídeo.",
        VIDEO_TRANSCODE_TOO_LONG:
          "O trecho do vídeo passa de 60 s após o recorte, o teto da conversão para WebM VP9. Recorte para até 60 s e tente de novo.",
      },
      warnings: {
        CSV_ALL_RECORDS_FILTERED: "Os filtros tiraram todos os registros desta tabela.",
        CSV_FORMULA_CELLS:
          "Há células que parecem fórmulas de planilha. Abra a saída com cuidado, ou use a opção de prefixar.",
        CSV_FORMULA_HEADER: "O cabeçalho tem nomes que parecem fórmulas de planilha.",
        INPUT_NOT_SELECTED: "Nenhuma página deste PDF foi escolhida; ele não entrou no resultado.",
        THUMBNAIL_BEFORE_TARGET:
          "Não havia quadro no ponto pedido do vídeo; a miniatura usa o último quadro anterior.",
        IMAGE_TARGET_SIZE_UNMET:
          "O tamanho-alvo pedido não pôde ser atingido nem na qualidade mínima; o menor arquivo encontrado foi gravado.",
        CSV_SHORT_ROWS_FILLED:
          "Havia linhas com menos colunas que o cabeçalho; os campos faltantes foram preenchidos como vazios.",
        DETOX_EMPTY_FILE: "O arquivo de texto estava vazio (0 bytes) e foi mantido assim.",
      },
      formulaCells: {
        columnsLabel: "Células que parecem fórmulas, por coluna",
        cellsOf: (cells: string) => `: ${cells}`,
        unnamedColumn: "coluna sem nome",
        cells: ["célula", "células"],
        more: (columns: string) => `e mais ${columns}.`,
        columns: ["coluna", "colunas"],
        minusNote:
          "Valores que começam com “-”, como números negativos, também entram nesta conta; muitos são falsos positivos.",
      },
      notices: {
        IMAGE_P3_CONVERTED: "A imagem estava em Display P3 e foi convertida para sRGB.",
        AUDIO_RESAMPLED: "O áudio foi reamostrado para 48 kHz, a taxa que o formato pede.",
        MEDIA_TRIM_CLAMPED: "O fim do trecho passava do fim do vídeo e foi ajustado.",
        MEDIA_AUDIO_ALREADY_MONO:
          "O áudio de origem já era mono (1 canal) e foi mantido em 1 canal sem duplicar.",
      },
      unknownNotice: (code: string) => `Nota desconhecida (${code}).`,
      duplicateOf: (position: number) =>
        `Igual ao arquivo ${String(position)}; não gerou outra saída.`,
      comparison: {
        label: "Antes e depois",
        to: "para",
        dimensions: "Dimensões",
        format: "Formato",
        size: "Tamanho",
        pdfSize: "Tamanho, sem e com compressão",
        records: "Registros",
        pages: "Páginas",
        audio: "Áudio",
        formats: { jpeg: "JPEG", png: "PNG", mpo: "MPO", webp: "WebP", gif: "GIF", avif: "AVIF" },
        codecs: {
          aac: "AAC",
          pcm_s16le: "PCM 16 bits",
          pcm_s16be: "PCM 16 bits",
          pcm_s24le: "PCM 24 bits",
          pcm_s24be: "PCM 24 bits",
          opus: "Opus",
          vorbis: "Vorbis",
          wav: "WAV",
          flac: "FLAC",
          mp3: "MP3",
        },
        sizeSmaller: (percent: string) => `${percent}% menor`,
        sizeLarger: (percent: string) => `${percent}% maior`,
      },
      // Singular e plural, como em `nouns`.
      counts: {
        records_read: ["registro lido", "registros lidos"],
        filtered_out: ["filtrado", "filtrados"],
        duplicates_removed: ["duplicata removida", "duplicatas removidas"],
        written: ["gravado", "gravados"],
        blank_lines_ignored: ["linha vazia ignorada", "linhas vazias ignoradas"],
      },
    },
    cancel: {
      open: "Cancelar execução",
      title: "Cancelar esta execução?",
      body: "A execução para e não publica resultados. Os arquivos enviados continuam na sua conta até expirarem.",
      confirm: "Cancelar execução",
      canceling: "Cancelando…",
      keepGoing: "Continuar a execução",
      requested:
        "Cancelamento pedido. A execução para assim que o trabalho em curso for interrompido.",
      canceled: "Execução cancelada.",
      alreadyFinished: "A execução já tinha terminado; não havia o que cancelar.",
    },
    backToWorkbench: (recipe: string) => `Bancada da ${recipe}`,
    // Aviso de término com a aba escondida (D3); a cancelada não avisa: foi a pessoa que cancelou.
    completion: {
      title: {
        succeeded: "✓ Concluída",
        succeeded_with_warnings: "! Concluída com avisos",
        failed: "✕ Falhou",
      },
      toggleOff: "Avisar quando terminar",
      toggleOn: "Aviso ligado",
      blocked:
        "O navegador bloqueou os avisos deste site. O título da aba ainda muda quando a execução terminar.",
      // Aparece na tela bloqueada: o corpo nunca leva nome de arquivo.
      notification: {
        title: {
          succeeded: "Execução concluída",
          succeeded_with_warnings: "Execução concluída com avisos",
          failed: "Execução falhou",
        },
        body: (recipe: string, count: number) =>
          `${recipe} · ${String(count)} ${count === 1 ? "arquivo" : "arquivos"}`,
      },
    },
    flavor: {
      queued: "As goblins pegam este lote assim que uma bancada vagar.",
      succeeded: "Pronto! As goblins terminaram o lote.",
    },
    statuses: {
      queued: "Na fila",
      running: "Em andamento",
      stopping: "Cancelando",
      succeeded: "Concluída",
      succeeded_with_warnings: "Concluída com avisos",
      canceled: "Cancelada",
      failed: "Falhou",
    },
    phases: {
      inspecting: "Inspecionando as entradas",
      processing: "Processando os arquivos",
      packaging: "Empacotando os resultados",
      finalizing: "Finalizando",
      retry_wait: "Aguardando nova tentativa",
    },
    // Frases da região viva da Execução: só quando status ou fase mudam.
    announce: {
      statuses: {
        queued: "Execução na fila.",
        running: "Execução em andamento.",
        stopping: "Cancelando a execução.",
        succeeded: "Execução concluída.",
        succeeded_with_warnings: "Execução concluída com avisos.",
        canceled: "Execução cancelada.",
        failed: "A execução falhou.",
      },
      phases: {
        inspecting: "Inspecionando as entradas.",
        processing: "Processando os arquivos.",
        packaging: "Empacotando os resultados.",
        finalizing: "Finalizando.",
        retry_wait: "Aguardando uma nova tentativa.",
      },
    },
    results: {
      heading: "Resultados",
      loading: "Carregando os resultados.",
      download: (fileName: string) => `Baixar ${fileName}`,
      // O motivo é o texto do catálogo (`failure.problems`), que sozinho não diz que foi o download.
      downloadFailed: (reason: string) => `Não foi possível baixar o arquivo. ${reason}`,
      otherFiles: "Arquivos avulsos",
      roles: {
        output: "arquivo processado",
        report: "relatório",
        manifest: "manifesto",
        package: "pacote com todos os arquivos",
        preview: "pré-visualização",
        source_preview: "pré-visualização da entrada",
      },
      empty: "Nenhum arquivo para baixar",
      emptyHint: "Esta execução não publicou arquivos, ou eles já expiraram.",
      preview: {
        imageAlt: (fileName: string) => `Pré-visualização de ${fileName}`,
        loading: "Carregando a pré-visualização.",
        failed: "Não foi possível carregar a pré-visualização.",
        gone: "A pré-visualização expirou ou foi excluída.",
        unavailable: {
          expired: "Pré-visualização indisponível: o arquivo expirou.",
          deleted: "Pré-visualização indisponível: o arquivo foi excluído.",
          missing: "Pré-visualização indisponível: o arquivo se perdeu.",
        },
        tableCaption: (fileName: string, rows: number) =>
          `Amostra de ${fileName}: ${rows === 1 ? "1 registro" : `${String(rows)} registros`}`,
        // Nome em branco no cabeçalho; `position` começa em 1 (D7 do plano contrato-e-front).
        // `copy` acima de 1 desfaz a colisão com um cabeçalho real de mesmo texto.
        unnamedColumn: (position: number, copy: number) =>
          copy === 1
            ? `Coluna ${String(position)}`
            : `Coluna ${String(position)} (${String(copy)})`,
        pagesCaption: (fileName: string, pages: number) =>
          `Páginas de ${fileName}: ${pages === 1 ? "1 página" : `${String(pages)} páginas`}`,
        page: (pageNumber: number, inputPosition: number) =>
          `Página ${String(pageNumber)} do arquivo ${String(inputPosition + 1)}`,
        compare: {
          modeLabel: "Modo de comparação",
          modes: {
            split: "Divisória",
            sideBySide: "Lado a lado",
          },
          beforeBadge: "Antes",
          afterBadge: "Depois",
          beforeAlt: (fileName: string) => `Original de ${fileName}`,
          afterAlt: (fileName: string) => `Processado de ${fileName}`,
          sliderLabel: (fileName: string) => `Divisória entre antes e depois de ${fileName}`,
          sliderValueText: (percent: number) => `${String(percent)}% antes`,
          comparisonLabel: (fileName: string) => `Comparação antes e depois de ${fileName}`,
        },
      },
      reuse: {
        trigger: "Usar em outra receita…",
        menuLabel: (fileName: string) => `Escolher receita para reutilizar ${fileName}`,
        loading: "Preparando arquivo para reuso…",
        uploadPreload: {
          loading: "Carregando arquivo reutilizado.",
          unavailable:
            "Este arquivo reutilizado não está mais disponível ou já expirou. Escolha outro arquivo na Bancada.",
          notReady:
            "Este arquivo ainda não terminou de ser preparado. Tente novamente em instantes.",
          notice: (fileName: string) => `Arquivo pronto para uso: ${fileName}.`,
        },
      },
      deletedTitle: "Resultados excluídos",
      deletedHint:
        "Os arquivos gerados por esta execução foram excluídos. Os que você enviou não mudam.",
      missingTitle: "Resultados perdidos",
      missingHint:
        "Os arquivos gerados por esta execução se perderam e não podem mais ser baixados. Os que você enviou não mudam.",
      expiredTitle: "Resultados expirados",
      expiredHint: "O prazo para baixar os resultados desta execução acabou.",
      expiredOn: (date: string) => `Os resultados expiraram em ${date}.`,
      unavailableTitle: "Resultados indisponíveis",
      unavailableHint:
        "Os arquivos gerados por esta execução não estão mais disponíveis para baixar. Os que você enviou não mudam.",
      fileExpired: "expirou",
      fileExpiredOn: (date: string) => `expirou em ${date}`,
      fileDeleted: "excluído",
      fileMissing: "perdido",
      fileUnavailable: "indisponível",
      remove: "Apagar agora",
      removeTitle: "Excluir os resultados desta execução?",
      removeBody:
        "Os arquivos gerados deixam de poder ser baixados na hora. Os arquivos que você enviou não são apagados. Não dá para desfazer.",
      removeConfirm: "Excluir resultados",
      removeCancel: "Cancelar",
      removing: "Excluindo resultados…",
      removed: "Resultados excluídos.",
      removeRunGone: "Esta execução não existe mais; a tela foi atualizada.",
      removeNotFinished:
        "A execução ainda não terminou; os resultados só podem ser excluídos depois.",
    },
  },
  recipeFields: {
    invalidOption: "Escolha uma das opções.",
  },
  csvJanitor: {
    title: "CSV Janitor",
    inputDelimiter: "Delimitador dos arquivos de entrada",
    outputDelimiter: "Delimitador dos arquivos de saída",
    delimiters: { ",": "Vírgula (,)", ";": "Ponto e vírgula (;)", "\t": "Tabulação" },
    inputEncoding: "Codificação dos arquivos de entrada",
    inputEncodings: {
      "utf-8": "UTF-8 (padrão)",
      "windows-1252": "Windows-1252 (Excel no Windows)",
      "latin-1": "Latin-1 (ISO-8859-1)",
    },
    inputEncodingHint:
      "Escolha a codificação em que o arquivo foi salvo; nada é adivinhado. Se os acentos saírem trocados, tente outra.",
    outputBom: "Marcar a saída como UTF-8 para o Excel (BOM)",
    outputBomHint:
      "O Excel abre os acentos corretamente. Outros programas podem mostrar um caractere a mais no início.",
    columnListHint: "Uma coluna por linha, com o nome exato do cabeçalho.",
    trimColumns: "Colunas sem espaços nas pontas",
    trimColumnsHint: "Remove espaços do início e do fim dos valores; os espaços internos ficam.",
    collapseColumns: "Colunas com espaços internos juntados",
    collapseColumnsHint:
      "Troca sequências de espaços e tabulações dentro do valor por um espaço só; quebras de linha ficam.",
    deduplicateBy: "Remover duplicatas pelas colunas",
    deduplicateByHint: "Mantém a primeira ocorrência. Deixe vazio para não remover.",
    deduplicateNormalized: "Comparar duplicatas ignorando maiúsculas e espaços nas pontas",
    deduplicateNormalizedHint: "Trata “ Ana ” e “ana” como iguais ao remover duplicatas.",
    deduplicateNormalizedDisabledHint:
      "Informe ao menos uma coluna em Remover duplicatas pelas colunas para usar esta opção.",
    dropEmptyColumns: "Remover colunas inteiramente vazias",
    dropEmptyColumnsHint: "Exclui colunas em que todas as linhas ficaram vazias após os filtros.",
    fillShortRows: "Preencher linhas com menos colunas que o cabeçalho",
    fillShortRowsHint:
      "Completa células faltantes com vazio em vez de rejeitar a tabela (linhas maiores continuam recusadas).",
    outputColumns: "Colunas finais, na ordem",
    outputColumnsHint: "Deixe vazio para manter todas as colunas na ordem original.",
    formulaGuard: "Células que parecem fórmulas de planilha",
    formulaGuards: {
      none: "Manter o texto e só avisar",
      tab_prefix: "Prefixar com tabulação (recomendação da OWASP)",
    },
    caseRules: "Regras de caixa",
    caseRulesHint: "Converte os valores de uma coluna para minúsculas ou maiúsculas.",
    caseModes: { lower: "Minúsculas", upper: "Maiúsculas" },
    addCaseRule: "Adicionar regra de caixa",
    filters: "Filtros",
    filtersHint: "Mantém só os registros que atendem a todos os filtros, comparando como texto.",
    filterOps: {
      eq: "é igual a",
      ne: "é diferente de",
      contains: "contém",
      is_empty: "está vazio",
    },
    addFilter: "Adicionar filtro",
    sortBy: "Ordenar linhas por",
    sortByHint: (max: number) =>
      `Até ${String(max)} colunas, em ordem de prioridade. Colunas vazias vão para o fim.`,
    sortDirections: {
      asc: "Crescente (A–Z / menor–maior)",
      desc: "Decrescente (Z–A / maior–menor)",
    },
    addSortKey: "Adicionar ordenação",
    sortDirection: (row: number) => `Ordem (linha ${String(row)})`,
    sortNumeric: (row: number) => `Ordenar como número (linha ${String(row)})`,
    renameColumns: "Renomear colunas",
    renameColumnsHint: (max: number) =>
      `Troca o nome de até ${String(max)} colunas no cabeçalho final, sem repetir nomes.`,
    addRenameColumn: "Adicionar renomeação",
    renameFrom: (row: number) => `Nome atual (linha ${String(row)})`,
    renameTo: (row: number) => `Novo nome (linha ${String(row)})`,
    column: (row: number) => `Coluna (linha ${String(row)})`,
    mode: (row: number) => `Modo (linha ${String(row)})`,
    op: (row: number) => `Condição (linha ${String(row)})`,
    value: (row: number) => `Valor (linha ${String(row)})`,
    removeRow: (row: number) => `Remover linha ${String(row)}`,
    inRow: (list: string, field: string) => `${list}, ${field.toLocaleLowerCase(TEXT.locale)}`,
    errors: {
      columnRequired: "Informe a coluna.",
      newColumnRequired: "Informe o novo nome da coluna.",
      tooManyColumns: (max: number) => `Informe no máximo ${String(max)} colunas.`,
      tooManyRows: (max: number) => `Use no máximo ${String(max)} linhas.`,
      duplicateSortColumn: "Esta coluna já está na lista de ordenação.",
      duplicateRenameSource: "Esta coluna de origem já foi renomeada.",
      duplicateRenameTarget: "Já existe outra coluna com este novo nome.",
      renameOutputCollision: "A renomeação gera nomes repetidos nas colunas finais.",
    },
  },
  imageForge: {
    title: "Image Forge",
    maxWidth: "Largura máxima, em pixels",
    maxHeight: "Altura máxima, em pixels",
    sideHint: (min: number, max: number) =>
      `De ${String(min)} a ${String(max)}. A imagem nunca é ampliada.`,
    outputFormat: "Formato de saída",
    outputFormats: {
      preserve: "Manter o formato (PNG e GIF saem PNG; JPEG sai JPEG; WebP sai WebP)",
      jpeg: "JPEG",
      png: "PNG",
      webp: "WebP",
      avif: "AVIF",
    },
    fit: "Ajuste",
    fitModes: {
      contain: "Caber na caixa (mantém a proporção)",
      cover: "Preencher e cortar o centro",
      pad: "Caixa exata com margem",
      scale: "Escala em porcentagem",
    },
    fitHints: {
      cover: "Corta o que sobra nas bordas para preencher a caixa; nunca amplia.",
      pad: "A margem fica transparente em PNG, WebP e AVIF, e na cor de fundo em JPEG.",
    },
    scalePercent: "Escala, em %",
    scaleHint: (min: number, max: number) => `De ${String(min)} a ${String(max)}.`,
    webpQuality: "Qualidade do WebP",
    webpQualityHint: (min: number, max: number) => `De ${String(min)} a ${String(max)}.`,
    webpLossless: "WebP sem perdas",
    avifQuality: "Qualidade do AVIF",
    avifQualityHint: (min: number, max: number) => `De ${String(min)} a ${String(max)}.`,
    pngOptimize: "Otimizar compressão do PNG",
    pngOptimizeHint: "Reduz o tamanho do PNG sem perda de qualidade.",
    pngQuantizeColors: "Reduzir cores do PNG (quantização)",
    pngQuantizeColorsHint: (min: number, max: number) =>
      `Opcional, de ${String(min)} a ${String(max)} cores. Deixe vazio para manter todas as cores.`,
    targetMaxBytes: "Tamanho máximo por imagem, em bytes",
    targetMaxBytesHint: (min: string, max: string) =>
      `Opcional, de ${min} a ${max}. Deixe vazio para usar só a qualidade.`,
    // Motivo de cada controle desabilitado (D4); o campo mostra o valor que vai no envio.
    disabledHints: {
      box: "Escolha outro ajuste para usar este campo.",
      mode: (mode: string) => `Escolha ${mode} para usar este campo.`,
      webpOnly: "Vale só com saída WebP ou Manter.",
      avifOnly: "Vale só com saída AVIF ou Manter.",
      pngOnly: "Vale só com saída PNG ou Manter.",
      targetLossyOnly: "Vale só com saída JPEG, WebP ou AVIF.",
      lossless: "Desmarque WebP sem perdas para usar este campo.",
    },
    jpegQuality: "Qualidade do JPEG",
    jpegQualityHint: (min: number, max: number) =>
      `De ${String(min)} a ${String(max)}. Vale só para as saídas em JPEG.`,
    jpegBackground: "Cor de fundo da transparência no JPEG",
    jpegBackgroundHint: "No formato #RRGGBB, como #FFFFFF para branco.",
    makeThumbnails: "Gerar miniaturas",
    makeThumbnailsHint: (box: number) => `Uma miniatura de até ${String(box)} pixels por imagem.`,
    errors: {
      integerBetween: (min: number, max: number) =>
        `Informe um número inteiro de ${String(min)} a ${String(max)}.`,
      hexColor: "Use o formato #RRGGBB, como #FFFFFF.",
    },
  },
  downloadsDetox: {
    title: "Downloads Detox",
    deduplicate: "Remover arquivos repetidos",
    deduplicateHint: "Arquivos com o mesmo conteúdo ficam uma vez só, na primeira ocorrência.",
    groupBy: "Organização em pastas",
    groupByOptions: {
      kind: "Separar por tipo (imagens, documentos, tabelas, textos e arquivos compactados)",
      none: "Tudo numa pasta só",
    },
    acceptedHint: "Aceita JPEG, PNG, WebP, GIF, PDF, CSV, TXT e ZIP, reconhecidos pelo conteúdo.",
    nameMode: "Nomes dos arquivos",
    nameModes: {
      preserve: "Manter os nomes originais",
      indexed: "Numerar na ordem de entrada",
    },
    nameCase: "Padronização dos nomes",
    nameCases: {
      preserve: "Manter maiúsculas, minúsculas e espaços",
      slug: "Minúsculas com hífens (slug)",
    },
    nameCaseHint: "No modo slug, nomes como “Relatório Final” viram “relatorio-final”.",
    nameTemplate: "Modelo de nome personalizado",
    nameTemplateHint: (max: number) =>
      `Opcional, até ${String(max)} caracteres. Placeholders aceitos: {index}, {name} e {kind}. Deixe vazio para usar o padrão.`,
    nameTemplateDisabledHint:
      "Disponível apenas quando Nomes dos arquivos está em Manter os nomes originais.",
    namePrefix: "Prefixo da numeração",
    namePrefixHint: (max: number) =>
      `Até ${String(max)} caracteres. Com o prefixo arquivo, os nomes ficam arquivo-001, arquivo-002 e assim por diante.`,
    errors: {
      prefixRequired: "Informe o prefixo.",
      prefixTooLong: (max: number) => `Use no máximo ${String(max)} caracteres.`,
      prefixSeparator: "O prefixo não pode ter / nem \\.",
      prefixInvisible: "O prefixo não pode ter caracteres invisíveis ou de controle.",
      prefixDot: "O prefixo não pode começar com ponto.",
      templateTooLong: (max: number) => `Use no máximo ${String(max)} caracteres no modelo.`,
      templateSeparator: "O modelo não pode ter / nem \\.",
      templateParentRef: "O modelo não pode conter “..”.",
      templateInvisible: "O modelo não pode ter caracteres invisíveis ou de controle.",
      templateDot: "O modelo não pode começar com ponto.",
      templateUnknownPlaceholder: "Use apenas os placeholders {index}, {name} e {kind}.",
      templateInvalidBraces: "Feche todas as chaves no modelo de nome.",
    },
  },
  pdfPress: {
    title: "PDF Press",
    operation: "O que fazer com os PDFs",
    operations: {
      merge: "Juntar todos num PDF só, na ordem da lista",
      split: "Separar cada PDF em partes",
      select: "Montar um PDF com as páginas escolhidas",
    },
    mergeHint:
      "A ordem dos arquivos na lista é a ordem no PDF final. Use os botões Mover para cima e Mover para baixo para mudar.",
    splitMode: "Como separar as páginas",
    splitModes: {
      pages: "Por quantidade fixa de páginas",
      ranges: "Por intervalos livres de páginas",
    },
    pagesPerDocument: "Páginas por parte",
    pagesPerDocumentHint: (max: number) =>
      `De 1 a ${String(max)}. Com 1, cada página vira um PDF; com 3, as partes têm 3 páginas, e a última pode ter menos.`,
    splitRanges: "Intervalos de páginas",
    splitRangesHint: (max: number) =>
      `Como 1-3, 5, 8- (do 8 até o fim). Cada intervalo gera um PDF por arquivo enviado, até ${String(max)} intervalos.`,
    rotation: "Girar as páginas",
    rotations: {
      0: "Não girar",
      90: "90° no sentido horário",
      180: "180°",
      270: "90° no sentido anti-horário (270°)",
    },
    compression: "Compressão",
    compressions: {
      none: "Sem compressão",
      lossless:
        "Sem perdas: reorganiza o arquivo e recomprime o que der, sem mexer na qualidade das imagens",
    },
    stripMetadata: "Remover autor e datas das anotações",
    stripMetadataHint:
      "Título, autor e programa do documento original nunca passam para o PDF gerado.",
    select: "Páginas escolhidas",
    selectHint: (max: number) =>
      `Cada cartão escolhe páginas de um PDF, na ordem da lista. As mesmas páginas podem aparecer mais de uma vez. Até ${String(max)} páginas.`,
    selectWaitingFiles: "Envie os PDFs primeiro: cada cartão escolhe páginas de um deles.",
    selectOrder: "Ordem dos itens",
    addCard: "Adicionar item",
    cardName: (position: number) => `item ${String(position)} da seleção`,
    cardTitle: (position: number) => `${String(position)}.`,
    cardFile: (position: number) => `PDF do item ${String(position)}`,
    cardPages: (position: number) => `Páginas do item ${String(position)}`,
    cardPagesHint: "Como 1-3, 7, 10- (do 10 até o fim)",
    cardRotation: (position: number) => `Girar as páginas do item ${String(position)}`,
    noFileChosen: "Escolha um PDF",
    removeCard: (position: number) => `Remover o item ${String(position)}`,
    preview: {
      heading: "Mapa de páginas previsto",
      empty: "O mapa aparece quando houver PDFs enviados ou páginas escolhidas.",
      allPages: (name: string) => `${name}, todas as páginas`,
      // Singular e plural, como em `nouns`.
      pages: ["página", "páginas"],
      groups: (size: string, pages: string) => `partes de ${size} ${pages}, na ordem`,
      page: (name: string, page: string) => `${name}, página ${page}`,
      range: (name: string, first: number, last: number) =>
        `${name}, páginas ${String(first)} a ${String(last)}`,
      toEnd: (name: string, first: number) => `${name}, da página ${String(first)} até o fim`,
      // Uma página (prévia do resultado ou página avulsa) e várias ou todas (intervalos, merge, split).
      rotated: (angle: number) => (angle === 0 ? "" : `, girada ${String(angle)}°`),
      rotatedMany: (angle: number) => (angle === 0 ? "" : `, giradas ${String(angle)}°`),
      noFile: "PDF não escolhido",
    },
    errors: {
      integerBetween: (min: number, max: number) =>
        `Informe um número inteiro de ${String(min)} a ${String(max)}.`,
      chooseFile: "Escolha um dos PDFs enviados.",
      noPages: "Adicione ao menos uma página.",
      tooManyPages: (max: number) => `Escolha no máximo ${String(max)} páginas.`,
      tooManyRanges: (max: number) => `Use no máximo ${String(max)} intervalos.`,
    },
    ranges: {
      empty: "Informe as páginas, como 1-3, 7, 10-.",
      invalidPart: (part: string) =>
        `“${part}” não é uma página nem um intervalo. Use 7, 1-3 ou 10-.`,
      emptyPart: "Há uma vírgula sem página depois dela.",
      startsAtOne: "As páginas começam em 1.",
      beyondLimit: (page: number, max: number) =>
        `A página ${String(page)} passa do limite de ${String(max)}.`,
      reversed: (part: string) => `No intervalo ${part}, o fim vem antes do início.`,
    },
  },
  mediaMill: {
    title: "Media Mill",
    sections: {
      audio: "Áudio",
      thumbnails: "Miniaturas",
      video: "Vídeo WebM (VP9)",
      trim: "Recorte de trecho",
    },
    extractAudio: "Extrair o áudio",
    extractAudioHint: (maxRateKhz: string, maxChannels: number) =>
      `Uma faixa de áudio por vídeo, sem misturar canais por padrão. Vídeo com áudio acima de ${maxRateKhz} kHz ou de ${String(maxChannels)} canais é recusado.`,
    audioFormat: "Formato do áudio",
    // Só para WAV e FLAC (D9).
    audioFormatHint:
      "Os dois saem com amostras de 16 bits, uma conversão declarada: o FLAC não recupera qualidade que o vídeo já perdeu.",
    lossyFormatHint:
      "Com perda: o arquivo fica menor, mas o som perde um pouco de qualidade. Áudio fora de 44,1 e 48 kHz sai em 48 kHz.",
    opusHint: "O Opus sai sempre em 48 kHz.",
    audioFormats: {
      wav: "WAV (PCM, sem compressão)",
      flac: "FLAC (compressão sem perdas)",
      mp3: "MP3 (com perda, toca em qualquer lugar)",
      aac: "AAC em M4A (com perda, padrão de celulares)",
      opus: "Opus (com perda, menor tamanho; sai em 48 kHz)",
    },
    audioDisabledHint: "Marque Extrair o áudio para escolher o formato e a faixa.",
    audioControlDisabledHint: "Marque Extrair o áudio para ajustar esta opção.",
    audioBitrate: "Qualidade do áudio, em kbps",
    audioBitrateLosslessHint: "Só vale para MP3, AAC e Opus.",
    audioBitrateDisabledHint: "Marque Extrair o áudio para escolher formato, qualidade e faixa.",
    audioChannels: "Canais do áudio",
    audioChannelsHint:
      "Com “Estéreo”, faixas que já são mono continuam com 1 canal e geram uma nota no resultado.",
    audioChannelOptions: {
      preserve: "Manter originais",
      mono: "Mono (1 canal)",
      stereo: "Estéreo (2 canais)",
    },
    audioSampleRate: "Taxa de amostragem",
    audioSampleRateHint:
      "Original mantém a taxa da faixa (ou 48 kHz quando o formato pedir). Opus aceita apenas 48 kHz.",
    audioSampleRates: {
      auto: "Original / padrão do formato",
      44100: "44,1 kHz (44100 Hz)",
      48000: "48 kHz (48000 Hz)",
    },
    normalizeLoudness: "Normalizar volume (EBU R128)",
    normalizeLoudnessHint:
      "Aplica o filtro loudnorm em um passo para uniformizar o volume entre vídeos.",
    trimStart: "Início do trecho",
    trimStartHint:
      "Vazio começa do início. Use m:ss, como 1:15, ou segundos, como 75; décimos depois da vírgula, como 1:15,5.",
    trimEnd: "Fim do trecho",
    trimEndHint:
      "Vazio no fim vai até o final do vídeo. O trecho vale para o áudio, para as miniaturas e para o vídeo WebM.",
    audioStreamIndex: "Faixa de áudio",
    audioStreamIndexHint: (max: number) =>
      `Deixe vazio para usar a primeira faixa de cada vídeo. Para outra, informe o número de 0 a ${String(max)}, contando só as faixas de áudio a partir de 0.`,
    thumbnailCount: "Miniaturas",
    thumbnailCountHint: (maxSide: number) =>
      `Por padrão até ${String(maxSide)} pixels no maior lado, sem ampliar vídeos pequenos.`,
    thumbnailCounts: {
      0: "Nenhuma",
      1: "Uma, em 10% da duração",
      3: "Três, em 10%, 50% e 90% da duração",
      6: "Seis, distribuídas na duração",
      9: "Nove, distribuídas na duração",
    },
    thumbnailPositions: "Instantes personalizados (%)",
    thumbnailPositionsHint:
      "Opcional, com a opção de 1 miniatura marcada: de 1 a 9 inteiros entre 0 e 100 em ordem crescente, separados por vírgula (ex.: 10, 50, 90).",
    thumbnailPositionsDisabledHint:
      "Disponível apenas quando a opção “Uma, em 10% da duração” está marcada.",
    thumbnailFormat: "Formato das miniaturas",
    thumbnailFormats: {
      jpeg: "JPEG (compatível com tudo)",
      webp: "WebP (menor tamanho moderno)",
      png: "PNG (sem perdas)",
    },
    thumbnailMaxSide: "Lado máximo da miniatura",
    thumbnailMaxSides: {
      320: "320 px",
      640: "640 px",
      960: "960 px",
      1280: "1280 px",
    },
    contactSheet: "Montar tira de contato (grade única)",
    contactSheetHint:
      "Combina todas as miniaturas em uma grade única. Exige ao menos 2 miniaturas.",
    thumbnailsDisabledHint: "Escolha ao menos 1 miniatura para ajustar esta opção.",
    transcodeVideo: "Converter vídeo curto para WebM (VP9)",
    transcodeVideoHint: (maxSeconds: number) =>
      `Gera saída .webm (VP9 + Opus) respeitando o teto de ${String(maxSeconds)} s pós-recorte. Vídeos acima de ${String(maxSeconds)} s após o recorte são recusados por item.`,
    videoMaxHeight: "Altura máxima do vídeo",
    videoMaxHeightHint: "Vídeos menores que a altura escolhida não são ampliados.",
    videoMaxHeights: {
      360: "360p (até 360 px de altura)",
      480: "480p (até 480 px de altura)",
      720: "720p (até 720 px de altura)",
    },
    videoQuality: "Qualidade do vídeo WebM",
    videoQualities: {
      compact: "Compacto (arquivo menor)",
      balanced: "Equilibrado (padrão)",
      high: "Alta (mais nitidez)",
    },
    videoDisabledHint: "Marque Converter vídeo curto para WebM (VP9) para ajustar esta opção.",
    errors: {
      streamIndex: (max: number) =>
        `Deixe vazio ou informe um número inteiro de 0 a ${String(max)}.`,
      noOutput:
        "Peça ao menos uma saída: extraia o áudio, escolha miniaturas ou ative a conversão para WebM.",
      trim: (max: string) => `Use m:ss, como 1:15, ou segundos, como 75. O máximo é ${max}.`,
      trimEndBeforeStart: "O fim do trecho precisa vir depois do início.",
      opusSampleRate: "Opus opera apenas a 48 kHz; escolha Original ou 48 kHz.",
      contactSheetNeedsTwo: "A tira de contato exige ao menos 2 miniaturas.",
      thumbnailPositionsFormat:
        "Informe de 1 a 9 inteiros entre 0 e 100 separados por vírgula (ex.: 10, 50, 90).",
      thumbnailPositionsMax: (max: number) => `Informe no máximo ${String(max)} posições.`,
      thumbnailPositionsRange: "Cada posição deve ser um número inteiro de 0 a 100.",
      thumbnailPositionsOrder:
        "As posições devem estar em ordem estritamente crescente (sem repetir).",
    },
  },
  /** O prazo dos resultados (D5): até quando ficam e quanto falta para serem apagados. */
  retention: {
    until: (date: string) => `Disponível até ${date}`,
    inHours: (hours: number) => `apagado automaticamente em ${String(hours)} h`,
    inMinutes: (minutes: number) => `apagado automaticamente em ${String(minutes)} min`,
  },
  history: {
    reuse: "Reutilizar parâmetros",
    reuseOf: (recipe: string, date: string) => `da execução de ${recipe} em ${date}`,
    availability: {
      expired: "Resultados expirados",
      unavailable: "Resultados indisponíveis",
    },
    reuseLoaded: (date: string) => `Parâmetros da execução de ${date}.`,
    reuseGone:
      "Os parâmetros desta execução não estão mais guardados (ficam 30 dias). A Bancada abriu com os parâmetros padrão.",
    reuseWrongRecipe:
      "Esta execução é de outra receita ou de uma versão que a Bancada não conhece. A Bancada abriu com os parâmetros padrão.",
    loadingRun: "Carregando a execução.",
    title: "Histórico",
    navLink: "Histórico",
    filters: "Filtros",
    recipe: "Receita",
    anyRecipe: "Todas as receitas",
    status: "Estado",
    anyStatus: "Todos os estados",
    period: "Período",
    anyPeriod: "Qualquer data",
    periods: { "7d": "Últimos 7 dias", "30d": "Últimos 30 dias", "90d": "Últimos 90 dias" },
    apply: "Aplicar filtros",
    clear: "Limpar filtros",
    loading: "Carregando as execuções.",
    listLabel: "Execuções",
    createdAt: (date: string) => `Criada em ${date}`,
    // Começa pela vírgula: o espaço inicial de um texto sr-only se perde (HomePage).
    linkDetail: (date: string) => `, criada em ${date}`,
    loadMore: "Carregar mais",
    loadingMore: "Carregando mais execuções.",
    loadedMore: (count: number) =>
      count === 1 ? "Mais 1 execução na lista." : `Mais ${String(count)} execuções na lista.`,
    restarted: "A lista voltou ao início, porque a página seguinte expirou.",
    // Anunciado quando a lista chega depois de aplicar ou limpar os filtros.
    listed: ({ count, filtered, more }: ListedRuns) => {
      const scope = filtered ? " com esses filtros" : "";
      if (count === 0) {
        return filtered ? "Nenhuma execução com esses filtros." : "Nenhuma execução ainda.";
      }
      if (more) {
        const latest =
          count === 1 ? "A execução mais recente" : `As ${String(count)} execuções mais recentes`;
        return `${latest}${scope}; há mais para carregar.`;
      }
      return count === 1 ? `1 execução${scope}.` : `${String(count)} execuções${scope}.`;
    },
    empty: "Nenhuma execução ainda",
    emptyHint: "As execuções aparecem aqui depois que você roda uma receita na Bancada.",
    goToWorkshop: "Escolher uma receita na Oficina",
    noMatches: "Nenhuma execução com esses filtros",
    noMatchesHint: "Mude ou limpe os filtros para ver mais execuções.",
    recentHeading: "Execuções recentes",
    recentEmptyHint: "Escolha uma receita acima para começar.",
    firstTime: { question: "Primeira vez?", link: "Teste com um arquivo de exemplo." },
    seeAll: "Ver o histórico completo",
    // Anunciados depois do "Carregar mais", junto com quantas execuções chegaram.
    noMore: "Não há mais execuções.",
    endOfList: "Fim da lista.",
  },
  account: {
    signIn: {
      title: "Entrar no GoblinShift",
      lead: "Entre com uma conta do Google ou do GitHub. O GoblinShift não recebe nem guarda a sua senha.",
      providers: { google: "Entrar com Google", github: "Entrar com GitHub" },
      legal: "Ao entrar, você concorda com os",
      legalTerms: "Termos de Uso",
      legalAnd: "e com o",
      legalPrivacy: "Aviso de Privacidade",
      alreadyIn: (name: string) => `Você já entrou como ${name}.`,
      goToAccess: "Ver o seu acesso",
      promptTitle: "Entre para continuar",
      promptBody: "Entre para enviar arquivos e ver suas execuções.",
      reauthTitle: "Entre de novo para confirmar",
      reauthBody:
        "Por segurança, esta ação exige um login feito há poucos minutos. Entre de novo e volte para cá.",
      failed: "Não foi possível entrar. Tente de novo com a mesma conta ou com o outro provedor.",
      reauthStale:
        "O Google confirmou sua conta sem pedir a senha, então a confirmação não vale. Saia da conta Google neste navegador e entre de novo.",
      navSignIn: "Entrar",
      navAccess: "Acesso",
    },
    access: {
      title: "Acesso",
      loading: "Carregando o seu acesso.",
      sessionHeading: "Sessão",
      signedInAs: (name: string) => `Você entrou como ${name}.`,
      accountIdLabel: "Identificador da conta",
      accountIdHint: "Informe este identificador ao escrever para privacidade@goblinshift.dev.",
      copyAccountId: "Copiar identificador",
      accountIdCopied: "Identificador copiado.",
      accountIdCopyFailed: "Não foi possível copiar. Selecione o identificador e copie à mão.",
      viaApiKey:
        "Este acesso é por chave de API. Sair, chaves e exclusão da conta só funcionam pela sessão do navegador.",
      signOut: "Sair",
      signingOut: "Saindo…",
      signOutAll: "Sair de todos os dispositivos",
      signOutAllTitle: "Sair de todos os dispositivos?",
      signOutAllBody:
        "Todas as sessões terminam, inclusive esta, e todas as chaves de API da conta são revogadas. Scripts que usam essas chaves param de funcionar.",
      signOutAllConfirm: "Sair de todos e revogar as chaves",
      cancel: "Cancelar",
    },
    usage: {
      heading: "Uso e cotas",
      runs: "Execuções nas últimas 24 horas",
      inputBytes: "Entrada nas últimas 24 horas",
      storage: "Armazenamento reservado",
      ofLimit: (used: string, limit: string) => `${used} de ${limit}`,
      atLimit: "No limite",
      resetsAt: (when: string) => `A cota diária começa a liberar em ${when}.`,
      activeRun: "Execução em andamento",
      limitsHeading: "Limites por execução",
      fileBytes: "Por arquivo",
      videoFileBytes: "Por vídeo",
      batchFiles: "Arquivos por execução",
      batchBytes: "Por execução",
      concurrentUploads: "Envios simultâneos",
    },
    keys: {
      heading: "Chaves de API",
      intro: "Chaves deixam scripts usarem a API em seu nome, com os escopos que você escolher.",
      guideLink: "Como usar a chave: guia da API",
      loading: "Carregando as chaves.",
      empty: "Nenhuma chave de API",
      emptyHint: "Crie uma chave para usar a API em scripts.",
      newKey: "Nova chave",
      formHeading: "Nova chave de API",
      // Texto pendente de aprovação do dono (F1).
      choicesKept: "Suas escolhas foram mantidas. Confira e crie a chave.",
      scopes: "Escopos",
      scopeLabels: {
        "files:read": "Ler arquivos",
        "files:write": "Enviar arquivos",
        "runs:read": "Ver execuções",
        "runs:write": "Criar e cancelar execuções",
        "presets:read": "Ver presets",
        "presets:write": "Salvar e excluir presets",
      },
      scopesRequired: "Escolha pelo menos um escopo.",
      days: "Validade, em dias",
      daysHint: (min: number, max: number) => `De ${String(min)} a ${String(max)} dias.`,
      daysInvalid: (min: number, max: number) =>
        `Informe um número inteiro de ${String(min)} a ${String(max)}.`,
      create: "Criar chave",
      creating: "Criando…",
      cancel: "Cancelar",
      tooMany: (active: number, stored: number, retentionDays: number) =>
        `A conta chegou ao limite de chaves: ${String(active)} ativas, ou ${String(stored)} guardadas contando as revogadas e vencidas, que saem ${String(retentionDays)} dias depois do fim.`,
      createdHeading: "Chave criada",
      createdWarning: "Copie a chave agora: ela não aparece de novo, nem para nós.",
      tokenLabel: "Chave de API",
      copy: "Copiar chave",
      copied: "Chave copiada.",
      copyFailed: "Não foi possível copiar. Selecione o campo e copie à mão.",
      done: "Já copiei",
      listLabel: "Chaves de API da conta",
      statuses: { active: "Ativa", expired: "Expirada", revoked: "Revogada" },
      createdAt: (date: string) => `Criada em ${date}`,
      expiresAt: (date: string) => `Vence em ${date}`,
      expiredAt: (date: string) => `Venceu em ${date}`,
      revokedAt: (date: string) => `Revogada em ${date}`,
      lastUsed: (date: string) => `Último uso em ${date}`,
      neverUsed: "Nunca usada",
      revoke: "Revogar",
      revokeOf: (publicId: string) => `a chave ${publicId}`,
      revokeTitle: (publicId: string) => `Revogar a chave ${publicId}?`,
      revokeBody: "Scripts que usam esta chave param de funcionar na hora. Não dá para desfazer.",
      revokeConfirm: "Revogar chave",
      revoking: "Revogando chave…",
      revoked: (publicId: string) => `Chave ${publicId} revogada.`,
      notFound: "Chave não encontrada. Ela pode já ter sido revogada; a lista foi atualizada.",
    },
    webhooks: {
      heading: "Webhooks",
      intro:
        "Receba uma notificação HTTPS assinada com HMAC-SHA256 sempre que uma execução terminar, sem precisar consultar a API em loop.",
      guideLink: "Assinatura HMAC-SHA256 e payload: guia da API",
      loading: "Carregando os webhooks.",
      empty: "Nenhum webhook configurado",
      emptyHint:
        "Cadastre uma URL HTTPS para receber eventos das suas execuções com assinatura HMAC-SHA256 verificável.",
      newWebhook: "Novo webhook",
      formHeading: "Novo webhook",
      choicesKept: "Suas escolhas foram mantidas. Confira e crie o webhook.",
      urlLabel: "URL de destino (HTTPS)",
      urlHint:
        "Somente https:// na porta 443 com domínio público (até 512 caracteres). Sem usuário, senha ou #.",
      eventsLabel: "Eventos",
      eventLabels: {
        "run.succeeded": "Execução concluída (run.succeeded)",
        "run.failed": "Execução falhou (run.failed)",
        "run.canceled": "Execução cancelada (run.canceled)",
      },
      create: "Criar webhook",
      creating: "Criando…",
      cancel: "Cancelar",
      tooMany: "A conta chegou ao limite de webhooks ativos.",
      secretCreatedHeading: "Webhook criado",
      secretRotatedHeading: "Segredo rotacionado",
      secretWarning: "Copie o segredo de assinatura agora: ele não aparece de novo, nem para nós.",
      secretLabel: "Segredo de assinatura (HMAC)",
      copySecret: "Copiar segredo",
      secretCopied: "Segredo copiado.",
      secretCopyFailed: "Não foi possível copiar. Selecione o campo e copie à mão.",
      secretDone: "Já copiei",
      listLabel: "Webhooks da conta",
      statuses: {
        active: "Ativo",
        paused: "Pausado",
      },
      secretPrefix: (prefix: string) => `Segredo ${prefix}…`,
      createdAt: (date: string) => `Criado em ${date}`,
      endpointTarget: (url: string) => `o webhook ${url}`,
      ofEndpoint: (url: string) => `do webhook ${url}`,
      toEndpoint: (url: string) => `para o webhook ${url}`,
      deliveriesOfEndpoint: (url: string) => `entregas do webhook ${url}`,
      pause: "Pausar",
      pausing: "Pausando…",
      resume: "Reativar",
      resuming: "Reativando…",
      pausedAnnouncement: (url: string) => `Webhook ${url} pausado.`,
      resumedAnnouncement: (url: string) => `Webhook ${url} reativado.`,
      editEvents: "Editar eventos",
      editingEventsHeading: "Eventos assinados",
      saveEvents: "Salvar eventos",
      savingEvents: "Salvando…",
      eventsSaved: (url: string) => `Eventos de ${url} atualizados.`,
      testPing: "Enviar teste",
      testingPing: "Enviando teste…",
      testSent: (url: string) => `Entrega de teste enviada para ${url}.`,
      testRequiresActive: "O webhook está pausado; reative-o antes de enviar um teste.",
      deliveries: "Entregas",
      hideDeliveries: "Ocultar entregas",
      rotateSecret: "Rotacionar segredo",
      rotateTitle: (url: string) => `Rotacionar o segredo de ${url}?`,
      rotateBody:
        "O segredo atual para de valer na hora e um novo segredo será gerado. Atualize o verificador do seu servidor em seguida.",
      rotateConfirm: "Rotacionar segredo",
      rotating: "Rotacionando…",
      remove: "Excluir",
      removeTitle: (url: string) => `Excluir o webhook ${url}?`,
      removeBody:
        "As entregas pendentes serão canceladas e o endpoint deixará de receber eventos. Não dá para desfazer.",
      removeConfirm: "Excluir webhook",
      removing: "Excluindo…",
      removed: (url: string) => `Webhook ${url} excluído.`,
      notFound: "Webhook não encontrado. Ele pode já ter sido excluído; a lista foi atualizada.",
      lastDelivery: "Última entrega",
      noDeliveriesYet: "Nenhuma entrega registrada ainda.",
      deliveriesHeading: "Histórico de entregas",
      deliveriesListLabel: (url: string) => `Entregas de ${url}`,
      reloadDeliveries: "Atualizar",
      reloadingDeliveries: "Atualizando…",
      deliveriesLoading: "Carregando entregas.",
      deliveriesEmpty: "Nenhuma entrega registrada para este webhook.",
      deliveryStatuses: {
        pending: "Pendente",
        delivered: "Entregue",
        failed: "Falhou",
        canceled: "Cancelada",
      },
      httpStatus: (status: number) => `HTTP ${String(status)}`,
      attemptsCount: (attempts: number, max: number) =>
        `Tentativa ${String(attempts)}/${String(max)}`,
      latencyMs: (ms: string) => `${ms} ms`,
      viewRun: "Ver execução",
      errors: {
        urlRequired: "Informe a URL de destino.",
        urlLength: (min: number, max: number) =>
          `A URL deve ter entre ${String(min)} e ${String(max)} caracteres.`,
        urlInvalid: "Informe uma URL HTTPS válida, sem espaços.",
        urlHttpsRequired: "A URL precisa começar com https://.",
        urlNoUserinfo: "A URL não pode conter usuário ou senha.",
        urlNoFragment: "A URL não pode conter fragmento (#).",
        urlPort443: "Só a porta padrão HTTPS (443) é aceita.",
        urlNoIpLiteral: "Use um nome de domínio público; endereços IP não são aceitos.",
        urlPublicDomain: "Informe um domínio público completo (ex.: exemplo.com).",
        urlNoInternalHost: "Endereços locais ou internos não são aceitos.",
        eventsRequired: "Escolha pelo menos um evento.",
      },
    },
    export: {
      heading: "Seus dados",
      body: "Um arquivo JSON com o que a conta guarda: perfil, termos aceitos, limites e uso, chaves e sessões (sem segredos), eventos de segurança, execuções e presets.",
      download: "Baixar meus dados (JSON)",
      downloading: "Preparando…",
    },
    deletion: {
      heading: "Excluir conta",
      body: "A exclusão revoga as sessões e as chaves na hora, cancela a execução em andamento e apaga arquivos, resultados e dados da conta em até 24 horas.",
      open: "Excluir conta…",
      dialogTitle: "Excluir a conta?",
      dialogBody: "Não dá para desfazer. Para confirmar, digite a frase abaixo.",
      phrase: "excluir minha conta",
      phraseLabel: (phrase: string) => `Digite “${phrase}”`,
      phraseMismatch: (phrase: string) => `A frase não confere. Digite “${phrase}” para confirmar.`,
      confirm: "Excluir conta",
      deleting: "Excluindo…",
      cancel: "Cancelar",
      doneTitle: "Exclusão pedida",
      doneBody:
        "A sua sessão terminou e as chaves foram revogadas. Os arquivos, resultados e dados da conta são apagados em até 24 horas.",
      backHome: "Voltar à Oficina",
    },
  },
  presets: {
    heading: "Presets",
    loading: "Carregando os presets.",
    empty: "Nenhum preset salvo",
    emptyHint: "Na Bancada, “Salvar preset” guarda os parâmetros de uma receita para usar de novo.",
    listLabel: "Presets da conta",
    open: "Abrir na Bancada",
    openOf: (name: string) => `o preset ${name}`,
    remove: "Excluir",
    removeOf: (name: string) => `o preset ${name}`,
    removeTitle: (name: string) => `Excluir o preset ${name}?`,
    removeBody: "As execuções feitas com ele não mudam. Não dá para desfazer.",
    removeConfirm: "Excluir preset",
    removing: "Excluindo preset…",
    cancel: "Cancelar",
    removed: (name: string) => `Preset ${name} excluído.`,
    changedElsewhere:
      "O preset mudou em outra aba ou dispositivo. A lista foi atualizada; confira antes de excluir.",
    rename: "Renomear",
    renameOf: (name: string) => `o preset ${name}`,
    renameTitle: (name: string) => `Renomear o preset ${name}`,
    renameLabel: "Novo nome",
    renameConfirm: "Renomear",
    renaming: "Renomeando…",
    renamed: (name: string) => `Preset renomeado para ${name}.`,
    nameTaken: "Já existe um preset com esse nome.",
    changedElsewhereRename:
      "O preset mudou em outra aba ou dispositivo. A lista foi atualizada; confira e tente de novo.",
    update: "Atualizar preset",
    updateOf: (name: string) => name,
    updateTitle: (name: string) => `Atualizar o preset ${name}?`,
    updateBody:
      "Os parâmetros do formulário substituem os do preset. As execuções feitas com ele não mudam.",
    updating: "Atualizando…",
    updated: (name: string) => `Preset ${name} atualizado.`,
    changedElsewhereUpdate:
      "O preset mudou em outra aba ou dispositivo. Abra-o de novo pela Oficina para ver a versão atual.",
    updatedAt: (date: string) => `Atualizado em ${date}`,
    save: "Salvar preset",
    saveTitle: "Salvar os parâmetros como preset",
    saveBody: "Só os parâmetros desta receita entram no preset; os arquivos, não.",
    nameLabel: "Nome do preset",
    nameHint: "Até 100 caracteres, diferente dos outros presets da conta.",
    nameRequired: "Dê um nome ao preset.",
    nameTooLong: "Use até 100 caracteres.",
    // A mensagem do servidor é para quem integra; vazio e tamanho já são conferidos no cliente.
    nameRejected: "Tire do nome os caracteres invisíveis ou de controle.",
    saving: "Salvando…",
    saved: (name: string) => `Preset ${name} salvo.`,
    saveConflict: "Já existe um preset com esse nome, ou a conta chegou a 100 presets.",
    invalidParameters: "Corrija os parâmetros antes de salvar o preset.",
    loadingPreset: "Carregando o preset.",
    loaded: (name: string) => `Parâmetros do preset ${name}.`,
    wrongRecipe:
      "Este preset é de outra receita ou de uma versão que a Bancada não conhece. A Bancada abriu com os parâmetros padrão.",
  },
  // Guia da API (texto literal: é página de consulta, sem a voz temática). Trechos entre crases
  // viram <code> na tela.
  apiGuide: {
    title: "Usar a API com chave",
    intro:
      "A interface usa a mesma API que um script pode usar. Com uma chave, o script envia arquivos, cria a execução, acompanha o andamento e baixa os resultados.",
    docsLink: "Abrir a documentação interativa",
    openApiLink: "Baixar o contrato OpenAPI",
    beforeHeading: "Antes de começar",
    before: [
      "Crie a chave com só os escopos de que o script precisa. O segredo aparece uma vez, na criação.",
      "Guarde a chave numa variável de ambiente, fora do código e do repositório: `read -rs GS_API_KEY && export GS_API_KEY`.",
      "A conta precisa ter aceitado a versão vigente dos termos; sem o aceite, a API responde `403` com `TERMS_NOT_ACCEPTED`.",
      "Os exemplos usam `curl` e `jq`, e um arquivo `clientes.csv` na pasta atual.",
    ],
    createKeyLink: "Criar uma chave no Acesso",
    scopesHeading: "Escopos",
    scopesCaption: "Escopos da chave",
    scopeColumns: { scope: "Escopo", allows: "O que permite", routes: "Rotas" },
    scopes: [
      {
        scope: "files:write",
        allows: "Enviar arquivos e excluí-los",
        routes:
          "POST /uploads, PUT /uploads/{id}/content, DELETE /uploads/{id}, DELETE /runs/{id}/artifacts",
      },
      {
        scope: "files:read",
        allows: "Ver uploads e baixar resultados",
        routes: "GET /uploads/{id}, GET /artifacts/{id}, GET /artifacts/{id}/download",
      },
      {
        scope: "runs:write",
        allows: "Criar e cancelar execuções",
        routes: "POST /runs, POST /runs/{id}/cancel",
      },
      {
        scope: "runs:read",
        allows: "Acompanhar execuções e listar resultados",
        routes: "GET /runs, GET /runs/{id}, GET /runs/{id}/results",
      },
    ],
    scopesNote:
      "`GET /catalog` e `GET /me` aceitam qualquer chave válida. Chaves, exclusão da conta e aceite dos termos só funcionam com a sessão da interface.",
    stepsHeading: "Passo a passo",
    scopeOfStep: (scope: string) => `Escopo: ${scope}`,
    commandOf: (title: string) => `Comando: ${title}`,
    steps: {
      intent: {
        title: "Peça a intenção de upload",
        body: "Mande o nome e o tamanho em bytes de cada arquivo, até 100 por pedido. A resposta traz, na mesma ordem, o `id` de cada upload e as instruções de envio em `content`.",
      },
      content: {
        title: "Envie o conteúdo",
        body: "Use `content.method`, `content.url` e `content.headers` exatamente como vieram; o comando repete os valores de hoje. Um envio interrompido não retoma: peça outra intenção.",
      },
      run: {
        title: "Crie a execução",
        body: "Gere a `Idempotency-Key` uma vez por execução pretendida. Se a resposta não chegar, repita a mesma chave com o mesmo corpo: a API devolve a execução já criada em vez de outra. Os parâmetros e os defaults de cada receita estão em `GET /catalog`.",
      },
      poll: {
        title: "Acompanhe",
        body: "Consulte até o `status` ser terminal (`succeeded`, `succeeded_with_warnings`, `failed` ou `canceled`), esperando o `Retry-After` de cada resposta. Decida só pelo `status`: fase e tentativa são informativas.",
      },
      results: {
        title: "Liste os resultados",
        body: "O papel `package` é o ZIP com tudo; `output`, `report` e `manifest` vêm avulsos. Os resultados ficam disponíveis por 48 horas depois do término.",
      },
      download: {
        title: "Baixe",
        body: "O download é um streaming autenticado; `-OJ` grava com o nome que o servidor manda.",
      },
    },
    limitsHeading: "Limites",
    limits: [
      "Uma execução não terminal por conta: criar outra antes de a atual terminar dá `409` com `ACTIVE_RUN_LIMIT`.",
      "`429` e `503` trazem `Retry-After`: espere esse tempo antes de repetir.",
      "Envie e baixe no máximo dois arquivos por vez; acima disso a API responde `429`.",
      "Limites por receita (arquivos, bytes, formatos) estão em `GET /catalog`; as cotas da conta e o consumo, em `GET /me`.",
      "Uploads que não entram em execução expiram em 24 horas; resultados, 48 horas depois do término.",
      "A `Idempotency-Key` tem de 16 a 64 caracteres entre letras, números, `-` e `_`, e vale por 24 horas.",
    ],
    errorsHeading: "Erros",
    errors:
      "Toda resposta de erro é `application/problem+json`, com um `code` estável e o `request_id`. Decida pelo `code`, nunca pelo texto, e cite o `request_id` ao pedir ajuda.",
    cliHeading: "Início rápido com a CLI gs",
    cliIntro:
      "Para automatizar sem montar chamadas `curl`, use a CLI pública `gs`. Ela conversa com `/api/v1` usando `GS_API_KEY` (obrigatória em `run`, `status`, `download` e `reuse`) e `GS_API_URL` (padrão `https://goblinshift.dev`). Use `--json` para saída estruturada.",
    cliCommandLabel: "Comandos da CLI gs",
    cliCommands: [
      { command: "gs recipes", summary: "Lista as receitas disponíveis e seus parâmetros." },
      {
        command: "gs run --wait --out",
        summary: "Envia arquivos, cria a execução, aguarda o término e baixa os resultados.",
      },
      { command: "gs status", summary: "Consulta o estado e o progresso de uma execução." },
      {
        command: "gs download",
        summary: "Baixa os artefatos ou o pacote completo de uma execução.",
      },
      {
        command: "gs reuse",
        summary: "Reutiliza um artefato de saída como novo upload sem reenviar o arquivo.",
      },
    ],
    webhooks: {
      heading: "Webhooks assinados (HMAC-SHA256)",
      intro:
        "Em vez de consultar `GET /runs/{id}` em loop, cadastre uma URL `https://` no Acesso para receber um `POST` assim que a execução terminar (`run.succeeded`, `run.failed` ou `run.canceled`).",
      headersHeading: "Cabeçalhos enviados",
      headers: [
        "`X-GoblinShift-Delivery`: UUID único da entrega (use para deduplicar retentativas).",
        "`X-GoblinShift-Event`: nome do evento (`run.succeeded`, `run.failed`, `run.canceled` ou `webhook.test`).",
        "`X-GoblinShift-Timestamp`: timestamp Unix em segundos usado na assinatura.",
        "`X-GoblinShift-Signature`: assinatura no formato `v1=<hmac_sha256_hex>`.",
      ],
      verifyNote:
        "Monte a string canônica `<timestamp>.<raw_body>` com os bytes exatos do corpo HTTP recebido (sem reserializar o JSON) e calcule `HMAC-SHA256` usando o segredo `whsec_…` da tela de criação ou rotação. Rejeite timestamps com mais de 5 minutos (300 s) de diferença para evitar ataques de replay e compare os digests em tempo constante.",
      pythonLabel: "Exemplo de verificação em Python",
      nodeLabel: "Exemplo de verificação em Node.js",
      manageLink: "Gerenciar webhooks no Acesso",
    },
  },
  terms: {
    acceptTitle: "Termos de Uso",
    acceptLead: (version: string) =>
      `Para continuar, leia e aceite a versão ${version} dos Termos de Uso e do Aviso de Privacidade. Ao aceitar, você declara ter 18 anos ou mais.`,
    readTerms: "Ler os Termos de Uso",
    readPrivacy: "Ler o Aviso de Privacidade",
    accept: "Aceitar e continuar",
    accepting: "Aceitando…",
    versionChanged:
      "A versão dos termos mudou enquanto você lia. Leia a versão nova e aceite de novo.",
    alreadyAccepted: (version: string) => `Você já aceitou a versão ${version} dos termos.`,
    continue: "Continuar",
    signOut: "Não aceito, sair",
    loading: "Carregando os termos.",
    requiredTitle: "Aceite os termos para continuar",
    requiredBody: "Os Termos de Uso mudaram. Leia e aceite a versão nova para continuar.",
    goToAccept: "Ler e aceitar os termos",
  },
  credits: {
    title: "Créditos",
    artHeading: "As goblins",
    // Cada parágrafo em três partes: o texto antes do link, o link e o texto depois.
    art: {
      cast: {
        before:
          "Rúbia, Fagulha, Ferrugem, Jade, Lua e Nyx compõem o elenco da oficina. Os renders, recortes e a otimização usam Blender e glTF Transform. As condições de uso das ilustrações e dos modelos estão no ",
        link: "registro de licenças da arte",
        after: ".",
      },
      license: {
        before: "A contribuição de seleção, renders e edição está sob ",
        link: "CC BY 4.0",
        after:
          ", exceto Jade, Fagulha e a marca. A licença não concede direitos sobre conteúdo de terceiros nem garante proteção autoral ou exclusividade sobre os arquivos de origem.",
      },
    },
    brandHeading: "A marca",
    brand: [
      "O emblema do cabeçalho e o selo da oficina mostram a Rúbia. O ícone da aba usa uma versão própria em SVG.",
      "O nome GoblinShift, o emblema, o selo e os nomes dos personagens não são licenciados e não podem ser usados de modo que sugira vínculo ou endosso.",
    ],
    sealAlt:
      "Selo da oficina GoblinShift: a goblin Rúbia, de maria-chiquinhas vermelhas, com uma chave inglesa no ombro.",
    fontsHeading: "Fontes",
    fonts:
      "Bricolage Grotesque e Atkinson Hyperlegible, auto-hospedadas, sob a SIL Open Font License 1.1.",
  },
  status: {
    title: "Estado do serviço",
    footerLink: "Estado do serviço",
    rows: { api: "API", processing: "Processamento", queue: "Fila" },
    api: { up: "No ar", down: "Fora do ar" },
    processing: { normal: "Normal", slow: "Lento", stalled: "Parado" },
    queue: { free: "Livre", busy: "Ocupada", full: "Cheia" },
    /** Processamento e fila quando a API não respondeu: não há o que mostrar. */
    unknown: "Sem leitura",
    loading: "Lendo o estado do serviço…",
    checkedAt: (time: string) => `Lido às ${time}`,
    sameServer:
      "Esta página roda no mesmo servidor do GoblinShift: se ele cair inteiro, ela cai junto.",
  },
  legal: {
    termsTitle: "Termos de Uso",
    privacyTitle: "Aviso de Privacidade",
    accessibilityTitle: "Acessibilidade",
    outlineTitle: "Sumário",
    /** Legenda de tabela sem título acima: as próprias colunas dizem do que ela trata. */
    tableOfColumns: (columns: readonly string[]) => {
      const named = columns.filter((column) => column.trim() !== "");
      return named.length === 0 ? "Tabela" : `Tabela: ${named.join(", ")}`;
    },
    /** Segunda tabela (ou mais) com o mesmo nome: o número a distingue no leitor de tela. */
    repeatedTable: (caption: string, position: number) => `${caption} (tabela ${String(position)})`,
    portugueseBindingNotice:
      "A versão juridicamente vinculante dos Termos de Uso e do Aviso de Privacidade (v6) é em português.",
  },
} as const;

type WidenText<T> = T extends (...args: infer A) => infer R
  ? (...args: A) => R
  : T extends readonly [string, string]
    ? readonly [string, string]
    : T extends readonly (infer U)[]
      ? readonly WidenText<U>[]
      : T extends object
        ? { readonly [K in keyof T]: WidenText<T[K]> }
        : T extends string
          ? string
          : T;

export type TextCatalog = WidenText<typeof PT_BR_DATA>;

export const PT_BR_TEXT: TextCatalog = PT_BR_DATA;

function isRecord(value: unknown): value is Readonly<Record<PropertyKey, unknown>> {
  return typeof value === "object" && value !== null;
}

function resolvePath(root: object, path: readonly PropertyKey[]): unknown {
  let current: unknown = root;
  for (const segment of path) {
    if (!isRecord(current)) {
      return undefined;
    }
    current = current[segment];
  }
  return current;
}

const proxyCache = new WeakMap<object, Map<PropertyKey, object>>();

function cachedChildProxy(
  parentTarget: object,
  childTarget: object,
  childPath: readonly PropertyKey[],
): object {
  const prop = childPath.at(-1);
  if (prop === undefined) {
    return childTarget;
  }
  let children = proxyCache.get(parentTarget);
  if (children === undefined) {
    children = new Map<PropertyKey, object>();
    proxyCache.set(parentTarget, children);
  }
  const existing = children.get(prop);
  if (existing !== undefined) {
    return existing;
  }
  const created = createNodeProxy(childTarget, childPath);
  children.set(prop, created);
  return created;
}

function activeCatalog(): TextCatalog {
  if (getLocale() === "en") {
    return getEnCatalog() ?? PT_BR_TEXT;
  }
  return PT_BR_TEXT;
}

function readProxyValue(target: object, path: readonly PropertyKey[], prop: PropertyKey): unknown {
  const activeNode = resolvePath(activeCatalog(), path);
  const resolved = isRecord(activeNode)
    ? activeNode[prop]
    : isRecord(target)
      ? target[prop]
      : undefined;
  const targetChild = isRecord(target) ? target[prop] : undefined;
  if (isRecord(resolved) && isRecord(targetChild)) {
    return cachedChildProxy(target, targetChild, [...path, prop]);
  }
  return resolved;
}

function createNodeProxy<T extends object>(target: T, path: readonly PropertyKey[]): T {
  return new Proxy<T>(target, {
    get(node: T, prop: string | symbol): unknown {
      return readProxyValue(node, path, prop);
    },
    has(node: T, prop: string | symbol): boolean {
      const activeNode = resolvePath(activeCatalog(), path);
      return isRecord(activeNode) ? prop in activeNode : prop in node;
    },
    ownKeys(node: T): (string | symbol)[] {
      const activeNode = resolvePath(activeCatalog(), path);
      return Reflect.ownKeys(isRecord(activeNode) ? activeNode : node);
    },
    getOwnPropertyDescriptor(node: T, prop: string | symbol): PropertyDescriptor | undefined {
      const desc = Object.getOwnPropertyDescriptor(node, prop);
      if (desc === undefined) {
        return undefined;
      }
      if (!desc.configurable) {
        return desc;
      }
      return {
        ...desc,
        value: readProxyValue(node, path, prop),
      };
    },
  });
}

/**
 * Proxy reativo que lê o catálogo do idioma ativo (`PT_BR_TEXT` ou `EN_TEXT`), mantendo
 * compatibilidade com capturas de sub-objetos no nível de módulo (`const T = TEXT.home`).
 */
export const TEXT: typeof PT_BR_TEXT = createNodeProxy(PT_BR_TEXT, []);
