/**
 * Documents panel: the folders CarlEgid knows (semantic search in your files).
 * Adding folders, indexing status (OCR notices, index upgrades), the per-file import report (what was not
 * indexed and why), re-indexing, removal, collections ("Home", "Work", "Papers"...: groups of folders a chat
 * can select), the formats and engines available on this computer and a trial search.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, el, icon } from "../utils/dom.js";
import { formatTime } from "../utils/dates.js";
import { ICONS } from "../utils/icons.js";
import { openDialog } from "./dialog.js";
import { connectorSourceName, openConnectorDialog } from "./documents_connectors.js";
import { openFileInspector, renderQueryTest } from "./documents_inspector.js";
import { showToast } from "./toast.js";

const REFRESH_MS = 4000;
// Refresh interval of a folder (hours; 0 = the global interval of the engine, 6 h by default)
const INTERVALS = [[0, mark("default interval")], [1, mark("every hour")], [6, mark("every 6 hours")], [24, mark("daily")], [168, mark("weekly")]];
// Indexing status of a folder as saved by the engine (the Italian ones are the legacy values still stored
// in existing databases) and the label shown for each
const STATUS_LABELS = {
  waiting: mark("waiting"), pending: mark("waiting"), "in attesa": mark("waiting"),
  indexing: mark("indexing"), indicizzazione: mark("indexing"),
  ready: mark("ready"), pronto: mark("ready"),
};
// Per-file import report of a folder (engine/knowledge/knowledge_index.py REPORT_*): what happened to each file
const REPORT_LABELS = {
  indexed: mark("indexed"), partial: mark("partially read"), needs_ocr: mark("need OCR"), empty: mark("without text"),
  skipped_sensitive: mark("skipped: may hold secrets"), too_large: mark("too large"), unsupported: mark("unsupported type"),
  corrupt: mark("corrupt"), password_protected: mark("password-protected"), failed: mark("failed"),
};

// A button action that calls the engine: a failure is shown as a toast (never an unhandled rejection)
const withToast = (action) => async (...args) => {
  try { await action(...args); } catch (error) { showToast(error.message, { error: true }); }
};

export class DocumentsPanel {
  constructor(client) {
    this.client = client;
    this.collections = [];
  }

  /** Description, standing instructions, preferred model and sharing (members, groups) of a collection: the user's
   * own, or one a group of theirs may write (its sharing stays with its owner). */
  async openCollectionEditor(collection, onChanged) {
    const { body, footer } = openDialog({ title: collection.name });
    const description = el("input", { value: collection.description || "", placeholder: t("Description, e.g. the papers of the lab") });
    const instructions = el("textarea", { rows: 4, value: collection.instructions || "",
      placeholder: t("Standing instructions for the chats that search this collection, e.g. always cite the page") });
    const models = (appState.get("models") || []).map((model) => model.name);
    const model = el("select.profile-select", {}, [
      el("option", { value: "", text: t("No preferred model") }),
      ...models.map((name) => el("option", { value: name, text: name, selected: name === (collection.model || "") })),
    ]);
    // FEAT-6: small documents of the collection sent whole to the model (in place of their passages); off by default
    const whole = el("input", { type: "checkbox", checked: Boolean(collection.whole_small_documents) });
    const wholeLimit = el("input", { type: "number", min: "500", max: "100000", step: "500", style: "width:9em",
      value: collection.whole_document_limit || "", placeholder: "6000", "aria-label": t("Up to (characters)") });
    const membersBox = el("div");
    const renderMembers = async () => {
      let members = [];
      try { members = await this.client.knowledgeCollectionMembers(collection.id); } catch (_) { /* older engine */ }
      clear(membersBox);
      if (!members.length) membersBox.append(el("p.muted", { text: t("Not shared with anyone.") }));
      for (const member of members) {
        membersBox.append(el("div.memory-item-meta", {}, [
          el("span", { text: `${member.display_name} (${member.username}) ` }),
          el("button.button.small", { text: t("Remove"), onclick: withToast(async () => {
            await this.client.removeKnowledgeCollectionMember(collection.id, member.id);
            renderMembers();
          }) }),
        ]));
      }
    };
    const username = el("input", { placeholder: t("User name of this computer") });
    const share = el("button.button.small", { text: t("Share"), onclick: async () => {
      if (!username.value.trim()) return;
      try {
        if (!(await this.reviewSensitiveFiles(collection))) return;
        await this.client.addKnowledgeCollectionMember(collection.id, username.value.trim());
        username.value = "";
        renderMembers();
      } catch (error) {
        showToast(error.message, { error: true });
      }
    } });
    body.append(
      el("label.form-field", {}, [el("span", { text: t("Description") }), description]),
      el("label.form-field", {}, [el("span", { text: t("Instructions") }), instructions]),
      el("label.form-field", {}, [el("span", { text: t("Preferred model of the chats on this collection") }), model]),
      el("label.checkbox-row", {}, [whole, t("Send small documents whole")]),
      el("p.muted", { text: t("In the chats on this collection, every document up to this size is given to the model in full, instead of its most relevant passages. It uses more of the context: keep it for a few short documents.") }),
      el("label.form-field", {}, [el("span", { text: t("Up to (characters)") }), wholeLimit]),
    );
    // Sharing (people, groups: PC-4.3) stays with the collection's owner; the administrator manages the groups too
    const own = !("shared_by" in collection);
    if (own) {
      body.append(el("h3", { text: t("Shared with") }),
        el("p.muted", {
          text: t("A member can search this collection in their chats (read-only); the files stay yours.") }),
        membersBox,
        el("div.form-row", {}, [el("label.form-field", {}, [username]), share]));
    }
    if (own || appState.get("config")?.access?.owner === true) {
      const groupsBox = el("section.dg-section");
      body.append(groupsBox);
      const beforeShare = own ? () => this.reviewSensitiveFiles(collection) : null;     // the owner's check
      import("./documents_groups.js")
        .then(({ renderGroupSharing }) => renderGroupSharing(this.client, collection, groupsBox, { beforeShare }))
        .catch(() => groupsBox.remove());
    }
    footer.append(el("button.button.primary", { text: t("Save"), onclick: async () => {
      try {
        await this.client.updateKnowledgeCollection(collection.id, {
          description: description.value.trim(), instructions: instructions.value.trim(), model: model.value,
          whole_small_documents: whole.checked, whole_document_limit: Number(wholeLimit.value) || 0 });
        showToast(t("Collection saved"));
        if (onChanged) await onChanged();
      } catch (error) {
        showToast(error.message, { error: true });
      }
    } }));
    if (own) renderMembers();
  }

  /**
   * Before sharing: the files whose text contains secrets, e-mail addresses, phone numbers, IBANs or tax codes
   * (checked now by the engine), each with a box to leave it out of the collection. Resolves true to go on sharing.
   */
  async reviewSensitiveFiles(collection) {
    const check = await this.client.knowledgeShareCheck(collection.id);
    if (!check.files_with_matches) return true;
    return new Promise((resolve) => {
      let answered = false;
      const answer = (value) => { if (!answered) { answered = true; resolve(value); } };
      const { close, body, footer } = openDialog({ title: t("Sensitive data in this collection"), wide: true, onClose: () => answer(false) });
      const kinds = { secret: t("secrets"), email: t("e-mail addresses"), phone: t("phone numbers"), iban: t("IBANs"), tax_code: t("tax codes") };
      body.append(el("p", { text: t("These files contain data you may not want to share. Checked files are hidden from the members of the collection: they can neither search nor open them. Your own chats keep seeing them.") }));
      if (check.files_with_matches > check.files.length) {
        body.append(el("p.muted", { text: t("Showing {shown} of {total} files.", { shown: check.files.length, total: check.files_with_matches }) }));
      }
      const boxes = check.files.map((file) => {
        const box = el("input", { type: "checkbox", checked: true });
        const found = Object.entries(file.kinds).map(([kind, count]) => `${kinds[kind] || kind}: ${count}`).join(", ");
        body.append(el("label.memory-item", {}, [
          el("div.form-row", {}, [box, el("span", { text: file.path })]),
          el("div.memory-item-meta", { text: `${found} · ${file.samples.join(", ")}` }),
        ]));
        return { box, path: file.path };
      });
      footer.append(
        el("button.button", { text: t("Cancel"), onclick: () => { answer(false); close(); } }),
        el("button.button.primary", { text: t("Leave out the checked files and share"), onclick: async () => {
          const listed = new Set(boxes.map((entry) => entry.path));
          const keep = (check.excluded_paths || []).filter((path) => !listed.has(path));
          const paths = [...keep, ...boxes.filter((entry) => entry.box.checked).map((entry) => entry.path)];
          try {
            await this.client.setKnowledgeExclusions(collection.id, paths);
            answer(true);
            close();
          } catch (error) {
            showToast(error.message, { error: true });
          }
        } }),
      );
    });
  }

  /** The import report of a folder: problems first (status, file, reason), then the indexed files. */
  async openReport(source) {
    const { body } = openDialog({ title: t("Import report"), wide: true });
    body.append(el("p.muted", { text: source.path }));
    let report;
    try {
      report = await this.client.knowledgeSourceReport(source.id);
    } catch (error) {
      body.append(el("p.muted", { text: error.message }));
      return;
    }
    const summary = Object.entries(report.summary || {}).map(([status, count]) => `${count} ${t(REPORT_LABELS[status] || status)}`);
    body.append(el("p", { text: summary.join(" · ") || t("Nothing indexed yet.") }));
    const prefix = source.path.endsWith("/") ? source.path : `${source.path}/`;
    const rows = (report.files || []).map((file) => el("tr", {}, [
      el("td", {}, [el("span.memory-type", { text: t(REPORT_LABELS[file.status] || file.status) })]),
      el("td", {}, [el("code", { text: file.path.startsWith(prefix) ? file.path.slice(prefix.length) : file.path })]),
      el("td.muted", { text: file.detail || "" }),
      el("td", {}, [el("button.button.small", {
        text: t("Inspect"), title: t("Extractor, quality, OCR and chunks of this file"),
        onclick: () => openFileInspector(this.client, source.id, file.path, (status) => t(REPORT_LABELS[status] || status)),
      })]),
    ]));
    body.append(rows.length ? el("table.commands-table", {}, [el("tbody", {}, rows)]) : el("p.muted", { text: t("No file reported yet: update the folder.") }));
  }

  /** "Add mailbox": the folders of the mailbox of the email settings, checked ones are mirrored and indexed. */
  async openMailDialog(current, onDone) {
    const { body, footer, close } = openDialog({ title: t("Mailbox as documents") });
    body.append(el("p.muted", { text: t("The chosen folders of the mailbox in the email settings are copied to this computer and indexed: CarlEgid reads them only, nothing is marked as read, moved or deleted.") }));
    const box = el("div", {}, [el("p.muted", { text: t("Loading...") })]);
    body.append(box);
    let folders = [];
    try {
      folders = (await this.client.mailFolders()).folders || [];
    } catch (error) {
      box.replaceChildren(el("p.error-box", { text: error.message }));
      return;
    }
    const chosen = new Set(current?.length ? current : folders.filter((name) => name.toUpperCase() === "INBOX"));
    box.replaceChildren(...folders.map((name) => {
      const check = el("input", { type: "checkbox", checked: chosen.has(name) });
      check.addEventListener("change", () => { if (check.checked) chosen.add(name); else chosen.delete(name); });
      return el("label.form-check", {}, [check, el("span", { text: ` ${name}` })]);
    }));
    footer.append(el("button.button", { text: t("Cancel"), onclick: () => close() }), el("button.button.primary", {
      text: t("Index these folders"),
      onclick: async () => {
        try {
          await this.client.addMailSource([...chosen]);
          close();
          onDone?.();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    }));
  }

  async loadCollections() {
    try {
      this.collections = await this.client.knowledgeCollections();
      appState.set({ knowledgeCollections: this.collections });     // the chat-level selector follows
    } catch (_) { /* engine unreachable: the last list stays */ }
  }

  open() {
    // One panel at a time: opened again (e.g. "/documents" with the panel open) the old one closes with its timer,
    // which would otherwise keep polling for ever
    this.closeDialog?.();
    const { close, body, footer } = openDialog({ title: t("Documents"), wide: true,
      onClose: () => { clearInterval(this.timer); if (this.closeDialog === close) this.closeDialog = null; } });
    this.closeDialog = close;
    body.append(el("p.muted", { text: t("The folders you add are read and indexed: CarlEgid will be able to answer about your projects, code, PDFs, Word files, slides and notes, citing file and position. The index refreshes by itself every 6 hours.") }));
    const owner = appState.get("config")?.access?.owner !== false;
    const capabilities = el("div.memory-item-meta");
    // the technical facts (OCR, ranking, the formats read) folded under one line, so the dialog opens on the folders
    // (the owner's D1, UI audit 27/11)
    const technical = el("details.documents-technical", {}, [
      el("summary", { text: t("Technical details (formats read, OCR, ranking of the results)") }), capabilities]);
    const list = el("div");
    const collectionsBox = el("div");
    const path = el("input", { placeholder: t("Folder path, e.g. ~/Documents"), "aria-label": t("Folder path") });
    const add = el("button.button.primary", { text: t("Add folder") });
    add.addEventListener("click", async () => {
      try {
        await this.client.addKnowledgeSource(path.value.trim());
        path.value = "";
        refresh();
      } catch (error) {
        showToast(error.message, { error: true });
      }
    });
    const query = el("input", { placeholder: t("Try a search in the documents..."), "aria-label": t("Search in the documents") });
    const searchScope = el("select.profile-select", { title: t("Documents this chat searches") });
    const results = el("div");
    query.addEventListener("keydown", async (event) => {
      if (event.key !== "Enter" || !query.value.trim()) return;
      clear(results).append(el("p.muted", { text: t("Searching...") }));
      try {
        const hits = await this.client.searchKnowledge(query.value.trim(), searchScope.value);
        clear(results);
        if (!hits.length) results.append(el("p.muted", { text: t("No results.") }));
        hits.forEach((hit) => results.append(el("div.memory-item", {}, [
          el("div.memory-item-header", {}, [el("span.memory-item-name", { text: hit.path }), el("span.memory-type", { text: hit.location }),
            el("span.muted", { text: t("relevance {score}", { score: hit.score }) })]),
          el("div.memory-item-content", { text: hit.text.slice(0, 500) }),
        ])));
      } catch (error) {
        clear(results);
        showToast(error.message, { error: true });
      }
    });

    // Collections: create, rename, delete; the folders of each are chosen on the folder rows below
    const newCollection = el("input", { placeholder: t("New collection, e.g. Work"), "aria-label": t("Name of the new collection") });
    const createCollection = async () => {
      const name = newCollection.value.trim();
      if (!name) return;
      try {
        await this.client.createKnowledgeCollection(name);
        newCollection.value = "";
        await this.loadCollections();
        refresh();
      } catch (error) {
        showToast(error.message, { error: true });
      }
    };
    newCollection.addEventListener("keydown", (event) => { if (event.key === "Enter") createCollection(); });
    const renderCollections = () => {
      clear(collectionsBox);
      collectionsBox.append(el("p.muted", { text: t("Group your folders in collections (Home, Work, Papers...): a chat can search only one of them, chosen at the top of the chat.") }));
      for (const collection of this.collections) {
        const name = el("span.memory-item-name", { text: collection.name });
        const rename = () => {
          // Inline renaming: the name becomes a field, Enter saves, Escape cancels
          const field = el("input", { value: collection.name, title: t("New name of the collection") });
          field.addEventListener("keydown", async (event) => {
            if (event.key === "Escape") { renderCollections(); return; }
            if (event.key !== "Enter" || !field.value.trim()) return;
            try {
              await this.client.renameKnowledgeCollection(collection.id, field.value.trim());
              await this.loadCollections();
              renderCollections();
              refresh();
            } catch (error) {
              showToast(error.message, { error: true });
            }
          });
          name.replaceWith(field);
          field.focus();
        };
        // A collection shared by another user: read-only, or (a group that may write it, PC-4.3) editable, renamed
        // and given folders among its owner's; never deleted here
        const shared = "shared_by" in collection;
        const writes = shared && collection.access === "write";
        const reload = async () => { await this.loadCollections(); renderCollections(); refresh(); };
        const via = (collection.via_groups || []).join(", ");
        const actions = shared && !writes ? null : el("div.memory-item-actions", {}, [
          el("button.button.small", { text: t("Edit"), onclick: () => this.openCollectionEditor(collection, reload) }),
          el("button.button.small", { text: t("Rename"), onclick: rename }),
          writes ? el("button.button.small", { text: t("Folders"), onclick: () => import("./documents_groups.js")
            .then(({ openCollectionFolders }) => openCollectionFolders(this.client, collection, reload)) }) : null,
          writes ? null : el("button.icon-button", { title: t("Delete the collection (the folders stay indexed)"),
            onclick: withToast(async () => {
              await this.client.deleteKnowledgeCollection(collection.id);
              await reload();
            }),
          }, [icon(ICONS.trash)]),
        ]);
        collectionsBox.append(el("div.memory-item", {}, [
          el("div.memory-item-header", {}, [
            name,
            el("span.muted", { text: t("{count} folders", { count: collection.source_ids.length }) }),
            shared ? el("span.memory-type", {
              text: writes ? t("shared with you: you can edit") : t("shared with you") }) : null,
            via ? el("span.muted", { text: t("through {groups}", { groups: via }) }) : null,
            collection.shared_groups ? el("span.memory-type", {
              text: t("shared with {count} groups", { count: collection.shared_groups }) }) : null,
            collection.description ? el("span.muted", { text: collection.description }) : null,
            actions,
          ]),
        ]));
      }
      collectionsBox.append(el("div.form-row", {}, [el("label.form-field", {}, [newCollection]),
        el("button.button.small", { text: t("Create collection"), onclick: createCollection })]));
      clear(searchScope).append(el("option", { value: "", text: t("All documents") }),
        ...this.collections.map((c) => el("option", { value: c.id, text: c.name })));
      searchScope.hidden = !this.collections.length;
    };

    const toggleMembership = async (collection, sourceId, member) => {
      const ids = member ? collection.source_ids.filter((id) => id !== sourceId) : [...collection.source_ids, sourceId];
      try {
        await this.client.setKnowledgeCollectionSources(collection.id, ids);
        await this.loadCollections();
        renderCollections();
        refresh();
      } catch (error) {
        showToast(error.message, { error: true });
      }
    };

    body.append(technical, list, el("h3", { text: t("Collections") }), collectionsBox,
      el("h3", { text: t("Search") }), el("div.form-row", {}, [el("label.form-field", {}, [query]), searchScope]), results,
      // Document inspector: the ranks of a query in the dense, BM25 and fused rankings (scope: the select above)
      el("h3", { text: t("Test a query on this collection") }), renderQueryTest(this.client, searchScope));
    if (owner) {
      footer.append(el("div.form-row", { style: "flex:1" }, [el("label.form-field", {}, [path])]), add,
        el("button.button", { text: t("Add mailbox"), title: t("Index folders of your mailbox (the account of the email settings)"),
          onclick: () => this.openMailDialog(null, refresh) }),
        el("button.button", { text: t("Add cloud documents"),
          title: t("OneDrive, SharePoint, Google Drive or Confluence, copied here and kept in sync"),
          onclick: () => openConnectorDialog(this.client, refresh) }));
    }
    else footer.append(el("span.muted", { text: t("Folders of the computer are added by the owner of CarlEgid.") }));

    // Per-folder sync: on/off and the refresh interval (the engine refreshes due folders every hour)
    const syncControls = (source) => {
      const enabled = source.sync_enabled !== 0;
      const toggle = el(`button.toggle-chip${enabled ? ".on" : ""}`, {
        title: t("Automatic refresh of this folder"), "aria-pressed": String(enabled),
        onclick: withToast(async () => { await this.client.updateKnowledgeSource(source.id, { sync_enabled: !enabled }); refresh(); }),
      }, [el("span.chip-label", { text: t("Sync") })]);
      const interval = el("select.profile-select", { title: t("Refresh interval") }, INTERVALS.map(([hours, label]) =>
        el("option", { value: String(hours), text: t(label), selected: Number(source.refresh_hours || 0) === hours })));
      interval.addEventListener("change", withToast(async () => {
        await this.client.updateKnowledgeSource(source.id, { refresh_hours: Number(interval.value) });
        refresh();
      }));
      return el("span.sync-controls", {}, [toggle, interval]);
    };

    const refresh = async () => {
      let sources = [];
      try { sources = await this.client.knowledgeSources(); } catch (_) { return; }
      clear(list);
      if (!sources.length) list.append(el("p.muted", { text: t("No folder yet.") }));
      for (const source of sources) {
        const status = STATUS_LABELS[source.status] || source.status;
        const counts = { files: source.file_count, chunks: source.chunk_count };
        // only the user's own collections hold their folders (a shared one takes its owner's: its Folders button)
        const chips = this.collections.filter((collection) => !("shared_by" in collection)).map((collection) => {
          const member = collection.source_ids.includes(source.id);
          return el(`button.toggle-chip${member ? ".on" : ""}`, {
            title: t("Folder in the collection {name}", { name: collection.name }), "aria-pressed": String(member),
            onclick: () => toggleMembership(collection, source.id, member),
          }, [el("span.chip-label", { text: collection.name })]);
        });
        const notes = [];
        if (source.notice) notes.push(el("div.memory-item-meta", { text: tEngine(source.notice.text, source.notice.key, source.notice.params) }));
        if (source.outdated) notes.push(el("div.memory-item-meta", { text: t("{count} files are being updated to the new index format (in the background, when CarlEgid is idle)", { count: source.outdated }) }));
        const problems = Object.entries(source.report || {}).filter(([status, count]) => status !== "indexed" && count > 0);
        if (problems.length) {
          const list = problems.map(([status, count]) => `${count} ${t(REPORT_LABELS[status] || status)}`).join(", ");
          notes.push(el("div.memory-item-meta", {}, [
            el("span", { text: `${t("Not indexed: {list}", { list })} ` }),
            el("button.button.small", { text: t("Details"), onclick: () => this.openReport(source) }),
          ]));
        }
        list.append(el("div.memory-item", {}, [
          el("div.memory-item-header", {}, [
            status === "indexing" ? el("span.spinner") : null,
            el("span.memory-item-name", { text: source.kind === "mail" ? t("Mailbox: {folders}", { folders: (source.folders || []).join(", ") })
              : source.kind === "browsing" ? t("Browsing: the pages you asked about from the browser")
                : source.kind === "connector" ? connectorSourceName(source) : source.path }),
            el("span.memory-type", { text: t(status) }),
            el("div.memory-item-actions", {}, [
              syncControls(source),
              source.kind === "mail" ? el("button.button.small", { text: t("Folders"), onclick: () => this.openMailDialog(source.folders, refresh) }) : null,
              el("button.button.small", { text: t("Files"), title: t("Every file of the folder: import report and document inspector"), onclick: () => this.openReport(source) }),
              el("button.button.small", { text: t("Update"), onclick: withToast(async () => { await this.client.reindexKnowledgeSource(source.id); refresh(); }) }),
              el("button.icon-button", { title: t("Remove"), onclick: withToast(async () => { await this.client.removeKnowledgeSource(source.id); await this.loadCollections(); renderCollections(); refresh(); }) }, [icon(ICONS.trash)]),
            ]),
          ]),
          el("div.memory-item-meta", {
            text: source.last_indexed_at
              ? t("{files} files · {chunks} chunks · updated {when}", { ...counts, when: formatTime(source.last_indexed_at) })
              : t("{files} files · {chunks} chunks · never updated", counts),
          }),
          ...notes,
          chips.length ? el("div.memory-item-actions", {}, chips) : null,
        ]));
      }
    };

    const showCapabilities = async () => {
      try {
        const status = await this.client.knowledgeStatus();
        const ocr = status.ocr.mode === "off" ? t("OCR of scanned documents: off")
          : status.ocr.granite_docling ? t("OCR of scanned documents: Granite-Docling (tables and formulas kept)")
          : status.ocr.tesseract ? t("OCR of scanned documents: Tesseract")
            : t("OCR of scanned documents: vision model when it fits next to the loaded one; for faster OCR install Tesseract ({command})", { command: status.ocr.install.tesseract });
        // Where it runs: CarlEgid's llama-server (CPU by default), the local library or an Ollama model
        const rr = status.reranker;
        const where = rr.backend === "llamacpp" ? `llama-server, ${String(rr.device || "cpu").toUpperCase()}` : rr.backend;
        const reranker = rr.available ? t("Reranking: {model} ({where})", { model: rr.model, where })
          : rr.mode === "off" ? t("Reranking: off") : t("Reranking: no reranker model installed (optional)");
        // Guided install of a reranker (what it brings, what it needs here: RAM / VRAM) and the formats of this computer
        const suggested = rr.guide ? [rr.guide.model, rr.guide.memory_mb && `${rr.guide.memory_mb} MB`, rr.guide.license]
          .filter(Boolean).join(" · ") : "";
        const guide = rr.guide && !rr.available && rr.mode !== "off"
          ? el("div.memory-item-meta", {}, [el("span", { text: `${rr.guide.explanation} ${suggested} ` }),
            el("code", { text: rr.guide.steps.join(" && ") })])
          : null;
        // Formats that need a missing package or program (LibreOffice, Calibre, MuPDF...): grouped by what to install
        const details = status.unavailable_details || {};
        const needs = {};
        Object.entries(status.unavailable_formats || {}).forEach(([extension, pkg]) => {
          const kind = (details[extension] || {}).kind || "package";
          (needs[`${kind}\u0000${pkg}`] = needs[`${kind}\u0000${pkg}`] || []).push(extension);
        });
        const unavailable = Object.entries(needs).map(([key, extensions]) => {
          const [kind, name] = key.split("\u0000");
          const extension = extensions.join(" ");
          return kind === "program" ? t("{extension}: needs the program {program}", { extension, program: name })
            : t("{extension} needs the package {package}", { extension, package: name });
        });
        const formats = status.formats
          ? el("div.memory-item-meta", { text: t("Formats: {list}", { list: status.formats.join(" ") }) + (unavailable.length ? ` · ${unavailable.join(", ")}` : "") })
          : null;
        clear(capabilities).append(...[el("span", { text: `${ocr} · ${reranker}` }), guide, formats].filter(Boolean));
      } catch (_) { /* older engine: nothing to show */ }
    };

    this.loadCollections().then(() => { renderCollections(); refresh(); });
    showCapabilities();
    this.timer = setInterval(refresh, REFRESH_MS);
  }
}
