(function () {
  "use strict";

  const API_BASE = (function () {
    if (window.location.protocol === "file:") {
      return "http://localhost:8000/api/v1";
    }
    return window.location.origin + "/api/v1";
  })();

  // Admin routes — keep these in sync with backend/main.py.
  const ADMIN_LOGIN_URL = "/admin/login";
  const ADMIN_HOME_URL = "/admin/dashboard";

  // --------------------- cookie + csrf helpers -------------------------

  function readCookie(name) {
    const cookies = document.cookie ? document.cookie.split(";") : [];
    for (const raw of cookies) {
      const [key, ...rest] = raw.trim().split("=");
      if (key === name) return decodeURIComponent(rest.join("="));
    }
    return null;
  }

  async function api(path, options) {
    const opts = Object.assign({ method: "GET", credentials: "include" }, options || {});
    opts.headers = Object.assign(
      { Accept: "application/json" },
      options && options.headers ? options.headers : {}
    );
    const csrf = readCookie("hr_csrf");
    if (csrf && ["POST", "PATCH", "DELETE"].includes(opts.method.toUpperCase())) {
      opts.headers["X-CSRF-Token"] = csrf;
    }
    if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const response = await fetch(API_BASE + path, opts);
    if (response.status === 204) return null;
    const text = await response.text();
    let body = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch (_) {
      body = { detail: text };
    }
    if (!response.ok) {
      const err = new Error(extractError(body, response.status));
      err.status = response.status;
      err.body = body;
      throw err;
    }
    return body;
  }

  function extractError(body, status) {
    if (!body) return "HTTP " + status;
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail.map((d) => d.msg || JSON.stringify(d)).join(", ");
    }
    if (typeof body.detail === "object" && body.detail.message) return body.detail.message;
    return body.detail ? JSON.stringify(body.detail) : "Request failed";
  }

  // --------------------- DOM helpers (safe by default) -----------------

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const key of Object.keys(attrs)) {
        if (key === "className") node.className = attrs[key];
        else if (key === "dataset") {
          for (const dk of Object.keys(attrs.dataset)) node.dataset[dk] = attrs.dataset[dk];
        } else if (key.startsWith("on") && typeof attrs[key] === "function") {
          node.addEventListener(key.slice(2).toLowerCase(), attrs[key]);
        } else if (key === "html") {
          // never used — kept here as a guarded escape hatch we don't support.
          throw new Error("html attribute disabled — use children");
        } else {
          node.setAttribute(key, attrs[key]);
        }
      }
    }
    if (children !== undefined && children !== null) {
      if (!Array.isArray(children)) children = [children];
      for (const child of children) {
        if (child === null || child === undefined || child === false) continue;
        if (typeof child === "string" || typeof child === "number") {
          node.appendChild(document.createTextNode(String(child)));
        } else {
          node.appendChild(child);
        }
      }
    }
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function setFeedback(target, type, message) {
    target.className = "feedback show " + type;
    target.textContent = message;
  }

  function clearFeedback(target) {
    target.className = "feedback";
    target.textContent = "";
  }

  function formatDate(value) {
    if (!value) return "—";
    const d = new Date(value);
    if (Number.isNaN(d.valueOf())) return "—";
    return d.toLocaleString();
  }

  function formatBytes(bytes) {
    if (!bytes) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    let v = bytes;
    let i = 0;
    while (v >= 1024 && i < units.length - 1) {
      v /= 1024;
      i += 1;
    }
    return v.toFixed(v >= 10 || i === 0 ? 0 : 1) + " " + units[i];
  }

  function fileTypeLabel(mime) {
    const map = {
      "application/pdf": "PDF",
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "DOCX",
      "application/msword": "DOC",
      "text/plain": "TXT",
    };
    return map[mime] || "—";
  }

  function isAdmin(user) {
    return !!user && (user.is_superuser || (user.permissions || []).includes("documents:read"));
  }

  // --------------------- admin login page ------------------------------

  async function initLogin() {
    const form = document.getElementById("login-form");
    const feedback = document.getElementById("feedback");
    const submit = document.getElementById("submit-btn");
    const forgotLink = document.getElementById("forgot-link");
    const forgotPanel = document.getElementById("forgot-panel");
    const forgotForm = document.getElementById("forgot-form");

    // If an admin session is still alive, jump straight to the dashboard.
    try {
      const me = await api("/auth/me");
      if (isAdmin(me)) {
        window.location.replace(ADMIN_HOME_URL);
        return;
      }
    } catch (_) {
      // not signed in → show the form
    }

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      clearFeedback(feedback);
      const email = form.email.value.trim();
      const password = form.password.value;
      const remember = document.getElementById("remember").checked;
      submit.disabled = true;
      submit.textContent = "Signing in…";
      try {
        const result = await api("/auth/login", {
          method: "POST",
          body: { email, password, remember_me: remember },
        });
        if (!isAdmin(result.user)) {
          setFeedback(feedback, "error", "Your account does not have admin access.");
          await api("/auth/logout", { method: "POST" }).catch(() => {});
          return;
        }
        window.location.replace(ADMIN_HOME_URL);
      } catch (err) {
        setFeedback(feedback, "error", err.message || "Sign in failed");
      } finally {
        submit.disabled = false;
        submit.textContent = "Sign in";
      }
    });

    forgotLink.addEventListener("click", (event) => {
      event.preventDefault();
      forgotPanel.hidden = !forgotPanel.hidden;
      if (!forgotPanel.hidden) {
        document.getElementById("forgot-email").value = form.email.value;
      }
    });

    forgotForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      clearFeedback(feedback);
      const email = forgotForm["forgot-email"].value.trim();
      try {
        const res = await api("/auth/forgot-password", {
          method: "POST",
          body: { email },
        });
        let msg = "If the account exists, a reset link has been sent.";
        if (res && res.debug_token) {
          msg += " (Dev token: " + res.debug_token + ")";
        }
        setFeedback(feedback, "success", msg);
      } catch (err) {
        setFeedback(feedback, "error", err.message);
      }
    });
  }

  // --------------------- admin dashboard SPA ---------------------------

  const State = {
    user: null,
    docPage: { offset: 0, limit: 20, search: "", mime: "", status: "" },
    auditPage: { offset: 0, limit: 50, action: "" },
    chatLogPage: { offset: 0, limit: 50, search: "", session: "", from: "", to: "" },
  };

  // Map between admin URL slugs and internal SPA view names.
  const PATH_TO_VIEW = {
    dashboard: "dashboard",
    documents: "documents",
    upload: "upload",
    "chat-history": "chat-history",
    activity: "audit",
    settings: "settings",
  };
  const VIEW_TO_PATH = {
    dashboard: "dashboard",
    documents: "documents",
    upload: "upload",
    "chat-history": "chat-history",
    audit: "activity",
    settings: "settings",
  };

  function viewFromLocation() {
    const parts = window.location.pathname.split("/").filter(Boolean); // ["admin", "documents"]
    const slug = parts[1] || "dashboard";
    return PATH_TO_VIEW[slug] || "dashboard";
  }

  async function initDashboard() {
    try {
      State.user = await api("/auth/me");
    } catch (_) {
      window.location.replace(ADMIN_LOGIN_URL);
      return;
    }
    if (!isAdmin(State.user)) {
      await api("/auth/logout", { method: "POST" }).catch(() => {});
      window.location.replace(ADMIN_LOGIN_URL);
      return;
    }

    document.getElementById("user-email").textContent = State.user.email;
    bindNav();
    bindLogout();
    bindDocuments();
    bindUpload();
    bindChatHistory();
    bindAudit();
    bindSettings();

    window.addEventListener("popstate", () => switchView(viewFromLocation(), { push: false }));
    await switchView(viewFromLocation(), { push: false });
  }

  function bindNav() {
    const nav = document.getElementById("nav");
    nav.addEventListener("click", async (event) => {
      const target = event.target.closest("button[data-view]");
      if (!target) return;
      switchView(target.dataset.view);
    });
    document.getElementById("open-upload").addEventListener("click", () => switchView("upload"));
    document.getElementById("refresh-dashboard").addEventListener("click", renderDashboard);
  }

  async function switchView(name, options) {
    const push = !options || options.push !== false;
    document
      .querySelectorAll("#nav button[data-view]")
      .forEach((btn) => btn.classList.toggle("active", btn.dataset.view === name));
    document
      .querySelectorAll(".view")
      .forEach((view) => (view.hidden = view.id !== "view-" + name));
    if (push) {
      const slug = VIEW_TO_PATH[name] || "dashboard";
      const url = "/admin/" + slug;
      if (window.location.pathname !== url) {
        window.history.pushState({ view: name }, "", url);
      }
    }
    if (name === "dashboard") await renderDashboard();
    if (name === "documents") await renderDocuments();
    if (name === "chat-history") await renderChatHistory();
    if (name === "audit") await renderAudit();
  }

  function bindLogout() {
    document.getElementById("logout-btn").addEventListener("click", async () => {
      try {
        await api("/auth/logout", { method: "POST" });
      } catch (_) {}
      window.location.replace(ADMIN_LOGIN_URL);
    });
  }

  // --------------------- dashboard -------------------------------------

  async function renderDashboard() {
    const grid = document.getElementById("stat-grid");
    clear(grid);
    grid.appendChild(loadingCard());
    try {
      const stats = await api("/admin/dashboard/stats");
      clear(grid);
      grid.append(
        statCard("Total documents", stats.total_documents),
        statCard("Total uploads", stats.total_uploads),
        statCard("Active documents", stats.active_documents),
        statCard("Total chat queries", stats.total_chat_queries),
        statCard("Total chunks", stats.total_chunks),
        statCard("Last upload", formatDate(stats.last_upload_at))
      );
    } catch (err) {
      clear(grid);
      grid.appendChild(errorCard(err));
    }

    const recent = document.getElementById("recent-uploads");
    clear(recent);
    recent.appendChild(loadingRow());
    try {
      const docs = await api("/documents?limit=5&offset=0");
      clear(recent);
      if (!docs.items.length) {
        recent.appendChild(emptyState("No documents yet", "Upload a policy file to populate the knowledge base."));
        return;
      }
      const table = el("div", { className: "table-wrapper" }, [renderDocumentsTable(docs.items, { compact: true })]);
      recent.appendChild(table);
    } catch (err) {
      clear(recent);
      recent.appendChild(errorCard(err));
    }
  }

  function statCard(label, value) {
    return el("div", { className: "stat-card" }, [
      el("div", { className: "stat-label" }, label),
      el("div", { className: "stat-value" }, value === null || value === undefined ? "—" : String(value)),
    ]);
  }

  function loadingCard() {
    return el("div", { className: "card" }, [el("span", { className: "spinner" }), "Loading…"]);
  }

  function loadingRow() {
    return el("div", { className: "empty-state" }, [el("span", { className: "spinner" }), "Loading…"]);
  }

  function errorCard(err) {
    return el("div", { className: "feedback show error" }, err.message || "Request failed");
  }

  function emptyState(title, body) {
    return el("div", { className: "empty-state" }, [el("strong", null, title), document.createTextNode(body)]);
  }

  // --------------------- documents -------------------------------------

  function bindDocuments() {
    const search = document.getElementById("documents-search");
    const mime = document.getElementById("documents-mime");
    const status = document.getElementById("documents-status");
    let timer;
    search.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        State.docPage.offset = 0;
        State.docPage.search = search.value.trim();
        renderDocuments();
      }, 250);
    });
    mime.addEventListener("change", () => {
      State.docPage.offset = 0;
      State.docPage.mime = mime.value;
      renderDocuments();
    });
    status.addEventListener("change", () => {
      State.docPage.offset = 0;
      State.docPage.status = status.value;
      renderDocuments();
    });
    document.getElementById("documents-prev").addEventListener("click", () => {
      State.docPage.offset = Math.max(State.docPage.offset - State.docPage.limit, 0);
      renderDocuments();
    });
    document.getElementById("documents-next").addEventListener("click", () => {
      State.docPage.offset += State.docPage.limit;
      renderDocuments();
    });
  }

  async function renderDocuments() {
    const tbody = document.getElementById("documents-tbody");
    clear(tbody);
    tbody.appendChild(el("tr", null, el("td", { colspan: "6", className: "empty-state" }, [el("span", { className: "spinner" }), "Loading…"])));
    const params = new URLSearchParams({
      limit: String(State.docPage.limit),
      offset: String(State.docPage.offset),
    });
    if (State.docPage.search) params.set("search", State.docPage.search);
    if (State.docPage.mime) params.set("mime", State.docPage.mime);
    if (State.docPage.status) params.set("status", State.docPage.status);
    try {
      const data = await api("/documents?" + params.toString());
      clear(tbody);
      if (!data.items.length) {
        tbody.appendChild(el("tr", null, el("td", { colspan: "6", className: "empty-state" }, [el("strong", null, "No documents match those filters"), "Try clearing the search or upload a new policy."])));
      } else {
        const table = renderDocumentsTable(data.items);
        clear(tbody);
        for (const row of table.querySelectorAll("tbody tr")) tbody.appendChild(row);
      }
      document.getElementById("documents-count").textContent =
        data.total + " document" + (data.total === 1 ? "" : "s");
      document.getElementById("documents-prev").disabled = data.offset <= 0;
      document.getElementById("documents-next").disabled = data.offset + data.items.length >= data.total;
    } catch (err) {
      clear(tbody);
      tbody.appendChild(el("tr", null, el("td", { colspan: "6", className: "empty-state" }, err.message)));
    }
  }

  function renderDocumentsTable(items, options) {
    const compact = options && options.compact;
    const tbody = el("tbody", null);
    for (const doc of items) {
      const actions = el("div", { className: "actions" }, [
        el("button", { className: "icon-btn", onClick: () => downloadDocument(doc) }, "Download"),
        compact
          ? null
          : el("button", { className: "icon-btn", onClick: () => reprocessDocument(doc.id) }, "Reprocess"),
        compact
          ? null
          : el(
              "button",
              { className: "icon-btn danger", onClick: () => deleteDocument(doc.id) },
              "Delete"
            ),
      ]);
      tbody.appendChild(
        el("tr", null, [
          el("td", null, [el("div", null, doc.title), el("div", { className: "stat-meta" }, doc.original_filename + " · " + formatBytes(doc.size_bytes))]),
          el("td", null, fileTypeLabel(doc.mime_type)),
          el("td", null, formatDate(doc.created_at)),
          el("td", null, doc.uploader ? doc.uploader.full_name + " <" + doc.uploader.email + ">" : "—"),
          el("td", null, statusBadge(doc.status, doc.failure_reason)),
          el("td", null, actions),
        ])
      );
    }
    return el("table", null, [
      el("thead", null, el("tr", null, [
        el("th", null, "File name"),
        el("th", null, "Type"),
        el("th", null, "Upload date"),
        el("th", null, "Uploaded by"),
        el("th", null, "Status"),
        el("th", null, "Actions"),
      ])),
      tbody,
    ]);
  }

  function statusBadge(status, failureReason) {
    const cls = "badge " + (status || "pending").toLowerCase();
    const node = el("span", { className: cls }, status || "PENDING");
    if (failureReason) node.title = failureReason;
    return node;
  }

  async function downloadDocument(doc) {
    const response = await fetch(API_BASE + "/documents/" + encodeURIComponent(doc.id) + "/download", {
      credentials: "include",
    });
    if (!response.ok) {
      alert("Download failed (" + response.status + ")");
      return;
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = el("a", { href: url, download: doc.original_filename });
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  }

  async function reprocessDocument(id) {
    if (!confirm("Re-extract text and rebuild the embeddings for this document?")) return;
    try {
      await api("/documents/" + encodeURIComponent(id) + "/reprocess", { method: "POST" });
      await renderDocuments();
      await renderDashboard();
    } catch (err) {
      alert(err.message);
    }
  }

  async function deleteDocument(id) {
    if (!confirm("Delete this document and remove it from the knowledge base?")) return;
    try {
      await api("/documents/" + encodeURIComponent(id), { method: "DELETE" });
      await renderDocuments();
      await renderDashboard();
    } catch (err) {
      alert(err.message);
    }
  }

  // --------------------- upload ----------------------------------------

  function bindUpload() {
    const dropzone = document.getElementById("dropzone");
    const input = document.getElementById("file-input");
    const browse = document.getElementById("browse-link");
    const list = document.getElementById("upload-list");

    browse.addEventListener("click", (e) => {
      e.preventDefault();
      input.click();
    });
    dropzone.addEventListener("click", (e) => {
      if (e.target === dropzone) input.click();
    });
    dropzone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        input.click();
      }
    });
    dropzone.addEventListener("dragover", (e) => {
      e.preventDefault();
      dropzone.classList.add("drag");
    });
    dropzone.addEventListener("dragleave", () => dropzone.classList.remove("drag"));
    dropzone.addEventListener("drop", (e) => {
      e.preventDefault();
      dropzone.classList.remove("drag");
      handleFiles(e.dataTransfer.files, list);
    });
    input.addEventListener("change", () => handleFiles(input.files, list));
  }

  function handleFiles(filesLike, list) {
    const files = Array.from(filesLike).slice(0, 10);
    for (const file of files) uploadOne(file, list);
  }

  function uploadOne(file, list) {
    const row = el("div", { className: "upload-row" }, [
      el("div", { className: "filename" }, file.name),
      el("div", { className: "progress" }, el("span", null)),
      el("div", { className: "status" }, "Queued"),
    ]);
    list.prepend(row);
    const bar = row.querySelector(".progress > span");
    const status = row.querySelector(".status");

    const xhr = new XMLHttpRequest();
    xhr.open("POST", API_BASE + "/documents", true);
    xhr.withCredentials = true;
    const csrf = readCookie("hr_csrf");
    if (csrf) xhr.setRequestHeader("X-CSRF-Token", csrf);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) {
        const pct = Math.round((event.loaded / event.total) * 100);
        bar.style.width = pct + "%";
        status.textContent = pct + "%";
      }
    };
    xhr.onload = () => {
      let body = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch (_) {}
      if (xhr.status >= 200 && xhr.status < 300) {
        row.classList.add("success");
        bar.style.width = "100%";
        const chunks = body && body[0] ? body[0].chunk_count : 0;
        status.textContent = "Indexed (" + chunks + " chunks)";
        renderDashboard();
        if (!document.getElementById("view-documents").hidden) renderDocuments();
      } else {
        row.classList.add("error");
        status.textContent = (body && extractError(body, xhr.status)) || ("HTTP " + xhr.status);
      }
    };
    xhr.onerror = () => {
      row.classList.add("error");
      status.textContent = "Network error";
    };
    const formData = new FormData();
    formData.append("files", file);
    xhr.send(formData);
    status.textContent = "Uploading…";
  }

  // --------------------- public chat (history-aware, no auth) ----------

  const CLIENT_KEY = "hr_client_id";
  const ACTIVE_KEY = "hr_active_session";

  const Chat = {
    clientId: null,
    activeSession: null,
    lastUserMessage: null,
    busy: false,
    sessions: [],
    search: "",
  };

  const SUGGESTIONS = [
    { label: "What is Casual Leave?", sub: "Eligibility & how it works" },
    { label: "How many leaves do I get?", sub: "Full annual entitlement" },
    { label: "Explain Vacation Leave.", sub: "Summer & winter windows" },
    { label: "What is the leave policy?", sub: "Overview of all leave types" },
  ];

  function lsGet(key) {
    try {
      return window.localStorage.getItem(key);
    } catch (_) {
      return null;
    }
  }
  function lsSet(key, value) {
    try {
      if (value === null || value === undefined) window.localStorage.removeItem(key);
      else window.localStorage.setItem(key, value);
    } catch (_) {}
  }

  function ensureClientId() {
    let id = lsGet(CLIENT_KEY);
    if (!id) {
      id =
        window.crypto && window.crypto.randomUUID
          ? window.crypto.randomUUID()
          : "c-" + Date.now() + "-" + Math.random().toString(16).slice(2);
      lsSet(CLIENT_KEY, id);
    }
    return id;
  }

  async function initPublicChat() {
    Chat.clientId = ensureClientId();
    Chat.activeSession = lsGet(ACTIVE_KEY);

    const form = document.getElementById("chat-form");
    const input = document.getElementById("chat-input");

    // New chat (sidebar + mobile header)
    document.getElementById("new-chat-btn").addEventListener("click", startNewChat);
    bind("new-chat-mobile", "click", startNewChat);

    // Mobile sidebar: hamburger opens, ✕ and backdrop close.
    bind("sidebar-toggle", "click", openSidebar);
    bind("sidebar-close", "click", closeSidebar);
    bind("sidebar-backdrop", "click", closeSidebar);

    // Real-time conversation search.
    bind("session-search", "input", (e) => {
      Chat.search = e.target.value.trim().toLowerCase();
      renderSidebar(Chat.sessions);
    });

    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const message = input.value.trim();
      if (!message || Chat.busy) return;
      input.value = "";
      input.style.height = "auto";
      sendMessage(message, { regenerate: false });
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        form.requestSubmit();
      }
    });
    input.addEventListener("input", () => {
      input.style.height = "auto";
      input.style.height = Math.min(input.scrollHeight, 160) + "px";
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeSidebar();
    });

    await loadSessions();
    if (Chat.activeSession) {
      await openSession(Chat.activeSession, { silent: true });
    } else {
      renderWelcome();
    }
    if (!isMobile()) input.focus();
  }

  function bind(id, event, handler) {
    const node = document.getElementById(id);
    if (node) node.addEventListener(event, handler);
  }

  // ----- mobile sidebar -----

  function isMobile() {
    return window.matchMedia("(max-width: 820px)").matches;
  }
  function openSidebar() {
    const layout = document.getElementById("chat-layout");
    const backdrop = document.getElementById("sidebar-backdrop");
    if (layout) layout.classList.add("sidebar-open");
    if (backdrop) backdrop.hidden = false;
  }
  function closeSidebar() {
    const layout = document.getElementById("chat-layout");
    if (layout) layout.classList.remove("sidebar-open");
  }

  // ----- sidebar -----

  async function loadSessions() {
    const list = document.getElementById("session-list");
    try {
      const data = await api("/chat/sessions?client_id=" + encodeURIComponent(Chat.clientId));
      Chat.sessions = data.items || [];
      renderSidebar(Chat.sessions);
    } catch (_) {
      clear(list);
      list.appendChild(el("div", { className: "session-empty" }, "Could not load history."));
    }
  }

  const GROUP_ORDER = ["Today", "Yesterday", "Previous 7 Days", "Older Conversations"];

  function dayBucket(value) {
    const d = new Date(value);
    const now = new Date();
    const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const startOfYesterday = new Date(startOfToday.getTime() - 86400000);
    const startOf7Days = new Date(startOfToday.getTime() - 6 * 86400000);
    if (d >= startOfToday) return "Today";
    if (d >= startOfYesterday) return "Yesterday";
    if (d >= startOf7Days) return "Previous 7 Days";
    return "Older Conversations";
  }

  function matchesSearch(item) {
    if (!Chat.search) return true;
    const haystack = ((item.title || "") + " " + (item.preview || "")).toLowerCase();
    return haystack.includes(Chat.search);
  }

  function renderSidebar(items) {
    const list = document.getElementById("session-list");
    clear(list);
    const filtered = (items || []).filter(matchesSearch);
    if (!filtered.length) {
      const msg = Chat.search ? "No conversations match your search." : "No conversations yet.";
      list.appendChild(el("div", { className: "session-empty" }, msg));
      return;
    }
    const groups = { Today: [], Yesterday: [], "Previous 7 Days": [], "Older Conversations": [] };
    for (const item of filtered) groups[dayBucket(item.updated_at || item.created_at)].push(item);

    for (const label of GROUP_ORDER) {
      const bucket = groups[label];
      if (!bucket.length) continue;
      list.appendChild(el("div", { className: "session-group-label" }, label));
      for (const item of bucket) list.appendChild(sessionRow(item));
    }
  }

  function sessionRow(item) {
    const isActive = item.session_id === Chat.activeSession;
    const row = el("div", { className: "session-row" + (isActive ? " active" : "") }, [
      el(
        "button",
        {
          className: "session-open",
          title: item.title,
          onClick: () => openSession(item.session_id),
        },
        [
          el("span", { className: "session-title" }, item.title || "Untitled chat"),
          el("span", { className: "session-time" }, formatRelative(item.updated_at || item.created_at)),
        ]
      ),
      el("div", { className: "session-tools" }, [
        el(
          "button",
          {
            className: "session-tool",
            title: "Rename",
            "aria-label": "Rename conversation",
            onClick: (e) => {
              e.stopPropagation();
              renameSession(item.session_id, item.title);
            },
          },
          "✎"
        ),
        el(
          "button",
          {
            className: "session-tool danger",
            title: "Delete",
            "aria-label": "Delete conversation",
            onClick: (e) => {
              e.stopPropagation();
              deleteSession(item.session_id);
            },
          },
          "🗑"
        ),
      ]),
    ]);
    return row;
  }

  async function renameSession(sessionId, currentTitle) {
    const title = window.prompt("Rename conversation", currentTitle || "");
    if (title === null) return;
    const trimmed = title.trim();
    if (!trimmed) return;
    try {
      await api("/chat/sessions/" + encodeURIComponent(sessionId), {
        method: "PATCH",
        body: { title: trimmed },
      });
      if (sessionId === Chat.activeSession) {
        document.getElementById("chat-title").textContent = trimmed;
      }
      await loadSessions();
    } catch (err) {
      alert(err.message || "Rename failed");
    }
  }

  async function deleteSession(sessionId) {
    if (!confirm("Delete this conversation? This cannot be undone.")) return;
    try {
      await api("/chat/sessions/" + encodeURIComponent(sessionId), { method: "DELETE" });
      if (sessionId === Chat.activeSession) startNewChat();
      await loadSessions();
    } catch (err) {
      alert(err.message || "Delete failed");
    }
  }

  // ----- conversation -----

  function startNewChat() {
    Chat.activeSession = null;
    Chat.lastUserMessage = null;
    lsSet(ACTIVE_KEY, null);
    document.getElementById("chat-title").textContent = "New chat";
    renderWelcome();
    document.querySelectorAll(".session-row.active").forEach((r) => r.classList.remove("active"));
    closeSidebar();
    const input = document.getElementById("chat-input");
    if (input && !isMobile()) input.focus();
  }

  // ----- welcome screen -----

  function renderWelcome() {
    const history = document.getElementById("chat-history");
    clear(history);
    const grid = el("div", { className: "suggestions" });
    for (const s of SUGGESTIONS) {
      grid.appendChild(
        el("button", { className: "suggestion", type: "button", onClick: () => useSuggestion(s.label) }, [
          el("span", { className: "suggestion-label" }, s.label),
          el("span", { className: "suggestion-sub" }, s.sub),
        ])
      );
    }
    history.appendChild(
      el("div", { className: "welcome" }, [
        el("div", { className: "welcome-badge" }, "HR"),
        el("h2", null, "Ask me anything about company HR policies."),
        el("p", null, "Grounded in your official HR policy documents — with source citations."),
        grid,
      ])
    );
  }

  function useSuggestion(text) {
    if (Chat.busy) return;
    const input = document.getElementById("chat-input");
    if (input) {
      input.value = "";
      input.style.height = "auto";
    }
    sendMessage(text, { regenerate: false });
  }

  async function openSession(sessionId, options) {
    const silent = options && options.silent;
    try {
      const data = await api("/chat/sessions/" + encodeURIComponent(sessionId));
      Chat.activeSession = sessionId;
      lsSet(ACTIVE_KEY, sessionId);
      document.getElementById("chat-title").textContent = data.title || "Conversation";
      const history = document.getElementById("chat-history");
      clear(history);
      let lastUser = null;
      for (const m of data.messages) {
        if (m.role === "user") {
          lastUser = m.content;
          appendUserMessage(m.content, m.created_at);
        } else {
          renderAssistant(appendAssistantNode(), m);
        }
      }
      Chat.lastUserMessage = lastUser;
      history.scrollTop = history.scrollHeight;
      closeSidebar();
      // reflect selection in sidebar without a full refetch
      await loadSessions();
    } catch (err) {
      if (!silent) alert(err.message || "Could not open conversation");
      // Stale session id (e.g. deleted on another device) — reset.
      if (err.status === 404) startNewChat();
    }
  }

  async function sendMessage(message, options) {
    const regenerate = !!(options && options.regenerate);
    Chat.busy = true;
    setComposerEnabled(false);
    if (!regenerate) {
      Chat.lastUserMessage = message;
      appendUserMessage(message);
    }
    const placeholder = appendAssistantNode();
    showTyping(placeholder);

    try {
      const reply = await api("/chat/query", {
        method: "POST",
        body: {
          message,
          session_id: Chat.activeSession,
          client_id: Chat.clientId,
          regenerate,
        },
      });
      if (reply.session_id && reply.session_id !== Chat.activeSession) {
        Chat.activeSession = reply.session_id;
        lsSet(ACTIVE_KEY, reply.session_id);
      }
      renderAssistant(placeholder, reply);
      await loadSessions();
    } catch (err) {
      placeholder.classList.add("fallback");
      clear(placeholder);
      placeholder.appendChild(el("div", { className: "text" }, err.message || "Request failed"));
    } finally {
      Chat.busy = false;
      setComposerEnabled(true);
      document.getElementById("chat-input").focus();
    }
  }

  function setComposerEnabled(enabled) {
    document.getElementById("chat-send").disabled = !enabled;
    document.getElementById("chat-input").disabled = !enabled;
  }

  function clearEmptyState(history) {
    // Remove the welcome / empty placeholder once a real message arrives.
    const placeholder = history.querySelector(".welcome, .empty-state");
    if (placeholder) clear(history);
  }

  function appendUserMessage(text, ts) {
    const history = document.getElementById("chat-history");
    clearEmptyState(history);
    const node = el("article", { className: "message user" }, [
      el("div", { className: "text" }, text),
      el("div", { className: "msg-time" }, formatClock(ts)),
    ]);
    history.appendChild(node);
    history.scrollTop = history.scrollHeight;
    return node;
  }

  function appendAssistantNode() {
    const history = document.getElementById("chat-history");
    clearEmptyState(history);
    const node = el("article", { className: "message assistant" });
    history.appendChild(node);
    history.scrollTop = history.scrollHeight;
    return node;
  }

  function showTyping(node) {
    clear(node);
    node.appendChild(
      el("div", { className: "typing", "aria-label": "Assistant is typing" }, [
        el("span", null),
        el("span", null),
        el("span", null),
      ])
    );
    document.getElementById("chat-history").scrollTop = 1e9;
  }

  function renderAssistant(node, reply) {
    clear(node);
    node.classList.toggle("fallback", !!reply.fallback);
    const answer = reply.content !== undefined ? reply.content : reply.answer;
    node.appendChild(renderRichAnswer(answer));

    if (Array.isArray(reply.sources) && reply.sources.length) {
      const block = el("div", { className: "sources-block" }, [
        el("div", { className: "sources-label" }, "Source"),
      ]);
      const chips = el("div", { className: "sources" });
      for (const src of reply.sources) {
        const section = cleanSection(src.section);
        const label =
          src.document +
          (section ? " · " + section : "") +
          (src.page ? " · p." + src.page : "");
        chips.appendChild(el("span", { className: "source-chip" }, label));
      }
      block.appendChild(chips);
      node.appendChild(block);
    }

    const confidence = reply.confidence;
    if (confidence !== null && confidence !== undefined) {
      node.appendChild(
        el("div", { className: "meta" }, "Confidence: " + Math.round((confidence || 0) * 100) + "%")
      );
    }

    const actions = el("div", { className: "msg-actions" }, [
      el(
        "button",
        { className: "msg-action", onClick: (e) => copyAnswer(e.currentTarget, answer) },
        "Copy"
      ),
      el(
        "button",
        {
          className: "msg-action",
          onClick: () => {
            if (Chat.lastUserMessage && !Chat.busy) {
              sendMessage(Chat.lastUserMessage, { regenerate: true });
            }
          },
        },
        "Regenerate"
      ),
    ]);
    node.appendChild(actions);
    node.appendChild(el("div", { className: "msg-time" }, formatClock(reply.created_at)));
    document.getElementById("chat-history").scrollTop = 1e9;
  }

  // ----- time formatting -----

  function formatClock(value) {
    const d = value ? new Date(value) : new Date();
    if (Number.isNaN(d.valueOf())) return "";
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  function formatRelative(value) {
    if (!value) return "";
    const d = new Date(value);
    if (Number.isNaN(d.valueOf())) return "";
    const now = new Date();
    const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const startOfYesterday = new Date(startOfToday.getTime() - 86400000);
    const startOf7Days = new Date(startOfToday.getTime() - 6 * 86400000);
    if (d >= startOfToday) return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    if (d >= startOfYesterday) return "Yesterday";
    if (d >= startOf7Days) return d.toLocaleDateString([], { weekday: "long" });
    return d.toLocaleDateString([], { month: "short", day: "numeric" });
  }

  // Render a composed answer with lightweight Markdown: headings, paragraphs,
  // bullet lists, **bold** / *italic* / `code`, and pipe tables. Everything is
  // built with DOM nodes + textContent (no innerHTML) so it stays XSS-safe under
  // the strict CSP.
  function renderRichAnswer(answer) {
    const wrap = el("div", { className: "text rich" });
    const lines = String(answer == null ? "" : answer).replace(/\r/g, "").split("\n");
    let list = null;
    const flush = () => {
      if (list) {
        wrap.appendChild(list);
        list = null;
      }
    };
    let i = 0;
    while (i < lines.length) {
      const line = lines[i].trim();
      if (!line) {
        flush();
        i += 1;
        continue;
      }

      // Markdown table: a "| ... |" row followed by a "|---|---|" separator.
      if (
        line.includes("|") &&
        i + 1 < lines.length &&
        /^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$/.test(lines[i + 1]) &&
        lines[i + 1].includes("-")
      ) {
        flush();
        const block = [];
        while (i < lines.length && lines[i].trim().includes("|")) {
          block.push(lines[i].trim());
          i += 1;
        }
        wrap.appendChild(buildTable(block));
        continue;
      }

      const bullet = line.match(/^[•\-*]\s+(.*)$/);
      if (bullet) {
        if (!list) list = el("ul", { className: "answer-bullets" });
        const li = el("li");
        appendInline(li, bullet[1]);
        list.appendChild(li);
        i += 1;
        continue;
      }

      flush();
      const md = line.match(/^#{1,4}\s+(.*)$/);
      if (md) {
        const h = el("div", { className: "answer-heading" });
        appendInline(h, md[1].replace(/[:：]\s*$/, ""));
        wrap.appendChild(h);
      } else if (/^[A-Za-z][A-Za-z0-9 /&]{0,40}:$/.test(line)) {
        wrap.appendChild(el("div", { className: "answer-heading" }, line.replace(/:$/, "")));
      } else {
        const p = el("p", { className: "answer-para" });
        appendInline(p, line);
        wrap.appendChild(p);
      }
      i += 1;
    }
    flush();
    if (!wrap.childNodes.length) {
      wrap.appendChild(el("p", { className: "answer-para" }, String(answer || "")));
    }
    return wrap;
  }

  // Inline markdown -> styled nodes (**bold**, *italic*, _italic_, `code`).
  function appendInline(parent, text) {
    const re = /\*\*([^*]+)\*\*|`([^`]+)`|\*([^*]+)\*|_([^_]+)_/g;
    let last = 0;
    let m;
    while ((m = re.exec(text))) {
      if (m.index > last) parent.appendChild(document.createTextNode(text.slice(last, m.index)));
      if (m[1] != null) parent.appendChild(el("strong", null, m[1]));
      else if (m[2] != null) parent.appendChild(el("code", null, m[2]));
      else if (m[3] != null) parent.appendChild(el("em", null, m[3]));
      else if (m[4] != null) parent.appendChild(el("em", null, m[4]));
      last = m.index + m[0].length;
    }
    if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
  }

  function splitRow(line) {
    return line
      .replace(/^\s*\|/, "")
      .replace(/\|\s*$/, "")
      .split("|")
      .map((cell) => cell.trim());
  }

  function buildTable(rows) {
    const header = splitRow(rows[0]);
    const thead = el(
      "thead",
      null,
      el(
        "tr",
        null,
        header.map((cell) => {
          const th = el("th");
          appendInline(th, cell);
          return th;
        })
      )
    );
    const body = el("tbody");
    for (let r = 2; r < rows.length; r += 1) {
      const cells = splitRow(rows[r]);
      body.appendChild(
        el(
          "tr",
          null,
          cells.map((cell) => {
            const td = el("td");
            appendInline(td, cell);
            return td;
          })
        )
      );
    }
    return el("table", { className: "answer-table" }, [thead, body]);
  }

  // Drop section labels that are just extraction artifacts (e.g. "--- PAGE 1 ---")
  // so they never surface in a citation chip.
  function cleanSection(section) {
    if (!section) return null;
    const trimmed = String(section).trim();
    if (/^-{2,}\s*page\s+\d+\s*-{2,}$/i.test(trimmed)) return null;
    if (!/[A-Za-z]{3,}/.test(trimmed)) return null;
    return trimmed;
  }

  function copyAnswer(button, text) {
    const done = () => {
      const original = button.textContent;
      button.textContent = "Copied!";
      setTimeout(() => (button.textContent = original), 1200);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
    } else {
      fallbackCopy(text, done);
    }
  }

  function fallbackCopy(text, done) {
    const ta = el("textarea", { className: "visually-hidden" });
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
      done();
    } catch (_) {}
    document.body.removeChild(ta);
  }

  // --------------------- audit -----------------------------------------

  function bindAudit() {
    document.getElementById("audit-action").addEventListener("change", (e) => {
      State.auditPage.offset = 0;
      State.auditPage.action = e.target.value;
      renderAudit();
    });
    document.getElementById("audit-prev").addEventListener("click", () => {
      State.auditPage.offset = Math.max(State.auditPage.offset - State.auditPage.limit, 0);
      renderAudit();
    });
    document.getElementById("audit-next").addEventListener("click", () => {
      State.auditPage.offset += State.auditPage.limit;
      renderAudit();
    });
  }

  async function renderAudit() {
    const tbody = document.getElementById("audit-tbody");
    clear(tbody);
    tbody.appendChild(el("tr", null, el("td", { colspan: "5", className: "empty-state" }, [el("span", { className: "spinner" }), "Loading…"])));
    const params = new URLSearchParams({
      limit: String(State.auditPage.limit),
      offset: String(State.auditPage.offset),
    });
    if (State.auditPage.action) params.set("action", State.auditPage.action);
    try {
      const data = await api("/admin/audit-logs?" + params.toString());
      clear(tbody);
      if (!data.items.length) {
        tbody.appendChild(el("tr", null, el("td", { colspan: "5", className: "empty-state" }, "No events recorded yet.")));
      }
      for (const event of data.items) {
        tbody.appendChild(
          el("tr", null, [
            el("td", null, formatDate(event.created_at)),
            el("td", null, event.actor ? event.actor.email : "system"),
            el("td", null, event.action),
            el("td", null, event.target || "—"),
            el("td", null, event.ip_address || "—"),
          ])
        );
      }
      document.getElementById("audit-count").textContent = data.total + " events";
      document.getElementById("audit-prev").disabled = data.offset <= 0;
      document.getElementById("audit-next").disabled = data.offset + data.items.length >= data.total;
    } catch (err) {
      clear(tbody);
      tbody.appendChild(el("tr", null, el("td", { colspan: "5", className: "empty-state" }, err.message)));
    }
  }

  // --------------------- admin chat monitoring -------------------------

  function bindChatHistory() {
    const search = document.getElementById("chatlog-search");
    const session = document.getElementById("chatlog-session");
    const from = document.getElementById("chatlog-from");
    const to = document.getElementById("chatlog-to");
    let timer;
    const debounced = () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        State.chatLogPage.offset = 0;
        State.chatLogPage.search = search.value.trim();
        State.chatLogPage.session = session.value.trim();
        renderChatHistory();
      }, 250);
    };
    search.addEventListener("input", debounced);
    session.addEventListener("input", debounced);
    from.addEventListener("change", () => {
      State.chatLogPage.offset = 0;
      State.chatLogPage.from = from.value;
      renderChatHistory();
    });
    to.addEventListener("change", () => {
      State.chatLogPage.offset = 0;
      State.chatLogPage.to = to.value;
      renderChatHistory();
    });
    document.getElementById("chatlog-prev").addEventListener("click", () => {
      State.chatLogPage.offset = Math.max(State.chatLogPage.offset - State.chatLogPage.limit, 0);
      renderChatHistory();
    });
    document.getElementById("chatlog-next").addEventListener("click", () => {
      State.chatLogPage.offset += State.chatLogPage.limit;
      renderChatHistory();
    });
  }

  async function renderChatHistory() {
    const tbody = document.getElementById("chatlog-tbody");
    clear(tbody);
    tbody.appendChild(
      el("tr", null, el("td", { colspan: "5", className: "empty-state" }, [el("span", { className: "spinner" }), "Loading…"]))
    );
    const p = State.chatLogPage;
    const params = new URLSearchParams({ limit: String(p.limit), offset: String(p.offset) });
    if (p.search) params.set("search", p.search);
    if (p.session) params.set("session_id", p.session);
    if (p.from) params.set("date_from", p.from);
    if (p.to) params.set("date_to", p.to);
    try {
      const data = await api("/admin/chat-logs?" + params.toString());
      clear(tbody);
      if (!data.items.length) {
        tbody.appendChild(
          el("tr", null, el("td", { colspan: "5", className: "empty-state" }, "No conversations match those filters."))
        );
      }
      for (const log of data.items) {
        const sources =
          Array.isArray(log.sources) && log.sources.length
            ? Array.from(new Set(log.sources.map((s) => s.document))).join(", ")
            : "—";
        tbody.appendChild(
          el("tr", null, [
            el("td", null, formatDate(log.created_at)),
            el("td", null, el("code", { className: "session-code" }, (log.session_id || "—").slice(0, 8))),
            el("td", { className: "cell-clamp" }, log.query),
            el("td", { className: "cell-clamp" }, log.response),
            el("td", null, sources),
          ])
        );
      }
      document.getElementById("chatlog-count").textContent =
        data.total + " message" + (data.total === 1 ? "" : "s");
      document.getElementById("chatlog-prev").disabled = data.offset <= 0;
      document.getElementById("chatlog-next").disabled = data.offset + data.items.length >= data.total;
    } catch (err) {
      clear(tbody);
      tbody.appendChild(el("tr", null, el("td", { colspan: "5", className: "empty-state" }, err.message)));
    }
  }

  // --------------------- settings --------------------------------------

  function bindSettings() {
    const form = document.getElementById("password-form");
    const feedback = document.getElementById("password-feedback");
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearFeedback(feedback);
      try {
        await api("/auth/change-password", {
          method: "POST",
          body: {
            current_password: document.getElementById("current-password").value,
            new_password: document.getElementById("new-password").value,
          },
        });
        setFeedback(feedback, "success", "Password updated. Sign in again with your new password.");
        setTimeout(() => window.location.replace(ADMIN_LOGIN_URL), 1500);
      } catch (err) {
        setFeedback(feedback, "error", err.message);
      }
    });
  }

  // --------------------- exports ---------------------------------------

  window.Portal = {
    initLogin,
    initDashboard,
    initPublicChat,
  };

  function autostart() {
    const page = document.body && document.body.dataset && document.body.dataset.page;
    if (page === "public-chat") initPublicChat();
    else if (page === "admin-login") initLogin();
    else if (page === "admin") initDashboard();
    // page === "home" → static, nothing to wire up.
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", autostart);
  } else {
    autostart();
  }
})();