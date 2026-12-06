import type { PT_BR_TEXT } from "../text";

/**
 * Complete English catalog typed strictly against `typeof PT_BR_TEXT`. Loaded lazily via
 * `import("./en")` only when the active locale is `"en"` so the initial PT-BR bundle stays lean.
 */
export const EN_TEXT: typeof PT_BR_TEXT = {
  field: {
    errorPrefix: "Error: ",
  },
  reorder: {
    instructions:
      "To change the order, use the Move up and Move down buttons, or Alt + Up Arrow and Alt + Down Arrow while focused on one of them. You can also drag items.",
    moveUp: "Move up",
    moveDown: "Move down",
    moved: (name, position, total) =>
      `${name} moved to position ${String(position)} of ${String(total)}.`,
  },
  errorSummary: {
    title: "Fix the items below before continuing.",
    item: (label, message) => `${label}: ${message}`,
  },
  failure: {
    network: "Could not reach the server. Check your connection and try again.",
    timeout: "The server took too long to respond. Try again.",
    unexpected: "The server sent an unexpected response. Try again in a moment.",
    internal: "There was an interface error. Reload the page and try again.",
    requestId: (id) => `Request ID for support: ${id}`,
    support: {
      address: "contato@goblinshift.dev",
      link: "Email support",
      subject: (id) => `GoblinShift Support: request ${id}`,
      body: (id) => `Request ID: ${id}`,
    },
    problems: {
      BAD_REQUEST: "The request was rejected as malformed. Reload the page and try again.",
      JSON_INVALID: "The request was rejected as malformed. Reload the page and try again.",
      IDEMPOTENCY_KEY_INVALID: "The request was rejected. Reload the page and try again.",
      AUTHENTICATION_REQUIRED: "Your session has ended. Sign in again to continue.",
      REAUTH_REQUIRED: "For your security, sign in again to continue.",
      INSUFFICIENT_SCOPE:
        "This API key lacks permission for this action. Create a key with the required scope in Access.",
      FORBIDDEN:
        "You do not have permission for this action. Check that you signed in with the right account.",
      CSRF_FAILED: "The session security check failed. Reload the page and try again.",
      TERMS_NOT_ACCEPTED: "To continue, accept the current version of the Terms of Use.",
      NOT_FOUND:
        "We could not find this item. It may have been removed or expired. Refresh the page and check the list.",
      METHOD_NOT_ALLOWED: "This action is not allowed here. Reload the page and try again.",
      REQUEST_TIMEOUT: "The upload took too long and was interrupted. Try again.",
      STATE_CONFLICT: "The state changed while you were acting. Refresh the page and try again.",
      IDEMPOTENCY_IN_PROGRESS:
        "The previous request is still being processed. Wait a moment and try again.",
      ACTIVE_RUN_LIMIT:
        "You already have a run in progress. Wait for it to finish before starting another.",
      GONE: "This has expired and is no longer available. Start again from the Workshop.",
      PRECONDITION_FAILED: "This was modified elsewhere. Refresh the page and try again.",
      BODY_TOO_LARGE:
        "The file or request exceeds the allowed size. Check the recipe limits and send smaller files.",
      UNSUPPORTED_MEDIA_TYPE:
        "The request was sent in a format the server does not accept. Reload the page and try again.",
      VALIDATION_FAILED: "Some values were rejected. Check the indicated errors.",
      IDEMPOTENCY_KEY_REUSED:
        "This submission conflicts with a previous request. Reload the page and try again.",
      INPUT_NOT_AVAILABLE: "An input file is no longer available. Upload your files again.",
      RECIPE_VERSION_RETIRED:
        "This recipe version has been retired. Reload the page to use the current version.",
      PRECONDITION_REQUIRED: "The request was rejected. Reload the page and try again.",
      QUOTA_EXCEEDED:
        "You reached your account quota. Free up space or wait for the quota to reset.",
      RATE_LIMITED: "Too many requests in a short time. Wait a moment and try again.",
      INTERNAL_ERROR: "Internal server error. Try again in a moment.",
      QUEUE_FULL: "The run queue is full. Try again later.",
      SERVICE_UNAVAILABLE: "The service is currently unavailable. Try again later.",
    },
    retryAfter: (seconds) => `Try again in ${String(seconds)} s.`,
    retryAfterMinutes: (minutes) =>
      minutes === 1 ? "Try again in 1 minute." : `Try again in ${String(minutes)} minutes.`,
  },
  locale: "en-US",
  i18n: {
    label: "Language",
    pt: { short: "PT", name: "Português (Brasil)" },
    en: { short: "EN", name: "English" },
  },
  theme: {
    summary: "Theme",
    legend: "Interface theme",
    options: { system: "System", light: "Light", dark: "Dark" },
  },
  layout: {
    navLabel: "Main",
    skipToContent: "Skip to content",
    brand: "GoblinShift",
    creditsLink: "Credits",
    footerNavLabel: "Footer",
  },
  pageTitles: {
    acceptTerms: "Accept terms",
  },
  notice: {
    kinds: {
      incident: "Security incident",
      shutdown: "Service shutdown",
      "terms-change": "Terms update",
    },
    regionLabel: (kind) => `Notice: ${kind.toLowerCase()}`,
    dismiss: { visible: "Dismiss", screenReaderOnly: "notice" },
  },
  connection: {
    offline: "You are offline.",
    offlineDetail:
      "The page will resume when your connection returns. Interrupted uploads can be sent again.",
    back: "Back online.",
  },
  home: {
    title: "Batch files, tidied by the workshop goblins.",
    lead: "Pick a recipe to get started.",
    recipesHeading: "Recipes",
    trySample: "Try with a sample",
    orChoose: "or choose a recipe",
    openWorkbench: "Open Workbench",
    openWorkbenchOf: (recipe) => `for ${recipe}`,
    summaries: {
      "csv-janitor":
        "Cleans CSV tables: encoding, whitespace, duplicates, columns, letter case, and filters, without guessing your data.",
      "image-forge":
        "Resizes and converts images in batches while keeping aspect ratio, and generates thumbnails if you want.",
      "downloads-detox":
        "Organizes a messy folder: removes duplicates, sorts by type including PDF, WebP, and GIF, and renames in order.",
      "pdf-press":
        "Merges, splits, or selects PDF pages with a live page map, without opening the file in the browser.",
      "media-mill":
        "Extracts audio from short videos to WAV or FLAC and captures thumbnails, without editing the video.",
    },
  },
  share: {
    title: "Shared files",
    loading: "Reading shared files.",
    received: (names) =>
      `${names.length === 1 ? "1 file received" : `${String(names.length)} files received`}: ${names.join(", ")}.`,
    chooseRecipe: "Choose the recipe for these files.",
    recipesLabel: "Recipes for these files",
    receivedHeading: "Received files",
    receivedHint: "Review the files sent via Share before uploading them.",
    sendReceived: "Send received files",
    discardReceived: "Discard",
    expired: "The shared files expired or were already used. Choose the files again.",
    unavailable:
      "The shared files did not arrive: GoblinShift was not ready to receive them in this browser yet. Choose a recipe and pick the files here.",
  },
  notFound: {
    title: "Page not found",
    lead: "The address may be wrong, or this page is no longer available.",
    backHome: "Back to Workshop",
  },
  routeFailure: {
    title: "Could not open this screen",
    pageTitle: "Error opening screen",
    reload: "Reload page",
    backHome: "Back to Workshop",
  },
  art: {
    castHeading: "The cast",
    stage: {
      label: (name) => `${name} in 3D`,
      hint: "Drag or use the buttons to rotate and tilt. When focused here, arrow keys do the same; Home resets to the initial pose.",
      castLabel: "Choose goblin",
      turnLabel: "Rotate and tilt",
      turnLeft: "Turn left",
      turnRight: "Turn right",
      tiltUp: "Tilt to view from above",
      tiltDown: "Tilt to view from below",
      spin: "Auto-spin",
      reset: "Reset pose",
    },
    goblins: {
      rubia: {
        name: "Rúbia",
        alt: "Rúbia, workshop goblin with red pigtails and a black lace dress.",
      },
      lua: { name: "Lua", alt: "Lua, black-haired goblin wearing a small gold bell collar." },
      nyx: { name: "Nyx", alt: "Nyx, goblin with black hair, pink tips, and a black dress." },
      ferrugem: {
        name: "Ferrugem",
        alt: "Ferrugem, goblin with voluminous orange hair and black leather outfit.",
      },
      jade: {
        name: "Jade",
        alt: "Jade, brown-haired goblin wearing a mustard blouse and jeans.",
      },
      fagulha: {
        name: "Fagulha",
        alt: "Fagulha, curly red-haired goblin wearing a leather corset and black gloves.",
      },
    },
  },
  workbench: {
    title: (recipe) => `Workbench: ${recipe}`,
    systemPresets: {
      title: "Quick presets",
      hint: "Fill in the form; you can adjust anything before running.",
      applied: (name) => `Preset ${name} applied.`,
    },
    olderVersionLoaded: (version) =>
      `Loaded from recipe version ${String(version)} and opened in the current version with the same settings.`,
    backHome: "Workshop",
    filesHeading: "Input files",
    chooseFiles: "Choose files",
    chooseFilesHint:
      "Pick multiple files at once, drop them here, or paste with Ctrl+V (⌘V on Mac).",
    pasted: (count) => (count === 1 ? "1 file pasted." : `${String(count)} files pasted.`),
    pasteTooMany: (count, max) =>
      `You pasted ${String(count)} files; this recipe accepts up to ${String(max)} per run. Nothing was uploaded: paste fewer files at a time.`,
    dropHere: "Drop to add.",
    trySample: "Try with sample file",
    sampleLoading: "Downloading sample…",
    sampleLoaded: (names) => `Sample queued: ${names}.`,
    sampleFailed: "Could not download the sample file. Try again or choose your own files.",
    chooseFolder: "Choose folder",
    folderAdded: (count) =>
      count === 1 ? "1 file added from folder." : `${String(count)} files added from folder.`,
    folderTooBig: (max) =>
      `The folder has more than ${String(max)} files; this recipe accepts up to ${String(max)} per run. Pick a smaller folder or individual files.`,
    folderTooManyEntries:
      "The folder has too many subfolders and entries to read at once. Pick a smaller folder or individual files.",
    pasteCanceled: "Paste canceled: the Workbench is busy.",
    folderEmpty: "The folder has no files to upload.",
    folderSkipped: (count) => `${String(count)} hidden or system file(s) were skipped.`,
    folderUnreadable: (count) =>
      count === 1
        ? "1 item could not be read and was skipped."
        : `${String(count)} items could not be read and were skipped.`,
    filesChosen: (count) =>
      count === 0
        ? "No files chosen"
        : count === 1
          ? "1 file chosen"
          : `${String(count)} files chosen`,
    orderLabel: "Processing order",
    noFilesYet: "The workbench is empty",
    noFilesYetHint:
      "Files appear here in processing order. Choose your files and click Run to start.",
    limitsHint: (maxInputs, maxTotal, maxFile) =>
      [
        maxTotal === null
          ? `Up to ${String(maxInputs)} files per run.`
          : `Up to ${String(maxInputs)} files per run, totaling at most ${maxTotal}.`,
        maxFile === null ? null : `Each file up to ${maxFile}.`,
      ]
        .filter((sentence) => sentence !== null)
        .join(" "),
    parametersHeading: "Parameters",
    run: "Run",
    creatingRun: "Creating run.",
    loadingCatalog: "Loading recipe.",
    recipeUnavailable: "This recipe is currently unavailable. Reload the page or try again later.",
    uploadBoundDropped: "Selected pages depend on the uploaded files; choose them again.",
    upload: {
      waiting: "Queued for upload",
      sending: (percent) => `Uploading: ${String(percent)}%`,
      progressLabel: (name) => `Upload of ${name}`,
      confirming: "Confirming receipt",
      ready: "Uploaded",
      canceled: "Canceled",
      retry: "Upload again",
      remove: "Remove",
      announceReady: (name) => `${name} uploaded.`,
      announceFailed: (name) => `Failed to upload ${name}.`,
      contentErrors: {
        signature_mismatch: "Large files are only accepted if they are MP4, MOV, or WebM video.",
        size_mismatch: "The uploaded file size did not match what was expected. Upload it again.",
      },
    },
    removal: {
      titleOne: (name) => `Remove ${name}?`,
      bodyOne:
        "The file leaves this batch and is deleted from the server. To use it again, pick it once more.",
      titleAll: (count) => `Remove all ${String(count)} files?`,
      bodyAll:
        "All files leave this batch and are deleted from the server. To use them again, pick them once more.",
      confirm: "Remove",
      confirmAll: "Remove all",
      cancel: "Cancel",
      removeAll: "Remove all",
      deletionFailedOne: (name) => `Could not delete ${name} from the server.`,
      deletionFailedMany: (count) => `Could not delete ${String(count)} files from the server.`,
      deletionFailedHintOne:
        "The file is already out of the batch and will not run. If deletion fails, the server automatically cleans it up within 24 hours.",
      deletionFailedHintMany:
        "The files are already out of the batch and will not run. If deletion fails, the server automatically cleans them up within 24 hours.",
      retryDeletion: "Retry deletion",
    },
    serverFieldErrors: {
      missing: "Required field.",
      string_too_short: "Fill in this field.",
      too_short: "Provide at least one item.",
      too_long: "Too many items in this field.",
      string_too_long: "Text exceeds the allowed length.",
      greater_than_equal: "Value is below the allowed minimum.",
      less_than_equal: "Value exceeds the allowed maximum.",
      int_type: "Enter a whole number.",
      bool_type: "Choose yes or no.",
      string_pattern_mismatch: "Value is not in the required format.",
      enum: "Choose one of the options.",
      literal_error: "Choose one of the options.",
      extra_forbidden: "This field is not accepted.",
      fallback: "The server rejected this value. Check the format in the field description.",
    },
    errors: {
      noFiles: "Choose at least one file.",
      uploading: "Wait for file uploads to finish.",
      failedFiles: "Remove or re-upload failed files.",
      tooManyFiles: (max) => `Use at most ${String(max)} files.`,
      tooManyBytes: (total, max) => `Files total ${total}; the maximum per run is ${max}.`,
      fileTooLarge: (name, size, max) =>
        `${name} is ${size}; the maximum per file for this recipe is ${max}.`,
    },
    waitingConnection: "Waiting for connection. The run will start when internet returns.",
    draftRestored: "Your settings were restored. Files must be uploaded again.",
  },
  run: {
    title: "Run",
    loading: "Loading run.",
    notFound:
      "We could not find this run. It may have been removed or expired. Check your runs in History.",
    recipe: "Recipe",
    status: "Status",
    phase: "Phase",
    attempt: "Attempt",
    progress: "Files processed",
    progressValue: (processed, total) => `${String(processed)} of ${String(total)}`,
    queueAhead: "Runs ahead in queue",
    stepsLabel: "Run stages",
    steps: {
      inspecting: "Inspect",
      processing: "Process",
      packaging: "Package",
      finalizing: "Finalize",
    },
    stepDone: "(done)",
    failureReason: "Reason",
    newRun: "New run with this recipe",
    items: {
      heading: "Run files",
      listLabel: "Files, in input order",
      entry: (position) => `File ${String(position)}`,
      summary: (parts) =>
        `${parts.inputs}: ${parts.ok}, ${parts.rejected}, ${parts.duplicates}. ${parts.outputs}.`,
      nouns: {
        inputs: ["file", "files"],
        ok: ["processed", "processed"],
        rejected: ["rejected", "rejected"],
        duplicates: ["duplicate", "duplicates"],
        outputs: ["output file", "output files"],
      },
      statuses: {
        pending: "Pending",
        ok: "Processed",
        rejected: "Rejected",
        duplicate: "Duplicate",
      },
      okWithWarnings: "Processed with warnings",
      unknownStatus: "Unknown status",
      unknownRejection: (code) => `Unknown reason (${code}).`,
      unknownWarning: (code) => `Unknown warning (${code}).`,
      rejections: {
        UNSUPPORTED_FORMAT: "This file format is not accepted by this recipe.",
        UNSUPPORTED_BIT_DEPTH: "This image color depth is not supported.",
        UNSUPPORTED_COLOR_PROFILE:
          "This image color profile is not supported; only sRGB and Display P3 are accepted. Export as sRGB and try again.",
        IMAGE_TOO_LARGE: "The image exceeds 24 megapixels or 8192 px on a side.",
        CSV_STRUCTURE_INVALID:
          "The CSV structure is invalid (quotes, columns, or encoding). Re-save as UTF-8 and try again.",
        FIELD_LIMIT_EXCEEDED: "The table exceeds record, column, or field-size limits.",
        MEDIA_TOO_LARGE:
          "The video exceeds 300 s, 1920 × 1080, or 60 fps, has audio longer than the video, produces too large an output, or took too long to process.",
        AUDIO_LIMIT_EXCEEDED: "The audio track exceeds 48 kHz or 2 channels.",
        AUDIO_STREAM_NOT_FOUND: "The video does not contain the requested audio stream.",
        TRIM_OUT_OF_RANGE: "The trim start is past the end of the video.",
      },
      warnings: {
        CSV_ALL_RECORDS_FILTERED: "Your filters removed all rows from this table.",
        CSV_FORMULA_CELLS:
          "Some cells look like spreadsheet formulas. Open carefully, or enable the tab-prefix guard.",
        CSV_FORMULA_HEADER: "The header contains names that look like spreadsheet formulas.",
        INPUT_NOT_SELECTED: "No pages from this PDF were selected; it was left out of the output.",
        THUMBNAIL_BEFORE_TARGET:
          "There was no video frame at the requested timestamp; the thumbnail uses the previous frame.",
      },
      formulaCells: {
        columnsLabel: "Formula-like cells by column",
        cellsOf: (cells) => `: ${cells}`,
        unnamedColumn: "unnamed column",
        cells: ["cell", "cells"],
        more: (columns) => `and ${columns} more.`,
        columns: ["column", "columns"],
        minusNote:
          "Values starting with “-”, such as negative numbers, are also counted here; many are false positives.",
      },
      notices: {
        IMAGE_P3_CONVERTED: "The image was in Display P3 and was converted to sRGB.",
        AUDIO_RESAMPLED: "The audio was resampled to 48 kHz as required by the format.",
        MEDIA_TRIM_CLAMPED: "The trim end exceeded the video length and was clamped.",
      },
      unknownNotice: (code) => `Unknown notice (${code}).`,
      duplicateOf: (position) =>
        `Identical to file ${String(position)}; did not produce another output.`,
      comparison: {
        label: "Before and after",
        to: "to",
        dimensions: "Dimensions",
        format: "Format",
        size: "Size",
        pdfSize: "Size, uncompressed and compressed",
        records: "Records",
        pages: "Pages",
        audio: "Audio",
        formats: { jpeg: "JPEG", png: "PNG", mpo: "MPO", webp: "WebP", gif: "GIF" },
        codecs: {
          aac: "AAC",
          pcm_s16le: "PCM 16-bit",
          pcm_s16be: "PCM 16-bit",
          pcm_s24le: "PCM 24-bit",
          pcm_s24be: "PCM 24-bit",
          opus: "Opus",
          vorbis: "Vorbis",
          wav: "WAV",
          flac: "FLAC",
          mp3: "MP3",
        },
        sizeSmaller: (percent) => `${percent}% smaller`,
        sizeLarger: (percent) => `${percent}% larger`,
      },
      counts: {
        records_read: ["record read", "records read"],
        filtered_out: ["filtered out", "filtered out"],
        duplicates_removed: ["duplicate removed", "duplicates removed"],
        written: ["written", "written"],
        blank_lines_ignored: ["blank line ignored", "blank lines ignored"],
      },
    },
    cancel: {
      open: "Cancel run",
      title: "Cancel this run?",
      body: "The run stops and publishes no outputs. Your uploaded files stay in your account until they expire.",
      confirm: "Cancel run",
      canceling: "Canceling…",
      keepGoing: "Keep running",
      requested: "Cancellation requested. The run will stop as soon as current work finishes.",
      canceled: "Run canceled.",
      alreadyFinished: "The run had already finished; nothing left to cancel.",
    },
    backToWorkbench: (recipe) => `${recipe} workbench`,
    completion: {
      title: {
        succeeded: "✓ Succeeded",
        succeeded_with_warnings: "! Succeeded with warnings",
        failed: "✕ Failed",
      },
      toggleOff: "Notify when finished",
      toggleOn: "Notifications on",
      blocked:
        "The browser blocked notifications for this site. The tab title still updates when the run finishes.",
      notification: {
        title: {
          succeeded: "Run succeeded",
          succeeded_with_warnings: "Run succeeded with warnings",
          failed: "Run failed",
        },
        body: (recipe, count) => `${recipe} · ${String(count)} ${count === 1 ? "file" : "files"}`,
      },
    },
    flavor: {
      queued: "The goblins will grab this batch as soon as a bench opens up.",
      succeeded: "All set! The goblins finished your batch.",
    },
    statuses: {
      queued: "Queued",
      running: "Running",
      stopping: "Stopping",
      succeeded: "Succeeded",
      succeeded_with_warnings: "Succeeded with warnings",
      canceled: "Canceled",
      failed: "Failed",
    },
    phases: {
      inspecting: "Inspecting inputs",
      processing: "Processing files",
      packaging: "Packaging results",
      finalizing: "Finalizing",
      retry_wait: "Waiting to retry",
    },
    announce: {
      statuses: {
        queued: "Run queued.",
        running: "Run in progress.",
        stopping: "Stopping the run.",
        succeeded: "Run succeeded.",
        succeeded_with_warnings: "Run succeeded with warnings.",
        canceled: "Run canceled.",
        failed: "Run failed.",
      },
      phases: {
        inspecting: "Inspecting inputs.",
        processing: "Processing files.",
        packaging: "Packaging results.",
        finalizing: "Finalizing.",
        retry_wait: "Waiting for another attempt.",
      },
    },
    results: {
      heading: "Results",
      loading: "Loading results.",
      download: (fileName) => `Download ${fileName}`,
      downloadFailed: (reason) => `Could not download the file. ${reason}`,
      otherFiles: "Individual files",
      roles: {
        output: "processed file",
        report: "report",
        manifest: "manifest",
        package: "package with all files",
        preview: "preview",
        source_preview: "source preview",
      },
      empty: "No files to download",
      emptyHint: "This run did not publish any files, or they have already expired.",
      preview: {
        imageAlt: (fileName) => `Preview of ${fileName}`,
        loading: "Loading preview.",
        failed: "Could not load preview.",
        gone: "The preview expired or was deleted.",
        unavailable: {
          expired: "Preview unavailable: the file expired.",
          deleted: "Preview unavailable: the file was deleted.",
          missing: "Preview unavailable: the file is missing.",
        },
        tableCaption: (fileName, rows) =>
          `Sample of ${fileName}: ${rows === 1 ? "1 record" : `${String(rows)} records`}`,
        unnamedColumn: (position, copy) =>
          copy === 1
            ? `Column ${String(position)}`
            : `Column ${String(position)} (${String(copy)})`,
        pagesCaption: (fileName, pages) =>
          `Pages of ${fileName}: ${pages === 1 ? "1 page" : `${String(pages)} pages`}`,
        page: (pageNumber, inputPosition) =>
          `Page ${String(pageNumber)} of file ${String(inputPosition + 1)}`,
        compare: {
          modeLabel: "Comparison mode",
          modes: {
            split: "Split",
            sideBySide: "Side by side",
          },
          beforeBadge: "Before",
          afterBadge: "After",
          beforeAlt: (fileName) => `Original ${fileName}`,
          afterAlt: (fileName) => `Processed ${fileName}`,
          sliderLabel: (fileName) => `Before and after divider for ${fileName}`,
          sliderValueText: (percent) => `${String(percent)}% before`,
          comparisonLabel: (fileName) => `Before and after comparison for ${fileName}`,
        },
      },
      reuse: {
        trigger: "Use in another recipe…",
        menuLabel: (fileName) => `Choose recipe to reuse ${fileName}`,
        loading: "Preparing file for reuse…",
        uploadPreload: {
          loading: "Loading reused file.",
          unavailable:
            "This reused file is no longer available or has expired. Choose another file in the Workbench.",
          notReady: "This file is not ready yet. Try again in a moment.",
          notice: (fileName) => `File ready to use: ${fileName}.`,
        },
      },
      deletedTitle: "Results deleted",
      deletedHint:
        "The output files from this run were deleted. Your uploaded input files are unchanged.",
      missingTitle: "Results missing",
      missingHint:
        "The output files from this run are missing and can no longer be downloaded. Your uploaded input files are unchanged.",
      expiredTitle: "Results expired",
      expiredHint: "The download window for this run has ended.",
      expiredOn: (date) => `Results expired on ${date}.`,
      unavailableTitle: "Results unavailable",
      unavailableHint:
        "The output files from this run are no longer available to download. Your uploaded input files are unchanged.",
      fileExpired: "expired",
      fileExpiredOn: (date) => `expired on ${date}`,
      fileDeleted: "deleted",
      fileMissing: "missing",
      fileUnavailable: "unavailable",
      remove: "Delete now",
      removeTitle: "Delete results from this run?",
      removeBody:
        "Generated files become unavailable to download immediately. Your uploaded inputs are not deleted. This cannot be undone.",
      removeConfirm: "Delete results",
      removeCancel: "Cancel",
      removing: "Deleting results…",
      removed: "Results deleted.",
      removeRunGone: "This run no longer exists; the screen was refreshed.",
      removeNotFinished: "The run has not finished yet; results can only be deleted afterward.",
    },
  },
  recipeFields: {
    invalidOption: "Choose one of the options.",
  },
  csvJanitor: {
    title: "CSV Janitor",
    inputDelimiter: "Input delimiter",
    outputDelimiter: "Output delimiter",
    delimiters: { ",": "Comma (,)", ";": "Semicolon (;)", "\t": "Tab" },
    inputEncoding: "Input encoding",
    inputEncodings: {
      "utf-8": "UTF-8 (default)",
      "windows-1252": "Windows-1252 (Excel on Windows)",
      "latin-1": "Latin-1 (ISO-8859-1)",
    },
    inputEncodingHint:
      "Choose the encoding used when the file was saved; nothing is guessed. If accented characters look garbled, try another.",
    outputBom: "Add UTF-8 BOM for Excel",
    outputBomHint:
      "Helps Excel open accented characters properly. Other tools may show an extra leading character.",
    columnListHint: "One column per line, matching the exact header name.",
    trimColumns: "Columns to trim outer whitespace",
    trimColumnsHint: "Removes spaces from the start and end of values; inner spaces are kept.",
    collapseColumns: "Columns to collapse inner whitespace",
    collapseColumnsHint:
      "Replaces runs of spaces and tabs inside a value with a single space; line breaks are kept.",
    deduplicateBy: "Deduplicate by columns",
    deduplicateByHint: "Keeps the first occurrence. Leave empty to skip deduplication.",
    outputColumns: "Final columns, in order",
    outputColumnsHint: "Leave empty to keep all columns in their original order.",
    formulaGuard: "Spreadsheet formula-like cells",
    formulaGuards: {
      none: "Keep text and only warn",
      tab_prefix: "Prefix with tab (OWASP recommendation)",
    },
    caseRules: "Letter-case rules",
    caseRulesHint: "Converts values in a column to lowercase or uppercase.",
    caseModes: { lower: "Lowercase", upper: "Uppercase" },
    addCaseRule: "Add case rule",
    filters: "Filters",
    filtersHint: "Keeps only records matching all filters, compared as plain text.",
    filterOps: {
      eq: "equals",
      ne: "does not equal",
      contains: "contains",
      is_empty: "is empty",
    },
    addFilter: "Add filter",
    column: (row) => `Column (row ${String(row)})`,
    mode: (row) => `Mode (row ${String(row)})`,
    op: (row) => `Condition (row ${String(row)})`,
    value: (row) => `Value (row ${String(row)})`,
    removeRow: (row) => `Remove row ${String(row)}`,
    inRow: (list, field) => `${list}, ${field.toLocaleLowerCase("en-US")}`,
    errors: {
      columnRequired: "Enter the column name.",
      tooManyColumns: (max) => `Enter at most ${String(max)} columns.`,
      tooManyRows: (max) => `Use at most ${String(max)} rows.`,
    },
  },
  imageForge: {
    title: "Image Forge",
    maxWidth: "Max width, in pixels",
    maxHeight: "Max height, in pixels",
    sideHint: (min, max) => `From ${String(min)} to ${String(max)}. Images are never upscaled.`,
    outputFormat: "Output format",
    outputFormats: {
      preserve: "Keep format (PNG and GIF output PNG; JPEG outputs JPEG; WebP outputs WebP)",
      jpeg: "JPEG",
      png: "PNG",
      webp: "WebP",
    },
    fit: "Fit",
    fitModes: {
      contain: "Fit inside box (preserve aspect ratio)",
      cover: "Fill and crop center",
      pad: "Exact box with padding",
      scale: "Scale by percentage",
    },
    fitHints: {
      cover: "Crops excess edges to fill the box; never upscales.",
      pad: "Padding is transparent in PNG and WebP, and uses the background color in JPEG.",
    },
    scalePercent: "Scale, in %",
    scaleHint: (min, max) => `From ${String(min)} to ${String(max)}.`,
    webpQuality: "WebP quality",
    webpQualityHint: (min, max) => `From ${String(min)} to ${String(max)}.`,
    webpLossless: "Lossless WebP",
    disabledHints: {
      box: "Choose another fit mode to use this field.",
      mode: (mode) => `Choose ${mode} to use this field.`,
      webpOnly: "Applies only with WebP or Keep format output.",
      lossless: "Uncheck Lossless WebP to use this field.",
    },
    jpegQuality: "JPEG quality",
    jpegQualityHint: (min, max) =>
      `From ${String(min)} to ${String(max)}. Applies only to JPEG outputs.`,
    jpegBackground: "JPEG transparency background color",
    jpegBackgroundHint: "In #RRGGBB format, such as #FFFFFF for white.",
    makeThumbnails: "Generate thumbnails",
    makeThumbnailsHint: (box) => `One thumbnail up to ${String(box)} pixels per image.`,
    errors: {
      integerBetween: (min, max) => `Enter a whole number from ${String(min)} to ${String(max)}.`,
      hexColor: "Use #RRGGBB format, such as #FFFFFF.",
    },
  },
  downloadsDetox: {
    title: "Downloads Detox",
    deduplicate: "Remove duplicate files",
    deduplicateHint: "Files with identical contents are kept once, on their first occurrence.",
    groupBy: "Folder organization",
    groupByOptions: {
      kind: "Group by kind (images, documents, tables, text, and archives)",
      none: "Everything in one folder",
    },
    acceptedHint: "Accepts JPEG, PNG, WebP, GIF, PDF, CSV, TXT, and ZIP, detected by content.",
    nameMode: "File naming",
    nameModes: {
      preserve: "Keep original names",
      indexed: "Number in input order",
    },
    namePrefix: "Numbering prefix",
    namePrefixHint: (max) =>
      `Up to ${String(max)} characters. With prefix file, names become file-001, file-002, and so on.`,
    errors: {
      prefixRequired: "Enter a prefix.",
      prefixTooLong: (max) => `Use at most ${String(max)} characters.`,
      prefixSeparator: "The prefix cannot contain / or \\.",
      prefixInvisible: "The prefix cannot contain invisible or control characters.",
      prefixDot: "The prefix cannot start with a dot.",
    },
  },
  pdfPress: {
    title: "PDF Press",
    operation: "What to do with the PDFs",
    operations: {
      merge: "Merge all into one PDF, in list order",
      split: "Split each PDF into parts",
      select: "Build one PDF from selected pages",
    },
    mergeHint:
      "The file order in the list is the order in the final PDF. Use the Move up and Move down buttons to change it.",
    pagesPerDocument: "Pages per part",
    pagesPerDocumentHint: (max) =>
      `From 1 to ${String(max)}. With 1, each page becomes a PDF; with 3, parts have 3 pages and the last may have fewer.`,
    rotation: "Rotate pages",
    rotations: {
      0: "Do not rotate",
      90: "90° clockwise",
      180: "180°",
      270: "90° counterclockwise (270°)",
    },
    compression: "Compression",
    compressions: {
      none: "No compression",
      lossless:
        "Lossless: reorganizes the file and recompresses streams without degrading image quality",
    },
    stripMetadata: "Remove author and annotation dates",
    stripMetadataHint:
      "Title, author, and creator tool from the original document are never copied to the output PDF.",
    select: "Selected pages",
    selectHint: (max) =>
      `Each card selects pages from one PDF, in list order. The same pages can appear more than once. Up to ${String(max)} pages.`,
    selectWaitingFiles: "Upload the PDFs first: each card selects pages from one of them.",
    selectOrder: "Item order",
    addCard: "Add item",
    cardName: (position) => `selection item ${String(position)}`,
    cardTitle: (position) => `${String(position)}.`,
    cardFile: (position) => `PDF for item ${String(position)}`,
    cardPages: (position) => `Pages for item ${String(position)}`,
    cardPagesHint: "Like 1-3, 7, 10- (from 10 to the end)",
    cardRotation: (position) => `Rotate pages for item ${String(position)}`,
    noFileChosen: "Choose a PDF",
    removeCard: (position) => `Remove item ${String(position)}`,
    preview: {
      heading: "Expected page map",
      empty: "The map appears once PDFs are uploaded or pages are selected.",
      allPages: (name) => `${name}, all pages`,
      pages: ["page", "pages"],
      groups: (size, pages) => `parts of ${size} ${pages}, in order`,
      page: (name, page) => `${name}, page ${page}`,
      range: (name, first, last) => `${name}, pages ${String(first)} to ${String(last)}`,
      toEnd: (name, first) => `${name}, from page ${String(first)} to the end`,
      rotated: (angle) => (angle === 0 ? "" : `, rotated ${String(angle)}°`),
      rotatedMany: (angle) => (angle === 0 ? "" : `, rotated ${String(angle)}°`),
      noFile: "No PDF chosen",
    },
    errors: {
      integerBetween: (min, max) => `Enter a whole number from ${String(min)} to ${String(max)}.`,
      chooseFile: "Choose one of the uploaded PDFs.",
      noPages: "Add at least one page.",
      tooManyPages: (max) => `Select at most ${String(max)} pages.`,
      tooManyRanges: (max) => `Use at most ${String(max)} ranges.`,
    },
    ranges: {
      empty: "Enter pages, like 1-3, 7, 10-.",
      invalidPart: (part) => `“${part}” is not a page or range. Use 7, 1-3, or 10-.`,
      emptyPart: "There is a comma without a page after it.",
      startsAtOne: "Pages start at 1.",
      beyondLimit: (page, max) => `Page ${String(page)} exceeds the limit of ${String(max)}.`,
      reversed: (part) => `In range ${part}, the end comes before the start.`,
    },
  },
  mediaMill: {
    title: "Media Mill",
    extractAudio: "Extract audio",
    extractAudioHint: (maxRateKhz, maxChannels) =>
      `One audio track per video, keeping source channels without downmixing. Videos with audio above ${maxRateKhz} kHz or ${String(maxChannels)} channels are rejected.`,
    audioFormat: "Audio format",
    audioFormatHint:
      "Both output 16-bit samples, a declared conversion: FLAC does not restore quality already lost in the video.",
    lossyFormatHint:
      "Lossy: smaller file size, with some audio quality loss. Audio outside 44.1 and 48 kHz is resampled to 48 kHz.",
    opusHint: "Opus always outputs at 48 kHz.",
    audioFormats: {
      wav: "WAV (PCM, uncompressed)",
      flac: "FLAC (lossless compression)",
      mp3: "MP3 (lossy, plays everywhere)",
      aac: "AAC in M4A (lossy, mobile standard)",
      opus: "Opus (lossy, smallest size; outputs at 48 kHz)",
    },
    audioDisabledHint: "Check Extract audio to choose format and track.",
    audioBitrate: "Audio quality, in kbps",
    audioBitrateLosslessHint: "Applies only to MP3, AAC, and Opus.",
    audioBitrateDisabledHint: "Check Extract audio to choose format, quality, and track.",
    trimStart: "Trim start",
    trimStartHint:
      "Leave empty to start at the beginning. Use m:ss like 1:15, or seconds like 75; tenths after decimal, like 1:15.5.",
    trimEnd: "Trim end",
    trimEndHint:
      "Leave empty to go to the end of the video. The trim applies to both audio and thumbnails.",
    audioStreamIndex: "Audio track",
    audioStreamIndexHint: (max) =>
      `Leave empty to use the first audio track of each video. Otherwise enter a number from 0 to ${String(max)}, counting only audio tracks from 0.`,
    thumbnailCount: "Thumbnails",
    thumbnailCountHint: (maxSide) =>
      `JPEGs up to ${String(maxSide)} pixels on the longest side, without upscaling small videos.`,
    thumbnailCounts: {
      0: "None",
      1: "One, at 10% of duration",
      3: "Three, at 10%, 50%, and 90% of duration",
    },
    errors: {
      streamIndex: (max) => `Leave empty or enter a whole number from 0 to ${String(max)}.`,
      noOutput: "Request at least one output: extract audio or choose 1 or 3 thumbnails.",
      trim: (max) => `Use m:ss like 1:15, or seconds like 75. Maximum is ${max}.`,
      trimEndBeforeStart: "Trim end must come after trim start.",
    },
  },
  retention: {
    until: (date) => `Available until ${date}`,
    inHours: (hours) => `automatically deleted in ${String(hours)} h`,
    inMinutes: (minutes) => `automatically deleted in ${String(minutes)} min`,
  },
  history: {
    reuse: "Reuse parameters",
    reuseOf: (recipe, date) => `from ${recipe} run on ${date}`,
    availability: {
      expired: "Results expired",
      unavailable: "Results unavailable",
    },
    reuseLoaded: (date) => `Parameters from run on ${date}.`,
    reuseGone:
      "Parameters for this run are no longer stored (kept for 30 days). Workbench opened with defaults.",
    reuseWrongRecipe:
      "This run belongs to another recipe or an unknown version. Workbench opened with defaults.",
    loadingRun: "Loading run.",
    title: "History",
    navLink: "History",
    filters: "Filters",
    recipe: "Recipe",
    anyRecipe: "All recipes",
    status: "Status",
    anyStatus: "All statuses",
    period: "Period",
    anyPeriod: "Any time",
    periods: { "7d": "Last 7 days", "30d": "Last 30 days", "90d": "Last 90 days" },
    apply: "Apply filters",
    clear: "Clear filters",
    loading: "Loading runs.",
    listLabel: "Runs",
    createdAt: (date) => `Created on ${date}`,
    linkDetail: (date) => `, created on ${date}`,
    loadMore: "Load more",
    loadingMore: "Loading more runs.",
    loadedMore: (count) =>
      count === 1 ? "1 more run in the list." : `${String(count)} more runs in the list.`,
    restarted: "The list restarted from the top because the next page expired.",
    listed: ({ count, filtered, more }) => {
      const scope = filtered ? " with these filters" : "";
      if (count === 0) {
        return filtered ? "No runs match these filters." : "No runs yet.";
      }
      if (more) {
        const latest =
          count === 1 ? "The most recent run" : `The ${String(count)} most recent runs`;
        return `${latest}${scope}; more available to load.`;
      }
      return count === 1 ? `1 run${scope}.` : `${String(count)} runs${scope}.`;
    },
    empty: "No runs yet",
    emptyHint: "Runs appear here after you execute a recipe in the Workbench.",
    goToWorkshop: "Choose a recipe in the Workshop",
    noMatches: "No runs match these filters",
    noMatchesHint: "Change or clear filters to see more runs.",
    recentHeading: "Recent runs",
    recentEmptyHint: "Choose a recipe above to get started.",
    firstTime: { question: "First time here?", link: "Try with a sample file." },
    seeAll: "View full history",
    noMore: "No more runs.",
    endOfList: "End of list.",
  },
  account: {
    signIn: {
      title: "Sign in to GoblinShift",
      lead: "Sign in with a Google or GitHub account. GoblinShift never receives or stores your password.",
      providers: { google: "Sign in with Google", github: "Sign in with GitHub" },
      legal: "By signing in, you agree to the",
      legalTerms: "Terms of Use",
      legalAnd: "and the",
      legalPrivacy: "Privacy Notice",
      alreadyIn: (name) => `You are already signed in as ${name}.`,
      goToAccess: "View your access",
      promptTitle: "Sign in to continue",
      promptBody: "Sign in to upload files and view your runs.",
      reauthTitle: "Sign in again to confirm",
      reauthBody:
        "For security, this action requires a recent login. Sign in again and return here.",
      failed: "Could not sign in. Try again with the same account or the other provider.",
      reauthStale:
        "Google confirmed your account without prompting for a password, so the confirmation is not valid. Sign out of Google in this browser and sign in again.",
      navSignIn: "Sign in",
      navAccess: "Access",
    },
    access: {
      title: "Access",
      loading: "Loading your access.",
      sessionHeading: "Session",
      signedInAs: (name) => `Signed in as ${name}.`,
      accountIdLabel: "Account ID",
      accountIdHint: "Include this ID when writing to privacidade@goblinshift.dev.",
      copyAccountId: "Copy ID",
      accountIdCopied: "ID copied.",
      accountIdCopyFailed: "Could not copy. Select the ID and copy it manually.",
      viaApiKey:
        "This access uses an API key. Sign out, key management, and account deletion work only via browser session.",
      signOut: "Sign out",
      signingOut: "Signing out…",
      signOutAll: "Sign out of all devices",
      signOutAllTitle: "Sign out of all devices?",
      signOutAllBody:
        "All sessions end, including this one, and all API keys on this account are revoked. Scripts using those keys will stop working.",
      signOutAllConfirm: "Sign out everywhere and revoke keys",
      cancel: "Cancel",
    },
    usage: {
      heading: "Usage and quotas",
      runs: "Runs in the last 24 hours",
      inputBytes: "Input bytes in the last 24 hours",
      storage: "Reserved storage",
      ofLimit: (used, limit) => `${used} of ${limit}`,
      atLimit: "At limit",
      resetsAt: (when) => `Daily quota starts freeing up at ${when}.`,
      activeRun: "Active run",
      limitsHeading: "Per-run limits",
      fileBytes: "Per file",
      videoFileBytes: "Per video",
      batchFiles: "Files per run",
      batchBytes: "Per run",
      concurrentUploads: "Concurrent uploads",
    },
    keys: {
      heading: "API keys",
      intro: "Keys let scripts call the API on your behalf with the scopes you choose.",
      guideLink: "How to use your key: API guide",
      loading: "Loading keys.",
      empty: "No API keys",
      emptyHint: "Create a key to call the API from scripts.",
      newKey: "New key",
      formHeading: "New API key",
      choicesKept: "Your selections were kept. Review and create the key.",
      scopes: "Scopes",
      scopeLabels: {
        "files:read": "Read files",
        "files:write": "Upload files",
        "runs:read": "View runs",
        "runs:write": "Create and cancel runs",
        "presets:read": "View presets",
        "presets:write": "Save and delete presets",
      },
      scopesRequired: "Choose at least one scope.",
      days: "Validity, in days",
      daysHint: (min, max) => `From ${String(min)} to ${String(max)} days.`,
      daysInvalid: (min, max) => `Enter a whole number from ${String(min)} to ${String(max)}.`,
      create: "Create key",
      creating: "Creating…",
      cancel: "Cancel",
      tooMany: (active, stored, retentionDays) =>
        `Your account reached the key limit: ${String(active)} active, or ${String(stored)} stored including revoked and expired keys, which are purged ${String(retentionDays)} days after ending.`,
      createdHeading: "Key created",
      createdWarning: "Copy this key now: it will never be shown again, even to us.",
      tokenLabel: "API key",
      copy: "Copy key",
      copied: "Key copied.",
      copyFailed: "Could not copy. Select the field and copy it manually.",
      done: "I copied it",
      listLabel: "Account API keys",
      statuses: { active: "Active", expired: "Expired", revoked: "Revoked" },
      createdAt: (date) => `Created on ${date}`,
      expiresAt: (date) => `Expires on ${date}`,
      expiredAt: (date) => `Expired on ${date}`,
      revokedAt: (date) => `Revoked on ${date}`,
      lastUsed: (date) => `Last used on ${date}`,
      neverUsed: "Never used",
      revoke: "Revoke",
      revokeOf: (publicId) => `key ${publicId}`,
      revokeTitle: (publicId) => `Revoke key ${publicId}?`,
      revokeBody: "Scripts using this key stop working immediately. This cannot be undone.",
      revokeConfirm: "Revoke key",
      revoking: "Revoking key…",
      revoked: (publicId) => `Key ${publicId} revoked.`,
      notFound: "Key not found. It may already be revoked; the list was refreshed.",
    },
    export: {
      heading: "Your data",
      body: "A JSON export of what your account stores: profile, accepted terms, limits and usage, keys and sessions (without secrets), security events, runs, and presets.",
      download: "Download my data (JSON)",
      downloading: "Preparing…",
    },
    deletion: {
      heading: "Delete account",
      body: "Deletion revokes all sessions and keys immediately, cancels any active run, and erases files, outputs, and account data within 24 hours.",
      open: "Delete account…",
      dialogTitle: "Delete your account?",
      dialogBody: "This cannot be undone. To confirm, type the phrase below.",
      phrase: "delete my account",
      phraseLabel: (phrase) => `Type “${phrase}”`,
      phraseMismatch: (phrase) => `The phrase does not match. Type “${phrase}” to confirm.`,
      confirm: "Delete account",
      deleting: "Deleting…",
      cancel: "Cancel",
      doneTitle: "Deletion requested",
      doneBody:
        "Your session has ended and all keys were revoked. Files, outputs, and account data are erased within 24 hours.",
      backHome: "Back to Workshop",
    },
  },
  presets: {
    heading: "Presets",
    loading: "Loading presets.",
    empty: "No saved presets",
    emptyHint: "In the Workbench, “Save preset” stores a recipe's parameters for reuse.",
    listLabel: "Account presets",
    open: "Open in Workbench",
    openOf: (name) => `preset ${name}`,
    remove: "Delete",
    removeOf: (name) => `preset ${name}`,
    removeTitle: (name) => `Delete preset ${name}?`,
    removeBody: "Runs created with it remain unchanged. This cannot be undone.",
    removeConfirm: "Delete preset",
    removing: "Deleting preset…",
    cancel: "Cancel",
    removed: (name) => `Preset ${name} deleted.`,
    changedElsewhere:
      "The preset changed in another tab or device. The list was refreshed; review before deleting.",
    rename: "Rename",
    renameOf: (name) => `preset ${name}`,
    renameTitle: (name) => `Rename preset ${name}`,
    renameLabel: "New name",
    renameConfirm: "Rename",
    renaming: "Renaming…",
    renamed: (name) => `Preset renamed to ${name}.`,
    nameTaken: "A preset with that name already exists.",
    changedElsewhereRename:
      "The preset changed in another tab or device. The list was refreshed; check and try again.",
    update: "Update preset",
    updateOf: (name) => name,
    updateTitle: (name) => `Update preset ${name}?`,
    updateBody: "The form's current parameters replace the preset's. Past runs remain unchanged.",
    updating: "Updating…",
    updated: (name) => `Preset ${name} updated.`,
    changedElsewhereUpdate:
      "The preset changed in another tab or device. Reopen it from the Workshop to see the latest version.",
    updatedAt: (date) => `Updated on ${date}`,
    save: "Save preset",
    saveTitle: "Save parameters as preset",
    saveBody: "Only this recipe's parameters are saved in the preset; files are not.",
    nameLabel: "Preset name",
    nameHint: "Up to 100 characters, unique among your account's presets.",
    nameRequired: "Give the preset a name.",
    nameTooLong: "Use up to 100 characters.",
    nameRejected: "Remove invisible or control characters from the name.",
    saving: "Saving…",
    saved: (name) => `Preset ${name} saved.`,
    saveConflict: "A preset with that name already exists, or your account reached 100 presets.",
    invalidParameters: "Fix parameter errors before saving the preset.",
    loadingPreset: "Loading preset.",
    loaded: (name) => `Parameters from preset ${name}.`,
    wrongRecipe:
      "This preset belongs to another recipe or an unknown version. Workbench opened with defaults.",
  },
  apiGuide: {
    title: "Using the API with a key",
    intro:
      "The web interface uses the exact same API that scripts can call. With an API key, your script uploads files, creates runs, tracks progress, and downloads results.",
    docsLink: "Open interactive documentation",
    openApiLink: "Download OpenAPI spec",
    beforeHeading: "Before you start",
    before: [
      "Create a key with only the scopes your script needs. The secret is shown once at creation.",
      "Store the key in an environment variable outside source code and git: `read -rs GS_API_KEY && export GS_API_KEY`.",
      "Your account must have accepted the current Terms of Use; otherwise the API returns `403` with `TERMS_NOT_ACCEPTED`.",
      "The examples use `curl` and `jq`, plus a `clientes.csv` file in the current directory.",
    ],
    createKeyLink: "Create a key in Access",
    scopesHeading: "Scopes",
    scopesCaption: "Key scopes",
    scopeColumns: { scope: "Scope", allows: "Allows", routes: "Routes" },
    scopes: [
      {
        scope: "files:write",
        allows: "Upload and delete files",
        routes:
          "POST /uploads, PUT /uploads/{id}/content, DELETE /uploads/{id}, DELETE /runs/{id}/artifacts",
      },
      {
        scope: "files:read",
        allows: "Inspect uploads and download results",
        routes: "GET /uploads/{id}, GET /artifacts/{id}, GET /artifacts/{id}/download",
      },
      {
        scope: "runs:write",
        allows: "Create and cancel runs",
        routes: "POST /runs, POST /runs/{id}/cancel",
      },
      {
        scope: "runs:read",
        allows: "Track runs and list results",
        routes: "GET /runs, GET /runs/{id}, GET /runs/{id}/results",
      },
    ],
    scopesNote:
      "`GET /catalog` and `GET /me` accept any valid key. Managing API keys, deleting your account, and accepting terms require a browser session.",
    stepsHeading: "Step by step",
    scopeOfStep: (scope) => `Scope: ${scope}`,
    commandOf: (title) => `Command: ${title}`,
    steps: {
      intent: {
        title: "Request an upload intent",
        body: "Send the name and byte size of each file, up to 100 per request. The response returns each upload's `id` in order along with upload instructions in `content`.",
      },
      content: {
        title: "Upload the file content",
        body: "Use `content.method`, `content.url`, and `content.headers` as returned; the command below reflects current defaults. Interrupted uploads cannot be resumed: request a new intent.",
      },
      run: {
        title: "Create the run",
        body: "Generate `Idempotency-Key` once per intended run. If the response is lost, retry with the same key and body: the API returns the existing run instead of creating a duplicate. Recipe parameters and defaults live in `GET /catalog`.",
      },
      poll: {
        title: "Poll status",
        body: "Poll until `status` is terminal (`succeeded`, `succeeded_with_warnings`, `failed`, or `canceled`), respecting `Retry-After` on each response. Branch only on `status`; phase and attempt are informational.",
      },
      results: {
        title: "List results",
        body: "Role `package` is the ZIP with everything; `output`, `report`, and `manifest` are available individually. Results stay available for 48 hours after completion.",
      },
      download: {
        title: "Download",
        body: "Downloads stream over an authenticated response; `-OJ` saves with the filename sent by the server.",
      },
    },
    limitsHeading: "Limits",
    limits: [
      "One non-terminal run per account: starting another before the active one finishes returns `409` with `ACTIVE_RUN_LIMIT`.",
      "`429` and `503` include `Retry-After`: wait that duration before retrying.",
      "Upload and download at most two files concurrently; beyond that the API returns `429`.",
      "Per-recipe limits (files, bytes, formats) are in `GET /catalog`; account quotas and usage are in `GET /me`.",
      "Uploads not attached to a run expire after 24 hours; results expire 48 hours after completion.",
      "`Idempotency-Key` must be 16 to 64 characters of letters, digits, `-`, and `_`, and stays valid for 24 hours.",
    ],
    errorsHeading: "Errors",
    errors:
      "Every error response is `application/problem+json` with a stable `code` and `request_id`. Branch on `code`, never on message text, and include `request_id` when asking for help.",
    cliHeading: "Quickstart with the gs CLI",
    cliIntro:
      "To automate runs without writing `curl` commands, use the public `gs` CLI. It talks to `/api/v1` using `GS_API_KEY` (required for `run`, `status`, `download`, and `reuse`) and `GS_API_URL` (defaults to `https://goblinshift.dev`). Pass `--json` for structured output.",
    cliCommandLabel: "gs CLI commands",
    cliCommands: [
      { command: "gs recipes", summary: "Lists available recipes and their parameters." },
      {
        command: "gs run --wait --out",
        summary: "Uploads inputs, starts a run, waits for completion, and downloads outputs.",
      },
      { command: "gs status", summary: "Checks the status and progress of an existing run." },
      {
        command: "gs download",
        summary: "Downloads individual artifacts or the full package from a run.",
      },
      {
        command: "gs reuse",
        summary: "Reuses an output artifact as a new input upload without re-uploading bytes.",
      },
    ],
  },
  terms: {
    acceptTitle: "Terms of Use",
    acceptLead: (version) =>
      `To continue, read and accept version ${version} of the Terms of Use and Privacy Notice. By accepting, you confirm you are 18 or older.`,
    readTerms: "Read Terms of Use",
    readPrivacy: "Read Privacy Notice",
    accept: "Accept and continue",
    accepting: "Accepting…",
    versionChanged:
      "The terms version changed while you were reading. Review the new version and accept again.",
    alreadyAccepted: (version) => `You already accepted version ${version} of the terms.`,
    continue: "Continue",
    signOut: "Decline, sign out",
    loading: "Loading terms.",
    requiredTitle: "Accept the terms to continue",
    requiredBody: "The Terms of Use have changed. Read and accept the new version to continue.",
    goToAccept: "Read and accept terms",
  },
  credits: {
    title: "Credits",
    artHeading: "The goblins",
    art: {
      cast: {
        before:
          "Rúbia, Fagulha, Ferrugem, Jade, Lua, and Nyx make up the workshop cast. Renders, cutouts, and optimization use Blender and glTF Transform. Usage terms for the illustrations and 3D models are in the ",
        link: "art license registry",
        after: ".",
      },
      license: {
        before: "The selection, render, and editing contributions are licensed under ",
        link: "CC BY 4.0",
        after:
          ", excluding Jade, Fagulha, and the brand. This license grants no rights over third-party content and does not warrant copyright protection or exclusivity over source files.",
      },
    },
    brandHeading: "The brand",
    brand: [
      "The header emblem and workshop seal depict Rúbia. The tab icon uses a custom SVG version.",
      "The GoblinShift name, emblem, seal, and character names are not licensed and may not be used in any way that suggests affiliation or endorsement.",
    ],
    sealAlt:
      "GoblinShift workshop seal: goblin Rúbia with red pigtails and a wrench on her shoulder.",
    fontsHeading: "Fonts",
    fonts:
      "Bricolage Grotesque and Atkinson Hyperlegible, self-hosted under the SIL Open Font License 1.1.",
  },
  status: {
    title: "Service status",
    footerLink: "Service status",
    rows: { api: "API", processing: "Processing", queue: "Queue" },
    api: { up: "Operational", down: "Down" },
    processing: { normal: "Normal", slow: "Slow", stalled: "Stalled" },
    queue: { free: "Free", busy: "Busy", full: "Full" },
    unknown: "Unavailable",
    loading: "Checking service status…",
    checkedAt: (time) => `Checked at ${time}`,
    sameServer:
      "This page runs on the same server as GoblinShift: if the whole server goes down, this page goes down with it.",
  },
  legal: {
    termsTitle: "Terms of Use",
    privacyTitle: "Privacy Notice",
    accessibilityTitle: "Accessibility",
    outlineTitle: "Contents",
    tableOfColumns: (columns) => {
      const named = columns.filter((column) => column.trim() !== "");
      return named.length === 0 ? "Table" : `Table: ${named.join(", ")}`;
    },
    repeatedTable: (caption, position) => `${caption} (table ${String(position)})`,
    portugueseBindingNotice:
      "The legally binding Terms of Use and Privacy Notice (v6) are in Portuguese. The Portuguese document below is the authoritative version.",
  },
};
