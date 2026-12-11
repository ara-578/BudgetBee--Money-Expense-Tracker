document.addEventListener("DOMContentLoaded", () => {
    const widget = document.querySelector(".cashly-widget");
    const launcher = document.getElementById("cashlyWidgetLauncher");
    const panel = document.getElementById("cashlyWidgetPanel");
    const closeButton = document.getElementById("cashlyWidgetClose");
    const form = document.getElementById("cashlyWidgetForm");
    const input = document.getElementById("cashlyWidgetInput");
    const sendButton = document.getElementById("cashlyWidgetSend");
    const messages = document.getElementById("cashlyWidgetMessages");
    const typing = document.getElementById("cashlyWidgetTyping");
    if (!widget || !launcher || !panel || !form || !input || !sendButton || !messages || !typing) return;

    const apiUrl = widget.dataset.apiUrl;
    const historyUrl = widget.dataset.historyUrl;
    let historyLoaded = false;

    function csrfToken() {
        const cookie = document.cookie
            .split("; ")
            .find(item => item.startsWith("csrftoken="));
        if (cookie) return decodeURIComponent(cookie.slice("csrftoken=".length));
        const hidden = form.querySelector('input[name="csrfmiddlewaretoken"]');
        return hidden ? hidden.value : "";
    }

    function scrollLatest() {
        messages.scrollTop = messages.scrollHeight;
    }

    function addMessage(text, role, createdAt) {
        const row = document.createElement("div");
        row.className = `cashly-widget-message ${role}`;
        if (role === "assistant") {
            const avatar = document.createElement("img");
            avatar.className = "cashly-widget-avatar";
            avatar.src = widget.dataset.robotUrl;
            avatar.alt = "";
            row.appendChild(avatar);
        }

        const content = document.createElement("div");
        content.className = "cashly-widget-message-content";
        if (role === "assistant") {
            const name = document.createElement("span");
            name.className = "cashly-widget-name";
            name.textContent = "Cashly";
            content.appendChild(name);
        }
        const bubble = document.createElement("div");
        bubble.className = "cashly-widget-bubble";
        bubble.textContent = text;
        if (role === "assistant" && window.CashlyFormat) {
            window.CashlyFormat.formatBubble(bubble);
        }
        content.appendChild(bubble);
        const timestamp = createdAt ? new Date(createdAt) : new Date();
        const time = document.createElement("time");
        time.className = "cashly-widget-time";
        time.dateTime = timestamp.toISOString();
        time.textContent = timestamp.toLocaleTimeString([], {
            hour: "2-digit",
            minute: "2-digit"
        });
        content.appendChild(time);
        row.appendChild(content);
        messages.insertBefore(row, typing);
        scrollLatest();
        return content;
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
        badge.textContent = isIncome ? "Income" : "Expense";
        const amount = document.createElement("strong");
        amount.className = "cashly-tx-amount";
        amount.textContent = formatRupees(preview.amount);
        top.append(badge, amount);
        const sub = document.createElement("div");
        sub.className = "cashly-tx-widget-sub";
        sub.textContent = `${preview.category || "—"} · ${preview.date || "—"} · ${(preview.payment_method || "other").toUpperCase()}`;
        card.append(top, sub);
        content.appendChild(card);
        scrollLatest();
    }

    function addConfirmationActions(confirmationType) {
        const actions = document.createElement("div");
        actions.className = "cashly-widget-actions";
        const options = confirmationType === "delete"
            ? [["yes", "Confirm delete"], ["cancel", "Cancel"]]
            : [
                ["yes", confirmationType === "edit" ? "Confirm update" : "Confirm"],
                ["edit", "Edit"],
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
        scrollLatest();
    }

    async function requestJson(url, options) {
        const response = await fetch(url, options);
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.reply || data.error || "Cashly could not complete the request.");
        }
        return data;
    }

    async function loadHistory() {
        if (historyLoaded) return;
        historyLoaded = true;
        try {
            const data = await requestJson(historyUrl, { headers: { "Accept": "application/json" } });
            if (data.messages.length) {
                data.messages.forEach(item => addMessage(item.content, item.role, item.created_at));
            }
        } catch (error) {
            historyLoaded = false;
            addMessage(error.message || "Chat history could not be loaded.", "assistant");
        }
    }

    async function sendMessage(rawMessage) {
        const message = rawMessage.trim();
        if (!message || sendButton.disabled) return;
        messages.querySelectorAll(".cashly-widget-actions").forEach(node => node.remove());
        addMessage(message, "user");
        input.value = "";
        input.disabled = true;
        sendButton.disabled = true;
        typing.hidden = false;
        scrollLatest();
        try {
            const data = await requestJson(apiUrl, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": csrfToken()
                },
                body: JSON.stringify({ message })
            });
            const assistantContent = addMessage(data.reply, "assistant");
            if (data.data && data.data.transaction_preview) {
                addTransactionPreviewCard(assistantContent, data.data.transaction_preview);
            }
            if (data.confirmation_required) addConfirmationActions(data.confirmation_type);
        } catch (error) {
            addMessage(error.message || "Cashly could not respond. Please try again.", "assistant");
        } finally {
            typing.hidden = true;
            input.disabled = false;
            sendButton.disabled = false;
            input.focus();
            scrollLatest();
        }
    }

    function setOpen(open) {
        widget.classList.toggle("is-open", open);
        launcher.setAttribute("aria-expanded", String(open));
        panel.setAttribute("aria-hidden", String(!open));
        if (open) {
            panel.removeAttribute("inert");
            loadHistory();
            window.setTimeout(() => input.focus(), 120);
        } else {
            panel.setAttribute("inert", "");
            launcher.focus();
        }
    }

    launcher.addEventListener("click", () => {
        setOpen(launcher.getAttribute("aria-expanded") !== "true");
    });
    if (closeButton) closeButton.addEventListener("click", () => setOpen(false));
    document.addEventListener("keydown", event => {
        if (event.key === "Escape" && launcher.getAttribute("aria-expanded") === "true") {
            setOpen(false);
        }
    });
    form.addEventListener("submit", event => {
        event.preventDefault();
        sendMessage(input.value);
    });
    document.querySelectorAll("[data-widget-message]").forEach(button => {
        button.addEventListener("click", () => sendMessage(button.dataset.widgetMessage || ""));
    });
});
