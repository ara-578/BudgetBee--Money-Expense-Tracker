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

    if (!page || !form || !input || !sendButton || !messages || !typing) return;

    const apiUrl = page.dataset.apiUrl;
    const clearUrl = page.dataset.clearUrl;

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

    function addMessage(text, role) {
        const row = document.createElement("div");
        row.className = `cashly-message ${role === "user" ? "user-row" : "assistant-row"}`;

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

        const bubble = document.createElement("div");
        bubble.className = "cashly-bubble";
        bubble.textContent = text;
        if (role === "assistant" && window.CashlyFormat) {
            window.CashlyFormat.formatBubble(bubble);
        }
        content.appendChild(bubble);

        const time = document.createElement("time");
        time.className = "cashly-message-time";
        time.dateTime = new Date().toISOString();
        time.textContent = new Date().toLocaleTimeString([], {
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
            details.append(title, meta, filename);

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
            const editBtn = document.createElement("button");
            editBtn.type = "button";
            editBtn.textContent = "Edit";
            editBtn.addEventListener("click", () => sendMessage(`Edit transaction #${tx.id}`, "Edit transaction"));
            const delBtn = document.createElement("button");
            delBtn.type = "button";
            delBtn.className = "is-danger";
            delBtn.textContent = "Delete";
            delBtn.addEventListener("click", () => sendMessage(`Delete transaction #${tx.id}`, "Delete transaction"));
            btns.append(editBtn, delBtn);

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
        const response = await fetch(url, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": csrfToken()
            },
            body: JSON.stringify(payload)
        });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.reply || data.error || "Cashly could not complete the request.");
        }
        return data;
    }

    async function sendMessage(rawMessage, displayMessage = null) {
        const message = rawMessage.trim();
        if (!message || sendButton.disabled) return;

        messages.querySelectorAll(".cashly-response-actions").forEach(node => node.remove());
        addMessage(displayMessage || message, "user");
        input.value = "";
        input.disabled = true;
        sendButton.disabled = true;
        typing.hidden = false;
        scrollToLatest();

        try {
            const data = await postJson(apiUrl, { message });
            messages.querySelectorAll(".cashly-response-actions").forEach(node => node.remove());
            if (data.cleared) {
                const coinField = messages.querySelector(".cashly-coin-field");
                Array.from(messages.children).forEach(child => {
                    if (child !== typing && child !== coinField) child.remove();
                });
            }
            const assistantContent = addMessage(data.reply, "assistant");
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

    if (clearButton) {
        clearButton.addEventListener("click", async () => {
            clearButton.disabled = true;
            try {
                const data = await postJson(clearUrl, {});
                const coinField = messages.querySelector(".cashly-coin-field");
                Array.from(messages.children).forEach(child => {
                    if (child !== typing && child !== coinField) child.remove();
                });
                addMessage(data.reply, "assistant");
            } catch (error) {
                addMessage(error.message || "Chat history could not be cleared.", "assistant");
            } finally {
                clearButton.disabled = false;
            }
        });
    }

    if (window.CashlyFormat) {
        messages.querySelectorAll(".cashly-bubble").forEach(window.CashlyFormat.formatBubble);
    }
    scrollToLatest();
});
