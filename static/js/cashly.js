document.addEventListener("DOMContentLoaded", () => {
    const page = document.querySelector(".cashly-page");
    const form = document.getElementById("cashlyForm");
    const input = document.getElementById("cashlyInput");
    const sendButton = document.getElementById("cashlySend");
    const clearButton = document.getElementById("cashlyClear");
    const messages = document.getElementById("cashlyMessages");
    const typing = document.getElementById("cashlyTyping");
    const chat = document.querySelector(".cashly-chat");
    const chatToggle = document.getElementById("cashlyToggle");
    const chatBody = document.getElementById("cashlyChatBody");
    const attachmentInput = document.getElementById("cashlyFileInput");
    const attachmentPreviews = document.getElementById("cashlyFilePreview");
    const attachmentName = document.getElementById("cashlyFileName");
    const attachmentRemove = document.getElementById("cashlyFileRemove");
    let selectedFiles = [];

    if (!page || !form || !input || !sendButton || !messages || !typing) return;

    const apiUrl = page.dataset.apiUrl;
    const clearUrl = page.dataset.clearUrl;
    const historyUrl = page.dataset.historyUrl;
    const newChatUrl = page.dataset.newChatUrl;
    const deleteUrlTemplate = page.dataset.deleteUrlTemplate;

    if (chat && chatToggle && chatBody) {
        chatToggle.addEventListener("click", () => {
            const expanded = chatToggle.getAttribute("aria-expanded") === "true";
            const nextExpanded = !expanded;
            const label = nextExpanded ? "Collapse Cashly chat" : "Expand Cashly chat";

            chat.classList.toggle("is-collapsed", !nextExpanded);
            chatToggle.setAttribute("aria-expanded", String(nextExpanded));
            chatToggle.setAttribute("aria-label", label);
            chatToggle.title = label;
            chatToggle.querySelector("[aria-hidden='true']").textContent =
                nextExpanded ? "−" : "+";

            if (nextExpanded) {
                chatBody.removeAttribute("inert");
                chatBody.removeAttribute("aria-hidden");
            } else {
                chatBody.setAttribute("inert", "");
                chatBody.setAttribute("aria-hidden", "true");
            }
        });
    }

    function csrfToken() {
        const cookie = document.cookie
            .split("; ")
            .find(item => item.startsWith("csrftoken="));
        if (cookie) return decodeURIComponent(cookie.slice("csrftoken=".length));
        const hidden = form.querySelector('input[name="csrfmiddlewaretoken"]');
        return hidden ? hidden.value : "";
    }

    function scrollToLatest() {
        messages.scrollTop = messages.scrollHeight;
    }

    function createMessageMenu(role) {
        const menuWrap = document.createElement("div");
        menuWrap.className = "cashly-msg-menu-wrap";
        const menuButton = document.createElement("button");
        menuButton.type = "button";
        menuButton.className = "cashly-msg-menu-btn";
        menuButton.setAttribute("aria-label", "Message options");
        menuButton.setAttribute("aria-expanded", "false");
        menuButton.textContent = "⋮";
        const menu = document.createElement("div");
        menu.className = "cashly-msg-menu";
        menu.setAttribute("role", "menu");
        menu.hidden = true;
        if (role === "assistant") {
            const copyButton = document.createElement("button");
            copyButton.type = "button";
            copyButton.className = "cashly-copy-btn";
            copyButton.setAttribute("role", "menuitem");
            copyButton.textContent = "Copy response";
            menu.appendChild(copyButton);
        }
        const deleteButton = document.createElement("button");
        deleteButton.type = "button";
        deleteButton.className = "cashly-delete-msg-btn is-danger";
        deleteButton.setAttribute("role", "menuitem");
        deleteButton.textContent = "Delete message";
        menu.appendChild(deleteButton);
        menuWrap.append(menuButton, menu);
        return menuWrap;
    }

    function addMessage(text, role, messageId = null, createdAt = null) {
        const row = document.createElement("div");
        row.className = `cashly-message ${role === "user" ? "user-row" : "assistant-row"}`;
        if (messageId) row.dataset.messageId = String(messageId);

        if (role === "assistant") {
            const avatar = document.createElement("img");
            avatar.className = "cashly-message-avatar";
            avatar.src = page.dataset.robotUrl;
            avatar.alt = "";
            row.appendChild(avatar);
        }

        const content = document.createElement("div");
        content.className = "cashly-message-content";

        if (role === "assistant") {
            const name = document.createElement("span");
            name.className = "cashly-message-name";
            name.textContent = "Cashly";
            content.appendChild(name);
        }

        const bubbleWrap = document.createElement("div");
        bubbleWrap.className = "cashly-bubble-wrap";
        const bubble = document.createElement("div");
        bubble.className = "cashly-bubble";
        bubble.textContent = text;
        if (role === "assistant" && window.CashlyFormat) {
            window.CashlyFormat.formatBubble(bubble);
        }
        bubbleWrap.appendChild(bubble);

        if (messageId) {
            const menuWrap = document.createElement("div");
            menuWrap.className = "cashly-msg-menu-wrap";
            const menuButton = document.createElement("button");
            menuButton.type = "button";
            menuButton.className = "cashly-msg-menu-btn";
            menuButton.setAttribute("aria-label", "Message options");
            menuButton.setAttribute("aria-expanded", "false");
            menuButton.textContent = "⋮";
            const menu = document.createElement("div");
            menu.className = "cashly-msg-menu";
            menu.setAttribute("role", "menu");
            menu.hidden = true;
            if (role === "assistant") {
                const copyButton = document.createElement("button");
                copyButton.type = "button";
                copyButton.className = "cashly-copy-btn";
                copyButton.setAttribute("role", "menuitem");
                copyButton.textContent = "Copy response";
                menu.appendChild(copyButton);
            }
            const deleteButton = document.createElement("button");
            deleteButton.type = "button";
            deleteButton.className = "cashly-delete-msg-btn is-danger";
            deleteButton.setAttribute("role", "menuitem");
            deleteButton.textContent = "Delete message";
            menu.append(deleteButton);
            menuWrap.append(menuButton, menu);
            bubbleWrap.appendChild(menuWrap);
        }
        content.appendChild(bubbleWrap);

        const time = document.createElement("time");
        time.className = "cashly-message-time";
        const timestamp = createdAt ? new Date(createdAt) : new Date();
        time.dateTime = timestamp.toISOString();
        time.textContent = timestamp.toLocaleTimeString([], {
            hour: "2-digit",
            minute: "2-digit"
        });
        content.appendChild(time);
        row.appendChild(content);
        messages.insertBefore(row, typing);
        scrollToLatest();
        return content;
    }

    function addCategoryChart(content, categories) {
        const chart = document.createElement("div");
        chart.className = "cashly-inline-chart";
        chart.setAttribute("aria-label", "Top expense category shares");

        const heading = document.createElement("strong");
        heading.textContent = "Top categories this month";
        chart.appendChild(heading);

        categories.forEach(category => {
            if (!category || typeof category.name !== "string") return;
            const percentage = Number(category.percentage);
            if (!Number.isFinite(percentage)) return;

            const row = document.createElement("div");
            row.className = "cashly-chart-row";
            const label = document.createElement("span");
            label.textContent = category.name;
            const value = document.createElement("span");
            value.textContent = `${Math.max(0, Math.min(100, percentage)).toFixed(0)}%`;
            const track = document.createElement("div");
            track.className = "cashly-chart-track";
            const fill = document.createElement("div");
            fill.className = "cashly-chart-fill";
            fill.style.width = `${Math.max(0, Math.min(100, percentage))}%`;
            track.appendChild(fill);
            row.append(label, value, track);
            chart.appendChild(row);
        });

        content.appendChild(chart);
        scrollToLatest();
    }

    function formatFileSize(size) {
        if (size < 1024 * 1024) return `${Math.max(1, Math.round(size / 1024))} KB`;
        return `${(size / (1024 * 1024)).toFixed(1)} MB`;
    }

    function renderAttachmentPreviews() {
        if (!attachmentPreviews) return;
        if (!selectedFiles.length) {
            attachmentPreviews.hidden = true;
            if (attachmentName) attachmentName.textContent = "";
            return;
        }
        if (attachmentName) {
            attachmentName.textContent = selectedFiles
                .map(file => `${file.name} (${formatFileSize(file.size)})`)
                .join(", ");
        }
        attachmentPreviews.hidden = false;
    }

    function addSelectedFiles(files) {
        const allowed = new Set([
            ".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff",
            ".avif", ".heic", ".heif", ".csv", ".txt", ".md", ".json", ".xml",
            ".html", ".htm", ".rtf", ".docx", ".xlsx", ".pptx"
        ]);
        const next = [];
        Array.from(files).forEach(file => {
            const extension = "." + file.name.split(".").pop().toLowerCase();
            if (!allowed.has(extension) || file.size > 25 * 1024 * 1024) return;
            next.push(file);
        });
        const combined = [...selectedFiles, ...next].slice(0, 5);
        selectedFiles = combined;
        renderAttachmentPreviews();
    }

    if (attachmentInput) {
        attachmentInput.addEventListener("change", () => addSelectedFiles(attachmentInput.files));
    }
    if (attachmentRemove) {
        attachmentRemove.addEventListener("click", () => {
            selectedFiles = [];
            if (attachmentInput) attachmentInput.value = "";
            renderAttachmentPreviews();
        });
    }
    if (form) {
        ["dragenter", "dragover"].forEach(type => form.addEventListener(type, event => {
            event.preventEventDefault?.();
            event.preventDefault();
            form.classList.add("is-dragging");
        }));
        ["dragleave", "drop"].forEach(type => form.addEventListener(type, event => {
            event.preventDefault();
            form.classList.remove("is-dragging");
        }));
        form.addEventListener("drop", event => addSelectedFiles(event.dataTransfer?.files || []));
    }

    function formatRupees(val) {
        const num = Number(val);
        if (!Number.isFinite(num)) return `₹${val}`;
        return "₹" + num.toLocaleString("en-IN", {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2
        });
    }

    function addTransactionPreviewCard(content, preview) {
        if (!preview) return;
        const card = document.createElement("div");
        const isIncome = preview.transaction_type === "income";
        card.className = `cashly-tx-card ${isIncome ? "is-income" : "is-expense"}`;

        const top = document.createElement("div");
        top.className = "cashly-tx-card-top";
        const badge = document.createElement("span");
        badge.className = "cashly-tx-badge";
        const modeText = preview.mode === "delete" ? " · Delete" : preview.mode === "edit" ? " · Update" : "";
        badge.textContent = `${isIncome ? "Income" : "Expense"}${modeText}`;
        const amount = document.createElement("strong");
        amount.className = "cashly-tx-amount";
        amount.textContent = formatRupees(preview.amount);
        top.append(badge, amount);

        const meta = document.createElement("div");
        meta.className = "cashly-tx-meta";
        [
            ["Category", preview.category || "—"],
            ["Date", preview.date || "—"],
            ["Method", (preview.payment_method || "other").toUpperCase()],
            ["Note", preview.description || "—"]
        ].forEach(([label, val]) => {
            const cell = document.createElement("span");
            const k = document.createElement("small");
            k.textContent = label;
            const v = document.createElement("span");
            v.textContent = val;
            cell.append(k, v);
            meta.appendChild(cell);
        });

        card.append(top, meta);
        content.appendChild(card);
        scrollToLatest();
    }

    function addUploadedFileCards(content, uploads) {
        if (!Array.isArray(uploads) || !uploads.length) return;
        const list = document.createElement("div");
        list.className = "cashly-uploaded-list";
        uploads.forEach(upload => {
            if (!upload) return;
            const card = document.createElement("article");
            card.className = "cashly-uploaded-card";
            const preview = document.createElement("div");
            preview.className = "cashly-uploaded-preview";
            const mime = (upload.mime_type || "").toLowerCase();
            if (mime.startsWith("image/")) {
                const image = document.createElement("img");
                image.src = upload.view_url;
                image.alt = upload.name || "Uploaded bill";
                preview.appendChild(image);
            } else if (mime === "application/pdf") {
                const frame = document.createElement("iframe");
                frame.src = `${upload.view_url}#toolbar=0`;
                frame.title = upload.name || "Uploaded PDF bill";
                preview.appendChild(frame);
            } else {
                preview.textContent = "FILE";
            }
            const details = document.createElement("div");
            details.className = "cashly-uploaded-details";
            const title = document.createElement("strong");
            title.textContent = upload.name || "Uploaded bill";
            const meta = document.createElement("span");
            meta.textContent = `${formatFileSize(upload.size_bytes || 0)} · ${upload.status || "uploaded"}`;
            details.append(title, meta);
            const actions = document.createElement("div");
            actions.className = "cashly-uploaded-actions";
            const view = document.createElement("a");
            view.href = upload.view_url;
            view.target = "_blank";
            view.rel = "noopener";
            view.textContent = "View";
            const download = document.createElement("a");
            download.href = upload.download_url;
            download.textContent = "Download";
            actions.append(view, download);
            card.append(preview, details, actions);
            list.appendChild(card);
        });
        content.appendChild(list);
        scrollToLatest();
    }

    function addLocalAttachmentPreviews(row, files) {
        if (!row || !Array.isArray(files) || !files.length) return;
        const bubbleWrap = row.querySelector(".cashly-bubble-wrap");
        if (!bubbleWrap) return;
        const list = document.createElement("div");
        list.className = "cashly-uploaded-list";
        files.forEach(file => {
            const card = document.createElement("article");
            card.className = "cashly-uploaded-card";
            const preview = document.createElement("div");
            preview.className = "cashly-uploaded-preview";
            if (file.type.startsWith("image/")) {
                const image = document.createElement("img");
                image.src = URL.createObjectURL(file);
                image.alt = file.name;
                image.onload = () => URL.revokeObjectURL(image.src);
                preview.appendChild(image);
            } else if (file.type === "application/pdf") {
                preview.textContent = "PDF";
            } else {
                preview.textContent = "FILE";
            }
            const details = document.createElement("div");
            details.className = "cashly-uploaded-details";
            const title = document.createElement("strong");
            title.textContent = file.name;
            const meta = document.createElement("span");
            meta.textContent = formatFileSize(file.size);
            details.append(title, meta);
            card.append(preview, details);
            list.appendChild(card);
        });
        bubbleWrap.appendChild(list);
    }

    function addReceiptCards(content, receipts) {
        const list = document.createElement("div");
        list.className = "cashly-receipt-list";
        receipts.slice(0, 12).forEach((receipt, index) => {
            if (!receipt) return;
            const card = document.createElement("article");
            card.className = "cashly-receipt-card";

            const preview = document.createElement("div");
            preview.className = "cashly-receipt-preview";
            const fileType = (receipt.file_type || "").toLowerCase();
            if (["jpg", "jpeg", "png", "webp"].includes(fileType)) {
                const image = document.createElement("img");
                image.src = receipt.view_url;
                image.alt = receipt.description || "Uploaded receipt";
                preview.appendChild(image);
            } else if (fileType === "pdf") {
                const frame = document.createElement("iframe");
                frame.src = `${receipt.view_url}#toolbar=0`;
                frame.title = receipt.filename || "Uploaded PDF receipt";
                preview.appendChild(frame);
            } else {
                preview.textContent = "Receipt";
            }

            const details = document.createElement("div");
            details.className = "cashly-receipt-details";
            const title = document.createElement("strong");
            title.textContent = `${index + 1}. ${receipt.description || "Expense"}`;
            const meta = document.createElement("span");
            meta.textContent = `${receipt.date} · ${receipt.category} · ${formatRupees(receipt.amount)}`;
            const filename = document.createElement("small");
            filename.textContent = receipt.filename || "";
            const uploadDate = document.createElement("small");
            uploadDate.textContent = `Uploaded: ${receipt.uploaded_at || "Unavailable"}`;
            const billDate = document.createElement("small");
            billDate.textContent = `Bill date: ${receipt.bill_date || "Unavailable"}`;
            const dueDate = document.createElement("small");
            dueDate.textContent = `Due date: ${receipt.due_date || "Unavailable"}`;
            details.append(title, meta, filename, uploadDate, billDate, dueDate);

            const actions = document.createElement("div");
            actions.className = "cashly-receipt-actions";
            const open = document.createElement("a");
            open.href = receipt.view_url;
            open.target = "_blank";
            open.rel = "noopener noreferrer";
            open.textContent = "View Full Bill";
            const download = document.createElement("a");
            download.href = receipt.download_url;
            download.textContent = "Download";
            actions.append(open, download);

            card.append(preview, details, actions);
            list.appendChild(card);
        });
        content.appendChild(list);
        scrollToLatest();
    }

    function addTransactionListCards(content, transactions) {
        const list = document.createElement("div");
        list.className = "cashly-tx-list";
        transactions.slice(0, 6).forEach(tx => {
            if (!tx || !tx.id) return;
            const isIncome = tx.type === "income";
            const item = document.createElement("div");
            item.className = `cashly-tx-item ${isIncome ? "is-income" : "is-expense"}`;

            const info = document.createElement("div");
            info.className = "cashly-tx-item-info";
            const title = document.createElement("strong");
            title.textContent = `${tx.category || "Transaction"} · ${formatRupees(tx.amount)}`;
            const sub = document.createElement("span");
            sub.textContent = `${tx.date} · ${(tx.payment_method || "other").toUpperCase()} · ${tx.description || ""}`;
            info.append(title, sub);

            const btns = document.createElement("div");
            btns.className = "cashly-tx-item-actions";
            const detailsBtn = document.createElement("button");
            detailsBtn.type = "button";
            detailsBtn.textContent = "Details";
            detailsBtn.addEventListener("click", () => sendMessage(`Show details of transaction #${tx.id}`, "Transaction details"));
            const editBtn = document.createElement("button");
            editBtn.type = "button";
            editBtn.textContent = "Edit";
            editBtn.addEventListener("click", () => sendMessage(`Edit transaction #${tx.id}`, "Edit transaction"));
            const delBtn = document.createElement("button");
            delBtn.type = "button";
            delBtn.className = "is-danger";
            delBtn.textContent = "Delete";
            delBtn.addEventListener("click", () => sendMessage(`Delete transaction #${tx.id}`, "Delete transaction"));
            btns.append(detailsBtn, editBtn, delBtn);

            item.append(info, btns);
            list.appendChild(item);
        });
        if (list.children.length) {
            content.appendChild(list);
            scrollToLatest();
        }
    }

    function addSourceChips(content, sources) {
        if (!Array.isArray(sources) || !sources.length) return;
        const wrap = document.createElement("div");
        wrap.className = "cashly-source-chips";
        sources.forEach(src => {
            const chip = document.createElement("span");
            chip.className = "cashly-source-chip";
            chip.textContent = src;
            wrap.appendChild(chip);
        });
        content.appendChild(wrap);
        scrollToLatest();
    }

    function addConfirmationActions(confirmationType) {
        const actions = document.createElement("div");
        actions.className = "cashly-response-actions";

        const options = confirmationType === "delete"
            ? [["yes", "Confirm delete"], ["cancel", "Cancel"]]
            : [
                ["yes", confirmationType === "edit" ? "Confirm update" : "Confirm and save"],
                ["edit", "Edit details"],
                ["cancel", "Cancel"]
            ];
        options.forEach(([message, label]) => {
            const button = document.createElement("button");
            button.type = "button";
            button.textContent = label;
            button.addEventListener("click", () => sendMessage(message));
            actions.appendChild(button);
        });

        messages.insertBefore(actions, typing);
        scrollToLatest();
    }

    async function postJson(url, payload) {
        const isForm = payload instanceof FormData;
        const response = await fetch(url, {
            method: "POST",
            headers: isForm ? {"X-CSRFToken": csrfToken()} : {
                "Content-Type": "application/json",
                "X-CSRFToken": csrfToken()
            },
            body: isForm ? payload : JSON.stringify(payload)
        });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.reply || data.error || "Cashly could not complete the request.");
        }
        return data;
    }

    function postMultipart(url, formData) {
        const progress = document.getElementById("cashlyUploadProgress");
        const progressBar = document.getElementById("cashlyUploadProgressBar");
        if (progress) progress.hidden = false;
        if (progressBar) progressBar.value = 0;
        return new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest();
            xhr.open("POST", url, true);
            xhr.setRequestHeader("X-CSRFToken", csrfToken());
            xhr.upload.addEventListener("progress", event => {
                if (!event.lengthComputable || !progressBar) return;
                progressBar.value = Math.round((event.loaded / event.total) * 100);
            });
            xhr.addEventListener("load", () => {
                let data = {};
                try {
                    data = JSON.parse(xhr.responseText);
                } catch (error) {
                    data = { error: "Cashly could not read the upload response." };
                }
                if (progress) progress.hidden = true;
                if (xhr.status >= 200 && xhr.status < 300) resolve(data);
                else reject(new Error(data.reply || data.error || "The upload failed."));
            });
            xhr.addEventListener("error", () => {
                if (progress) progress.hidden = true;
                reject(new Error("A network error interrupted the upload."));
            });
            xhr.addEventListener("abort", () => {
                if (progress) progress.hidden = true;
                reject(new Error("The upload was cancelled."));
            });
            xhr.send(formData);
        });
    }

    async function sendMessage(rawMessage, displayMessage = null) {
        const message = rawMessage.trim();
        if ((!message && selectedFiles.length === 0) || sendButton.disabled) return;
        const filesToSend = [...selectedFiles];
        const attachmentLabel = filesToSend.length
            ? ` · ${filesToSend.length} attachment${filesToSend.length === 1 ? "" : "s"}`
            : "";

        messages.querySelectorAll(".cashly-response-actions").forEach(node => node.remove());
        const userRow = addMessage(
            displayMessage || message || "Summarize the uploaded document." + attachmentLabel,
            "user"
        ).closest(".cashly-message");
        addLocalAttachmentPreviews(userRow, filesToSend);
        input.value = "";
        input.disabled = true;
        sendButton.disabled = true;
        typing.hidden = false;
        scrollToLatest();

        try {
            let data;
            if (filesToSend.length) {
                const formData = new FormData();
                formData.append("message", message);
                filesToSend.forEach(file => formData.append("attachments", file));
                data = await postMultipart(apiUrl, formData);
            } else {
                data = await postJson(apiUrl, { message });
            }
            messages.querySelectorAll(".cashly-response-actions").forEach(node => node.remove());
            if (data.cleared) {
                const coinField = messages.querySelector(".cashly-coin-field");
                Array.from(messages.children).forEach(child => {
                    if (child !== typing && child !== coinField) child.remove();
                });
            }
            if (data.user_message_id && userRow) {
                userRow.dataset.messageId = String(data.user_message_id);
                const menuWrap = createMessageMenu("user");
                userRow.querySelector(".cashly-bubble-wrap")?.appendChild(menuWrap);
            }
            const assistantContent = addMessage(data.reply, "assistant", data.assistant_message_id);
            if (data.data && data.data.transaction_preview) {
                addTransactionPreviewCard(assistantContent, data.data.transaction_preview);
            }
            if (
                data.data
                && Array.isArray(data.data.transactions)
                && data.data.transactions.length
            ) {
                addTransactionListCards(assistantContent, data.data.transactions);
            }
            if (
                data.data
                && Array.isArray(data.data.receipts)
                && data.data.receipts.length
            ) {
                addReceiptCards(assistantContent, data.data.receipts);
            }
            if (
                data.data
                && Array.isArray(data.data.uploads)
                && data.data.uploads.length
            ) {
                addUploadedFileCards(assistantContent, data.data.uploads);
            }
            if (
                data.data
                && Array.isArray(data.data.category_breakdown)
                && data.data.category_breakdown.length
            ) {
                addCategoryChart(assistantContent, data.data.category_breakdown);
            }
            if (Array.isArray(data.sources) && data.sources.length) {
                addSourceChips(assistantContent, data.sources);
            }
            if (data.confirmation_required) addConfirmationActions(data.confirmation_type);
        } catch (error) {
            addMessage(error.message || "Cashly could not respond. Please try again.", "assistant");
        } finally {
            typing.hidden = true;
            input.disabled = false;
            sendButton.disabled = false;
                selectedFiles = [];
                if (attachmentInput) attachmentInput.value = "";
                renderAttachmentPreviews();
            input.focus();
            scrollToLatest();
        }
    }

    form.addEventListener("submit", event => {
        event.preventDefault();
        sendMessage(input.value);
    });

    document.querySelectorAll(".cashly-prompts [data-message]").forEach(button => {
        button.addEventListener("click", () => sendMessage(button.dataset.message || ""));
    });
    document.querySelectorAll(".cashly-prompts [data-upload-prompt]").forEach(button => {
        button.addEventListener("click", () => {
            if (attachmentInput) {
                attachmentInput.click();
            }
        });
    });

    const modal = document.getElementById("cashlyConfirmModal");
    const modalTitle = document.getElementById("cashlyModalTitle");
    const modalDesc = document.getElementById("cashlyModalDesc");
    const modalCancel = document.getElementById("cashlyModalCancel");
    const modalConfirm = document.getElementById("cashlyModalConfirm");
    let modalAction = null;

    function showConfirmation(title, description, label, action) {
        if (!modal) return;
        modalTitle.textContent = title;
        modalDesc.textContent = description;
        modalConfirm.textContent = label;
        modalAction = action;
        modal.hidden = false;
        modalConfirm.focus();
    }

    function closeConfirmation() {
        if (modal) modal.hidden = true;
        modalAction = null;
    }

    if (modalCancel) modalCancel.addEventListener("click", closeConfirmation);
    if (modal) modal.addEventListener("click", event => {
        if (event.target === modal) closeConfirmation();
    });
    if (modalConfirm) modalConfirm.addEventListener("click", async () => {
        if (typeof modalAction === "function") await modalAction();
        closeConfirmation();
    });

    async function clearConversation() {
        try {
            const data = await postJson(clearUrl, {});
            const coinField = messages.querySelector(".cashly-coin-field");
            Array.from(messages.children).forEach(child => {
                if (child !== typing && child !== coinField) child.remove();
            });
            showToast(data.reply || "Conversation cleared.");
        } catch (error) {
            showToast(error.message || "Chat history could not be cleared.", true);
        }
    }

    function requestClearConfirmation() {
        showConfirmation(
            "Clear Entire Conversation?",
            "This hides all messages in this chat. Your income, expenses, budgets, and receipts will remain unchanged.",
            "Clear Conversation",
            clearConversation
        );
    }

    [clearButton, document.getElementById("cashlyClearTop")].forEach(button => {
        if (button) button.addEventListener("click", requestClearConfirmation);
    });

    function showToast(text, isError = false) {
        const toast = document.getElementById("cashlyToast");
        if (!toast) return;
        toast.textContent = text;
        toast.classList.toggle("is-error", isError);
        toast.hidden = false;
        window.clearTimeout(showToast.timer);
        showToast.timer = window.setTimeout(() => { toast.hidden = true; }, 3200);
    }

    async function deleteMessage(row) {
        const messageId = row?.dataset.messageId;
        if (!messageId) return;
        showConfirmation(
            "Delete this message?",
            "Only this chat message will be removed. Your financial transactions and receipts will not change.",
            "Delete Message",
            async () => {
                try {
                    const url = deleteUrlTemplate.replace("/0/", `/${messageId}/`);
                    const response = await fetch(url, {
                        method: "POST",
                        headers: {
                            "Content-Type": "application/json",
                            "X-CSRFToken": csrfToken()
                        },
                        body: "{}"
                    });
                    const data = await response.json();
                    if (!response.ok) throw new Error(data.error || "Message could not be deleted.");
                    row.classList.add("is-deleting");
                    window.setTimeout(() => row.remove(), 160);
                    showToast("Message deleted.");
                } catch (error) {
                    showToast(error.message || "Message could not be deleted.", true);
                }
            }
        );
    }

    messages.addEventListener("click", async event => {
        const menuButton = event.target.closest(".cashly-msg-menu-btn");
        if (menuButton) {
            const wrap = menuButton.closest(".cashly-msg-menu-wrap");
            const menu = wrap.querySelector(".cashly-msg-menu");
            const opening = menu.hidden;
            messages.querySelectorAll(".cashly-msg-menu").forEach(item => {
                item.hidden = true;
                item.previousElementSibling?.setAttribute("aria-expanded", "false");
                item.parentElement?.classList.remove("is-open");
            });
            menu.hidden = !opening;
            menuButton.setAttribute("aria-expanded", String(opening));
            wrap.classList.toggle("is-open", opening);
            return;
        }

        const copyButton = event.target.closest(".cashly-copy-btn");
        if (copyButton) {
            const bubble = copyButton.closest(".cashly-bubble-wrap")?.querySelector(".cashly-bubble");
            if (bubble) {
                try {
                    await navigator.clipboard.writeText(bubble.innerText);
                    showToast("Response copied.");
                } catch (error) {
                    showToast("Copy failed.", true);
                }
            }
            return;
        }

        const deleteButton = event.target.closest(".cashly-delete-msg-btn");
        if (deleteButton) deleteMessage(deleteButton.closest(".cashly-message"));
    });

    document.addEventListener("click", event => {
        if (!event.target.closest(".cashly-msg-menu-wrap")) {
            messages.querySelectorAll(".cashly-msg-menu").forEach(menu => {
                menu.hidden = true;
                menu.previousElementSibling?.setAttribute("aria-expanded", "false");
                menu.parentElement?.classList.remove("is-open");
            });
        }
    });

    const moreButton = document.getElementById("cashlyMoreBtn");
    const moreMenu = document.getElementById("cashlyMoreMenu");
    if (moreButton && moreMenu) {
        moreButton.addEventListener("click", () => {
            moreMenu.hidden = !moreMenu.hidden;
            moreButton.setAttribute("aria-expanded", String(!moreMenu.hidden));
        });
        document.getElementById("cashlyClear")?.addEventListener("click", () => {
            moreMenu.hidden = true;
            moreButton.setAttribute("aria-expanded", "false");
            requestClearConfirmation();
        });
    }

    const newChatButton = document.getElementById("cashlyNewChat");
    if (newChatButton && newChatUrl) {
        newChatButton.addEventListener("click", async () => {
            try {
                await postJson(newChatUrl, {});
                const coinField = messages.querySelector(".cashly-coin-field");
                Array.from(messages.children).forEach(child => {
                    if (child !== typing && child !== coinField) child.remove();
                });
                if (coinField) {
                    const welcome = document.createElement("section");
                    welcome.className = "cashly-welcome";
                    welcome.setAttribute("aria-label", "Welcome from Cashly");
                    welcome.innerHTML = `
                        <div class="cashly-welcome-mascot">
                            <span class="cashly-welcome-ring" aria-hidden="true"></span>
                            <img class="cashly-message-avatar" src="${page.dataset.robotUrl}" alt="Cashly robot mascot">
                            <span class="cashly-welcome-status" aria-label="Cashly is online"></span>
                        </div>
                        <div class="cashly-welcome-copy">
                            <span class="cashly-welcome-kicker">Cashly is online</span>
                            <h2>Good to see you</h2>
                            <p>I’m ready to help you record money, understand spending, and review your BudgetBee finances.</p>
                        </div>`;
                    messages.insertBefore(welcome, typing);
                }
                showToast("New conversation started.");
                input.focus();
            } catch (error) {
                showToast(error.message || "Could not start a new conversation.", true);
            }
        });
    }

    const searchToggle = document.getElementById("cashlySearchToggle");
    const searchBar = document.getElementById("cashlySearchBar");
    const searchInput = document.getElementById("cashlySearchInput");
    const searchClear = document.getElementById("cashlySearchClear");
    if (searchToggle && searchBar) {
        searchToggle.addEventListener("click", () => {
            searchBar.hidden = !searchBar.hidden;
            searchToggle.setAttribute("aria-expanded", String(!searchBar.hidden));
            if (!searchBar.hidden) searchInput?.focus();
        });
        searchInput?.addEventListener("input", () => {
            const query = searchInput.value.trim().toLowerCase();
            messages.querySelectorAll(".cashly-message").forEach(row => {
                row.hidden = Boolean(query) && !row.textContent.toLowerCase().includes(query);
            });
        });
        searchClear?.addEventListener("click", () => {
            if (searchInput) searchInput.value = "";
            messages.querySelectorAll(".cashly-message").forEach(row => { row.hidden = false; });
            searchInput?.focus();
        });
    }

    input.addEventListener("keydown", event => {
        if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            form.requestSubmit();
        }
    });
    input.addEventListener("input", () => {
        input.style.height = "auto";
        input.style.height = `${Math.min(input.scrollHeight, 110)}px`;
    });

    const voiceButton = document.getElementById("cashlyVoiceBtn");
    const voiceCancelButton = document.getElementById("cashlyVoiceCancelBtn");
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    let recognition = null;
    let recording = false;
    let finalTranscript = "";
    let voiceBaseText = "";

    function setRecordingState(active) {
        recording = active;
        if (voiceCancelButton) voiceCancelButton.hidden = !active;
        if (!voiceButton) return;
        voiceButton.classList.toggle("is-recording", active);
        voiceButton.setAttribute(
            "aria-label",
            active ? "Stop voice recording" : "Start voice input",
        );
        voiceButton.title = active ? "Stop voice recording" : "Start voice input";
        voiceButton.innerHTML = active
            ? '<span aria-hidden="true">■</span>'
            : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2M12 19v3"/></svg>';
    }

    voiceCancelButton?.addEventListener("click", () => {
        if (recognition) recognition.abort?.();
        recognition?.stop();
        input.value = voiceBaseText;
        input.dispatchEvent(new Event("input"));
        finalTranscript = "";
        voiceBaseText = "";
        setRecordingState(false);
        showToast("Voice recording cancelled.");
    });

    if (voiceButton) {
        if (!SpeechRecognition) {
            voiceButton.disabled = true;
            voiceButton.title = "Voice input is not supported by this browser";
            voiceButton.setAttribute("aria-label", "Voice input unavailable");
        } else {
            voiceButton.addEventListener("click", async () => {
                if (recording) {
                    recognition?.stop();
                    setRecordingState(false);
                    return;
                }
                if (!navigator.mediaDevices?.getUserMedia) {
                    showToast("Microphone access is unavailable in this browser.", true);
                    return;
                }
                try {
                    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
                    stream.getTracks().forEach(track => track.stop());
                    if (!recognition) {
                        recognition = new SpeechRecognition();
                        recognition.lang = document.documentElement.lang || "en-IN";
                        recognition.interimResults = true;
                        recognition.continuous = false;
                        recognition.addEventListener("start", () => setRecordingState(true));
                        recognition.addEventListener("result", event => {
                            let interim = "";
                            for (let i = event.resultIndex; i < event.results.length; i += 1) {
                                const transcript = event.results[i][0].transcript;
                                if (event.results[i].isFinal) finalTranscript += transcript;
                                else interim += transcript;
                            }
                            input.value = ([voiceBaseText.trim(), finalTranscript.trim(), interim.trim()].filter(Boolean).join(" "));
                            input.dispatchEvent(new Event("input"));
                        });
                        recognition.addEventListener("end", () => setRecordingState(false));
                        recognition.addEventListener("error", event => {
                            setRecordingState(false);
                            const denied = event.error === "not-allowed" || event.error === "service-not-allowed";
                            showToast(
                                denied
                                    ? "Microphone permission was denied. Allow microphone access and try again."
                                    : event.error === "no-speech"
                                        ? "No speech detected. Please try again."
                                        : "Voice recognition could not start or stopped unexpectedly.",
                                true,
                            );
                        });
                    }
                    finalTranscript = "";
                    voiceBaseText = input.value.trim();
                    try {
                        recognition.start();
                    } catch (error) {
                        if (error?.name === "InvalidStateError" && recording) {
                            recognition.stop();
                        } else {
                            throw error;
                        }
                    }
                } catch (error) {
                    setRecordingState(false);
                    showToast(
                        error?.name === "NotAllowedError"
                            ? "Microphone permission was denied. Allow microphone access and try again."
                            : "Could not access the microphone. Check your device settings.",
                        true,
                    );
                }
            });
        }
    }

    document.querySelectorAll(".cashly-prompts [data-action='upload-bill']").forEach(button => {
        button.addEventListener("click", () => attachmentInput?.click());
    });

    if (window.CashlyFormat) {
        messages.querySelectorAll(".assistant-row .cashly-bubble").forEach(window.CashlyFormat.formatBubble);
    }

    const coinField = messages.querySelector(".cashly-coin-field");
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (coinField && !reduceMotion.matches) {
        let parallaxFrame = null;
        let pointerX = 0;
        let pointerY = 0;
        const updateParallax = () => {
            coinField.querySelectorAll("[data-depth]").forEach(item => {
                const depth = Number(item.dataset.depth || 1);
                item.style.setProperty("--parallax-x", `${pointerX * depth * 3}px`);
                item.style.setProperty("--parallax-y", `${pointerY * depth * 2}px`);
            });
            parallaxFrame = null;
        };
        messages.addEventListener("pointermove", event => {
            const rect = messages.getBoundingClientRect();
            pointerX = ((event.clientX - rect.left) / rect.width - 0.5) * 2;
            pointerY = ((event.clientY - rect.top) / rect.height - 0.5) * 2;
            if (!parallaxFrame) parallaxFrame = window.requestAnimationFrame(updateParallax);
        });
        messages.addEventListener("pointerleave", () => {
            pointerX = 0;
            pointerY = 0;
            if (!parallaxFrame) parallaxFrame = window.requestAnimationFrame(updateParallax);
        });
    }

    scrollToLatest();
});
