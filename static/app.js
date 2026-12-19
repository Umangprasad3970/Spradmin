(() => {
  const dropzone = document.getElementById("dropzone");
  const fileInput = document.getElementById("fileInput");
  const dropzoneEmpty = document.getElementById("dropzoneEmpty");
  const dropzoneSelected = document.getElementById("dropzoneSelected");
  const imagePreview = document.getElementById("imagePreview");
  const pdfBadge = document.getElementById("pdfBadge");
  const fileNameEl = document.getElementById("fileName");
  const fileSizeEl = document.getElementById("fileSize");
  const clearFileBtn = document.getElementById("clearFileBtn");

  const customPrompt = document.getElementById("customPrompt");
  const resetPromptBtn = document.getElementById("resetPromptBtn");
  const modelSelect = document.getElementById("modelSelect");
  const sectionsSelect = document.getElementById("sectionsSelect");
  const apiKeyInput = document.getElementById("apiKeyInput");
  const apiKeyDetails = document.getElementById("apiKeyDetails");
  const systemRulesPreview = document.getElementById("systemRulesPreview");
  const apiStatusBadge = document.getElementById("apiStatusBadge");

  const extractBtn = document.getElementById("extractBtn");
  const extractBtnText = document.getElementById("extractBtnText");
  const errorBanner = document.getElementById("errorBanner");

  const outputText = document.getElementById("outputText");
  const outputFileLabel = document.getElementById("outputFileLabel");
  const copyBtn = document.getElementById("copyBtn");
  const downloadBtn = document.getElementById("downloadBtn");
  const loadingOverlay = document.getElementById("loadingOverlay");

  const statsBar = document.getElementById("statsBar");
  const statPages = document.getElementById("statPages");
  const statSections = document.getElementById("statSections");
  const statLines = document.getElementById("statLines");
  const statWords = document.getElementById("statWords");
  const statChars = document.getElementById("statChars");
  const statModel = document.getElementById("statModel");
  const statTime = document.getElementById("statTime");

  const eventLogList = document.getElementById("eventLogList");
  const logCountBadge = document.getElementById("logCountBadge");
  const clearLogBtn = document.getElementById("clearLogBtn");
  const downloadLogBtn = document.getElementById("downloadLogBtn");

  let selectedFile = null;
  let lastExtractedFilename = "extracted.txt";
  let previewObjectUrl = null;
  const logHistory = [];

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function nowTime() {
    return new Date().toTimeString().slice(0, 8);
  }

  function addLog(level, message, timestamp) {
    const ts = timestamp || nowTime();
    const normLevel = ["info", "success", "warn", "error"].includes(level) ? level : "info";
    logHistory.push(`[${ts}] [${normLevel.toUpperCase()}] ${message}`);
    logCountBadge.textContent = String(logHistory.length);

    const row = document.createElement("div");
    row.className = "log-entry";

    const timeSpan = document.createElement("span");
    timeSpan.className = "log-time";
    timeSpan.textContent = ts;

    const badge = document.createElement("span");
    badge.className = `log-badge log-${normLevel}`;
    badge.textContent = normLevel;

    const msgSpan = document.createElement("span");
    msgSpan.className = "log-msg";
    msgSpan.textContent = message;

    row.append(timeSpan, badge, msgSpan);
    eventLogList.appendChild(row);
    eventLogList.scrollTop = eventLogList.scrollHeight;
  }

  function showError(message) {
    errorBanner.textContent = message;
    errorBanner.classList.remove("hidden");
  }

  function clearError() {
    errorBanner.textContent = "";
    errorBanner.classList.add("hidden");
  }

  function setSelectedFile(file) {
    clearError();
    if (previewObjectUrl) {
      URL.revokeObjectURL(previewObjectUrl);
      previewObjectUrl = null;
    }

    selectedFile = file;
    if (!file) {
      dropzoneEmpty.classList.remove("hidden");
      dropzoneSelected.classList.add("hidden");
      imagePreview.classList.add("hidden");
      pdfBadge.classList.add("hidden");
      extractBtn.disabled = true;
      addLog("info", "Cleared selected file.");
      return;
    }

    fileNameEl.textContent = file.name;
    fileSizeEl.textContent = formatBytes(file.size);
    dropzoneEmpty.classList.add("hidden");
    dropzoneSelected.classList.remove("hidden");

    const isPdf = file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
    if (isPdf) {
      imagePreview.classList.add("hidden");
      pdfBadge.classList.remove("hidden");
    } else {
      pdfBadge.classList.add("hidden");
      previewObjectUrl = URL.createObjectURL(file);
      imagePreview.src = previewObjectUrl;
      imagePreview.classList.remove("hidden");
    }

    extractBtn.disabled = false;
    addLog("info", `Selected file: "${file.name}" (${formatBytes(file.size)})`);
  }

  async function checkHealth() {
    addLog("info", "Checking local server health...");
    try {
      const res = await fetch("/api/health");
      if (!res.ok) throw new Error("Health check failed");
      const data = await res.json();

      if (data.system_rules) {
        systemRulesPreview.textContent = data.system_rules;
      }
      if (data.default_model) {
        modelSelect.value = data.default_model;
      }

      if (data.api_key_configured) {
        apiStatusBadge.textContent = "Local Server Ready (GEMINI_API_KEY set)";
        apiStatusBadge.className = "status-pill status-ok";
        addLog("success", `Local server ready (default model: ${data.default_model})`);
      } else {
        apiStatusBadge.textContent = "API Key Needed (.env or Override)";
        apiStatusBadge.className = "status-pill status-warn";
        apiKeyDetails.open = true;
        addLog("warn", "GEMINI_API_KEY not found in .env — use API Key Override or add to .env.");
      }
    } catch {
      apiStatusBadge.textContent = "Local Server Offline";
      apiStatusBadge.className = "status-pill status-warn";
      addLog("error", "Local server health check failed.");
    }
  }

  // Dropzone events
  dropzone.addEventListener("click", (e) => {
    if (e.target === clearFileBtn) return;
    fileInput.click();
  });

  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });

  fileInput.addEventListener("change", () => {
    if (fileInput.files && fileInput.files[0]) {
      setSelectedFile(fileInput.files[0]);
    }
  });

  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("drag-over");
  });

  dropzone.addEventListener("dragleave", () => {
    dropzone.classList.remove("drag-over");
  });

  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("drag-over");
    if (e.dataTransfer?.files && e.dataTransfer.files[0]) {
      setSelectedFile(e.dataTransfer.files[0]);
    }
  });

  clearFileBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    fileInput.value = "";
    setSelectedFile(null);
  });

  // Prompt & control events
  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const snippet = chip.getAttribute("data-snippet") || "";
      const current = customPrompt.value.trim();
      customPrompt.value = current ? `${current}\n${snippet}` : snippet;
      customPrompt.focus();
      addLog("info", `Applied prompt preset: "${chip.textContent.trim()}"`);
    });
  });

  resetPromptBtn.addEventListener("click", () => {
    customPrompt.value = "";
    customPrompt.focus();
    addLog("info", "Cleared custom prompt instructions.");
  });

  modelSelect.addEventListener("change", () => {
    addLog("info", `Changed Gemini model to ${modelSelect.value}`);
  });

  sectionsSelect.addEventListener("change", () => {
    addLog("info", `Changed section division mode to "${sectionsSelect.options[sectionsSelect.selectedIndex].text}"`);
  });

  // Persist optional API key only in current tab sessionStorage
  const savedKey = sessionStorage.getItem("gemini_api_key_override");
  if (savedKey) apiKeyInput.value = savedKey;
  apiKeyInput.addEventListener("input", () => {
    sessionStorage.setItem("gemini_api_key_override", apiKeyInput.value.trim());
  });

  // Streamed extraction with live event logs
  extractBtn.addEventListener("click", async () => {
    if (!selectedFile) return;
    clearError();

    extractBtn.disabled = true;
    extractBtnText.textContent = "Extracting…";
    loadingOverlay.classList.remove("hidden");
    copyBtn.disabled = true;
    downloadBtn.disabled = true;

    addLog("info", `Uploading "${selectedFile.name}" to local server...`);

    const formData = new FormData();
    formData.append("file", selectedFile);
    formData.append("custom_prompt", customPrompt.value);
    formData.append("model", modelSelect.value);
    formData.append("sections_mode", sectionsSelect.value);
    if (apiKeyInput.value.trim()) {
      formData.append("api_key", apiKeyInput.value.trim());
    }

    try {
      const res = await fetch("/api/extract-stream", {
        method: "POST",
        body: formData,
      });

      if (!res.ok || !res.body) {
        let detail = "Extraction failed.";
        try {
          const errData = await res.json();
          detail = errData.detail || detail;
        } catch {
          // ignore non-json error
        }
        throw new Error(detail);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finalData = null;

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() || "";

        for (const line of lines) {
          if (!line.trim()) continue;
          const evt = JSON.parse(line);
          if (evt.type === "log") {
            addLog(evt.level, evt.message, evt.timestamp);
          } else if (evt.type === "error") {
            throw new Error(evt.detail || "Extraction failed.");
          } else if (evt.type === "result") {
            finalData = evt.data;
          }
        }
      }

      if (!finalData) {
        throw new Error("Stream ended without an extraction result.");
      }

      outputText.value = finalData.text ?? "";
      lastExtractedFilename = finalData.filename || "extracted.txt";
      outputFileLabel.textContent = lastExtractedFilename;

      statPages.textContent = String(finalData.page_count ?? 1);
      statSections.textContent = String(finalData.section_count ?? 1);
      statLines.textContent = String(finalData.line_count ?? 0);
      statWords.textContent = String(finalData.word_count ?? 0);
      statChars.textContent = String(finalData.char_count ?? 0);
      statModel.textContent = finalData.model || modelSelect.value;
      statTime.textContent = `${finalData.elapsed_seconds ?? 0}s`;
      statsBar.classList.remove("hidden");

      const hasText = outputText.value.length > 0;
      copyBtn.disabled = !hasText;
      downloadBtn.disabled = !hasText;
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Unexpected error occurred.";
      addLog("error", msg);
      showError(msg);
    } finally {
      loadingOverlay.classList.add("hidden");
      extractBtn.disabled = !selectedFile;
      extractBtnText.textContent = "Extract Exact Text";
    }
  });

  // Copy to clipboard
  copyBtn.addEventListener("click", async () => {
    if (!outputText.value) return;
    await navigator.clipboard.writeText(outputText.value);
    addLog("success", `Copied ${outputText.value.length} characters to clipboard.`);
    const prev = copyBtn.textContent;
    copyBtn.textContent = "Copied!";
    setTimeout(() => {
      copyBtn.textContent = prev;
    }, 1500);
  });

  // Download final .txt file
  downloadBtn.addEventListener("click", () => {
    if (!outputText.value) return;
    const blob = new Blob([outputText.value], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = lastExtractedFilename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    addLog("success", `Downloaded final text file: "${lastExtractedFilename}"`);
  });

  // Log actions
  clearLogBtn.addEventListener("click", () => {
    logHistory.length = 0;
    eventLogList.innerHTML = "";
    logCountBadge.textContent = "0";
  });

  downloadLogBtn.addEventListener("click", () => {
    if (logHistory.length === 0) return;
    const blob = new Blob([logHistory.join("\n") + "\n"], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "extraction_events.log";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  });

  checkHealth();
})();
