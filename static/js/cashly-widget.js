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
    const attachmentInput = document.getElementById("cashlyWidgetAttachments");
    const voiceButton = document.getElementById("cashlyWidgetVoice");
    const voiceCancelButton = document.getElementById("cashlyWidgetVoiceCancel");
    let widgetAttachments = [];
    if (!widget || !launcher || !panel || !form || !input || !sendButton || !messages || !typing) return;

    const apiUrl = widget.dataset.apiUrl;
    const historyUrl = widget.dataset.historyUrl;
    const deleteUrlTemplate = widget.dataset.deleteUrlTemplate;
    const clearUrl = widget.dataset.clearUrl;
    let historyLoaded = false;
    const filePreview = document.getElementById("cashlyWidgetFilePreview");
    const fileName = document.getElementById("cashlyWidgetFileName");
    const fileRemove = document.getElementById("cashlyWidgetFileRemove");

    function renderWidgetFilePreview() {
        if (!filePreview) return;
        if (!widgetAttachments.length) {
            filePreview.hidden = true;
            if (fileName) fileName.textContent = "";
            return;
        }
        if (fileName) {
            fileName.textContent = widgetAttachments
                .map(file => {
                    const size = file.size < 1024 * 1024
                        ? `${Math.max(1, Math.round(file.size / 1024))} KB`
                        : `${(file.size / (1024 * 1024)).toFixed(1)} MB`;
                    return `${file.name} (${size})`;
                })
                .join(", ");
        }
        filePreview.hidden = false;
    }

    if (attachmentInput) {
        attachmentInput.addEventListener("change", () => {
            const allowed = new Set([
                ".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff",
                ".avif", ".heic", ".heif", ".csv", ".txt", ".md", ".json", ".xml",
                ".html", ".htm", ".rtf", ".docx", ".xlsx", ".pptx"
            ]);
            widgetAttachments = Array.from(attachmentInput.files).filter(file => {
                const extension = "." + file.name.split(".").pop().toLowerCase();
                return allowed.has(extension) && file.size <= 25 * 1024 * 1024;
            }).slice(0, 5);
            renderWidgetFilePreview();
        });
    }
    fileRemove?.addEventListener("click", () => {
        widgetAttachments = [];
        if (attachmentInput) attachmentInput.value = "";
        renderWidgetFilePreview();
        renderWidgetFilePreview();
    });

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

    function addMessage(text, role, createdAt, messageId = null) {
        const row = document.createElement("div");
        row.className = `cashly-widget-message ${role}`;
        if (messageId) row.dataset.messageId = String(messageId);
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
        const bubbleWrap = document.createElement("div");
        bubbleWrap.className = "cashly-widget-bubble-wrap";
        bubbleWrap.appendChild(bubble);
        if (messageId) {
            const menuWrap = document.createElement("div");
            menuWrap.className = "cashly-widget-msg-menu-wrap";
            const menuButton = document.createElement("button");
            menuButton.type = "button";
            menuButton.className = "cashly-widget-delete";
            menuButton.textContent = "⋮";
            menuButton.setAttribute("aria-label", "Message options");
            menuButton.setAttribute("aria-expanded", "false");
            const menu = document.createElement("div");
            menu.className = "cashly-widget-msg-menu";
            menu.hidden = true;
            if (role === "assistant") {
                const copyOption = document.createElement("button");
                copyOption.type = "button";
                copyOption.textContent = "Copy Response";
                copyOption.addEventListener("click", async () => {
                    menu.hidden = true;
                    try {
                        await navigator.clipboard.writeText(bubble.innerText);
                        showWidgetToast("Response copied.");
                    } catch (error) {
                        showWidgetToast("Copy failed.", true);
                    }
                });
                menu.appendChild(copyOption);
            }
            const deleteOption = document.createElement("button");
            deleteOption.type = "button";
            deleteOption.className = "is-danger";
            deleteOption.textContent = "Delete Message";
            deleteOption.addEventListener("click", () => {
                menu.hidden = true;
                deleteWidgetMessage(row);
            });
            menu.appendChild(deleteOption);
            menuButton.addEventListener("click", event => {
                event.stopPropagation();
                const opening = menu.hidden;
                messages.querySelectorAll(".cashly-widget-msg-menu").forEach(item => {
                    item.hidden = true;
                });
                menu.hidden = !opening;
                menuButton.setAttribute("aria-expanded", String(opening));
            });
            menuWrap.append(menuButton, menu);
            bubbleWrap.appendChild(menuWrap);
        }
        content.appendChild(bubbleWrap);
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

    function formatFileSize(size) {
        if (size < 1024 * 1024) return `${Math.max(1, Math.round(size / 1024))} KB`;
        return `${(size / (1024 * 1024)).toFixed(1)} MB`;
    }

    function addUploadedFiles(content, uploads) {
        if (!Array.isArray(uploads) || !uploads.length) return;
        const list = document.createElement("div");
        list.className = "cashly-widget-uploaded-list";
        uploads.forEach(upload => {
            if (!upload) return;
            const card = document.createElement("article");
            card.className = "cashly-widget-uploaded-card";
            const preview = document.createElement("div");
            preview.className = "cashly-widget-uploaded-preview";
            const mime = (upload.mime_type || "").toLowerCase();
            if (mime.startsWith("image/")) {
                const image = document.createElement("img");
                image.src = upload.view_url;
                image.alt = upload.name || "Uploaded bill";
                preview.appendChild(image);
            } else if (mime === "application/pdf") {
                preview.textContent = "PDF";
            } else {
                preview.textContent = "FILE";
            }
            const details = document.createElement("strong");
            details.textContent = upload.description || upload.name || "Uploaded bill";
            const meta = document.createElement("span");
            meta.textContent = upload.amount
                ? `${upload.category || "Expense"} · ${upload.date || "Date unavailable"} · ${formatRupees(upload.amount)} · ${(upload.payment_method || "other").toUpperCase()}`
                : `${formatFileSize(upload.size_bytes || 0)} · ${upload.status || "uploaded"}`;
            const actions = document.createElement("div");
            actions.className = "cashly-widget-uploaded-actions";
            const view = document.createElement("a");
            view.href = upload.view_url;
            view.target = "_blank";
            view.rel = "noopener";
            view.textContent = "View";
            const download = document.createElement("a");
            download.href = upload.download_url;
            download.textContent = "Download";
            actions.append(view, download);
            card.append(preview, details, meta, actions);
            list.appendChild(card);
        });
        content.appendChild(list);
        scrollLatest();
    }

    function addLocalWidgetFiles(row, files) {
        if (!row || !Array.isArray(files) || !files.length) return;
        const bubbleWrap = row.querySelector(".cashly-widget-bubble-wrap");
        if (!bubbleWrap) return;
        const list = document.createElement("div");
        list.className = "cashly-widget-uploaded-list";
        files.forEach(file => {
            const card = document.createElement("article");
            card.className = "cashly-widget-uploaded-card";
            const preview = document.createElement("div");
            preview.className = "cashly-widget-uploaded-preview";
            if (file.type.startsWith("image/")) {
                const image = document.createElement("img");
                image.src = URL.createObjectURL(file);
                image.alt = file.name;
                image.onload = () => URL.revokeObjectURL(image.src);
                preview.appendChild(image);
            } else {
                preview.textContent = file.type === "application/pdf" ? "PDF" : "FILE";
            }
            const details = document.createElement("strong");
            details.textContent = file.name;
            const meta = document.createElement("span");
            meta.textContent = formatFileSize(file.size);
            card.append(preview, details, meta);
            list.appendChild(card);
        });
        bubbleWrap.appendChild(list);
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

    function postWidgetMultipart(url, formData) {
        const progress = document.getElementById("cashlyWidgetUploadProgress");
        const progressBar = document.getElementById("cashlyWidgetUploadProgressBar");
        if (progress) progress.hidden = false;
        if (progressBar) progressBar.value = 0;
        return new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest();
            xhr.open("POST", url, true);
            xhr.setRequestHeader("X-CSRFToken", csrfToken());
            xhr.upload.addEventListener("progress", event => {
                if (event.lengthComputable && progressBar) {
                    progressBar.value = Math.round((event.loaded / event.total) * 100);
                }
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

    function showWidgetConfirmation(title, description, actionLabel, action) {
        const backdrop = document.getElementById("cashlyWidgetConfirm");
        const titleNode = document.getElementById("cashlyWidgetConfirmTitle");
        const descriptionNode = document.getElementById("cashlyWidgetConfirmDescription");
        const confirmButton = document.getElementById("cashlyWidgetConfirmAction");
        const cancelButton = document.getElementById("cashlyWidgetConfirmCancel");
        if (!backdrop || !titleNode || !descriptionNode || !confirmButton || !cancelButton) return;
        titleNode.textContent = title;
        descriptionNode.textContent = description;
        confirmButton.textContent = actionLabel;
        backdrop.hidden = false;
        confirmButton.focus();
        const close = () => {
            backdrop.hidden = true;
            confirmButton.onclick = null;
            cancelButton.onclick = null;
        };
        cancelButton.onclick = close;
        confirmButton.onclick = async () => {
            close();
            await action();
        };
    }

    function showWidgetToast(text, isError = false) {
        let toast = document.getElementById("cashlyWidgetToast");
        if (!toast) {
            toast = document.createElement("div");
            toast.id = "cashlyWidgetToast";
            toast.className = "cashly-widget-toast";
            toast.setAttribute("role", "status");
            toast.setAttribute("aria-live", "polite");
            panel.appendChild(toast);
        }
        toast.textContent = text;
        toast.classList.toggle("is-error", isError);
        toast.hidden = false;
        window.clearTimeout(showWidgetToast.timer);
        showWidgetToast.timer = window.setTimeout(() => { toast.hidden = true; }, 3200);
    }

    async function deleteWidgetMessage(row) {
        const messageId = row?.dataset.messageId;
        if (!messageId) return;
        showWidgetConfirmation(
            "Delete this message?",
            "Only this chat message will be removed. Your financial transactions and receipts will not change.",
            "Delete Message",
            async () => {
                try {
                    const url = deleteUrlTemplate.replace("/0/", `/${messageId}/`);
                    const data = await requestJson(url, {
                        method: "POST",
                        headers: {
                            "Content-Type": "application/json",
                            "X-CSRFToken": csrfToken()
                        },
                        body: "{}"
                    });
                    if (data.deleted) {
                        row.classList.add("is-deleting");
                        window.setTimeout(() => row.remove(), 160);
                        showWidgetToast("Message deleted.");
                    }
                } catch (error) {
                    showWidgetToast(error.message || "Message could not be deleted.", true);
                }
            },
        );
    }

    async function loadHistory() {
        if (historyLoaded) return;
        historyLoaded = true;
        try {
            const data = await requestJson(historyUrl, { headers: { "Accept": "application/json" } });
            if (data.messages.length) {
                data.messages.forEach(item => {
                    const content = addMessage(item.content, item.role, item.created_at, item.id);
                    if (Array.isArray(item.attachments) && item.attachments.length) {
                        addUploadedFiles(content, item.attachments);
                    }
                });
            }
        } catch (error) {
            historyLoaded = false;
            addMessage(error.message || "Chat history could not be loaded.", "assistant");
        }
    }

    async function sendMessage(rawMessage) {
        const message = rawMessage.trim();
        if ((!message && widgetAttachments.length === 0) || sendButton.disabled) return;
        const filesToSend = [...widgetAttachments];
        messages.querySelectorAll(".cashly-widget-actions").forEach(node => node.remove());
        const userRow = addMessage(
            message || `Summarize the uploaded ${widgetAttachments.length === 1 ? "document" : "documents"}.`,
            "user"
        ).closest(".cashly-widget-message");
        addLocalWidgetFiles(userRow, filesToSend);
        input.value = "";
        input.disabled = true;
        sendButton.disabled = true;
        typing.hidden = false;
        scrollLatest();
        try {
            let data;
            if (widgetAttachments.length) {
                const formData = new FormData();
                formData.append("message", message);
                widgetAttachments.forEach(file => formData.append("attachments", file));
                data = await postWidgetMultipart(apiUrl, formData);
            } else {
                data = await requestJson(apiUrl, {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                        "X-CSRFToken": csrfToken()
                    },
                    body: JSON.stringify({ message })
                });
            }
            if (data.user_message_id && userRow) {
                userRow.dataset.messageId = String(data.user_message_id);
                const menuWrap = document.createElement("div");
                menuWrap.className = "cashly-widget-msg-menu-wrap";
                const menuButton = document.createElement("button");
                menuButton.type = "button";
                menuButton.className = "cashly-widget-delete";
                menuButton.textContent = "⋮";
                menuButton.setAttribute("aria-label", "Message options");
                menuButton.setAttribute("aria-expanded", "false");
                const menu = document.createElement("div");
                menu.className = "cashly-widget-msg-menu";
                menu.hidden = true;
                const deleteOption = document.createElement("button");
                deleteOption.type = "button";
                deleteOption.className = "is-danger";
                deleteOption.textContent = "Delete Message";
                deleteOption.addEventListener("click", () => {
                    menu.hidden = true;
                    deleteWidgetMessage(userRow);
                });
                menu.appendChild(deleteOption);
                menuButton.addEventListener("click", event => {
                    event.stopPropagation();
                    const opening = menu.hidden;
                    messages.querySelectorAll(".cashly-widget-msg-menu").forEach(item => { item.hidden = true; });
                    menu.hidden = !opening;
                    menuButton.setAttribute("aria-expanded", String(opening));
                });
                menuWrap.append(menuButton, menu);
                userRow.querySelector(".cashly-widget-bubble-wrap")?.appendChild(menuWrap);
            }
            const assistantContent = addMessage(data.reply, "assistant", null, data.assistant_message_id);
            if (data.data && data.data.transaction_preview) {
                addTransactionPreviewCard(assistantContent, data.data.transaction_preview);
            }
            if (data.confirmation_required) addConfirmationActions(data.confirmation_type);
            if (data.data && Array.isArray(data.data.uploads) && data.data.uploads.length) {
                addUploadedFiles(assistantContent, data.data.uploads);
            }
            if (data.data && Array.isArray(data.data.receipts) && data.data.receipts.length) {
                addUploadedFiles(
                    assistantContent,
                    data.data.receipts.map(receipt => ({
                        name: receipt.filename || "Uploaded receipt",
                        description: receipt.description || receipt.merchant,
                        category: receipt.category,
                        date: receipt.transaction_date || receipt.date,
                        amount: receipt.amount,
                        payment_method: receipt.payment_method,
                        mime_type: receipt.file_type === "pdf"
                            ? "application/pdf"
                            : `image/${receipt.file_type || "jpeg"}`,
                        view_url: receipt.view_url,
                        download_url: receipt.download_url,
                        status: "receipt",
                    }))
                );
            }
        } catch (error) {
            addMessage(error.message || "Cashly could not respond. Please try again.", "assistant");
        } finally {
            typing.hidden = true;
            input.disabled = false;
            sendButton.disabled = false;
            widgetAttachments = [];
            if (attachmentInput) attachmentInput.value = "";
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

    const WidgetSpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    let widgetRecognition = null;
    let widgetRecording = false;
    let widgetFinalTranscript = "";
    let widgetVoiceBaseText = "";
    voiceCancelButton?.addEventListener("click", () => {
        widgetRecognition?.abort?.();
        widgetRecognition?.stop();
        input.value = widgetVoiceBaseText;
        widgetFinalTranscript = "";
        widgetVoiceBaseText = "";
        widgetRecording = false;
        voiceButton?.classList.remove("is-recording");
        voiceCancelButton.hidden = true;
    });
    if (voiceButton) {
        if (!WidgetSpeechRecognition) {
            voiceButton.disabled = true;
            voiceButton.title = "Voice input is not supported by this browser";
        } else {
            voiceButton.addEventListener("click", async () => {
                if (widgetRecording) {
                    widgetRecognition?.stop();
                    widgetRecording = false;
                    voiceButton.classList.remove("is-recording");
                    return;
                }
                if (!navigator.mediaDevices?.getUserMedia) {
                    window.alert("Microphone access is unavailable in this browser.");
                    return;
                }
                try {
                    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
                    stream.getTracks().forEach(track => track.stop());
                    if (!widgetRecognition) {
                        widgetRecognition = new WidgetSpeechRecognition();
                        widgetRecognition.lang = document.documentElement.lang || "en-IN";
                        widgetRecognition.interimResults = true;
                        widgetRecognition.continuous = false;
                        widgetRecognition.addEventListener("start", () => {
                            widgetRecording = true;
                            voiceButton.classList.add("is-recording");
                            if (voiceCancelButton) voiceCancelButton.hidden = false;
                            voiceButton.setAttribute("aria-label", "Stop voice recording");
                        });
                        widgetRecognition.addEventListener("result", event => {
                            let interim = "";
                            for (let i = event.resultIndex; i < event.results.length; i += 1) {
                                const transcript = event.results[i][0].transcript;
                                if (event.results[i].isFinal) widgetFinalTranscript += transcript;
                                else interim += transcript;
                            }
                            input.value = ([widgetVoiceBaseText.trim(), widgetFinalTranscript.trim(), interim.trim()].filter(Boolean).join(" "));
                        });
                        widgetRecognition.addEventListener("end", () => {
                            widgetRecording = false;
                            voiceButton.classList.remove("is-recording");
                            if (voiceCancelButton) voiceCancelButton.hidden = true;
                            voiceButton.setAttribute("aria-label", "Start voice input");
                        });
                        widgetRecognition.addEventListener("error", event => {
                            widgetRecording = false;
                            voiceButton.classList.remove("is-recording");
                            window.alert(
                                event.error === "not-allowed"
                                    ? "Microphone permission was denied. Allow microphone access and try again."
                                    : "Voice recognition could not start.",
                            );
                        });
                    }
                    widgetFinalTranscript = "";
                    widgetVoiceBaseText = input.value.trim();
                    try {
                        widgetRecognition.start();
                    } catch (error) {
                        if (error?.name === "InvalidStateError" && widgetRecording) {
                            widgetRecognition.stop();
                        } else {
                            throw error;
                        }
                    }
                } catch (error) {
                    widgetRecording = false;
                    voiceButton.classList.remove("is-recording");
                    window.alert(
                        error?.name === "NotAllowedError"
                            ? "Microphone permission was denied. Allow microphone access and try again."
                            : "Could not access the microphone.",
                    );
                }
            });
        }
    }

    const widgetDecoration = messages.querySelector(".cashly-widget-decoration");
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (widgetDecoration && !reduceMotion.matches) {
        let widgetParallaxFrame = null;
        let widgetPointerX = 0;
        let widgetPointerY = 0;
        const updateWidgetParallax = () => {
            widgetDecoration.querySelectorAll("[data-depth]").forEach(item => {
                const depth = Number(item.dataset.depth || 1);
                item.style.setProperty("--parallax-x", `${widgetPointerX * depth * 2.5}px`);
                item.style.setProperty("--parallax-y", `${widgetPointerY * depth * 1.8}px`);
            });
            widgetParallaxFrame = null;
        };
        messages.addEventListener("pointermove", event => {
            const rect = messages.getBoundingClientRect();
            widgetPointerX = ((event.clientX - rect.left) / rect.width - 0.5) * 2;
            widgetPointerY = ((event.clientY - rect.top) / rect.height - 0.5) * 2;
            if (!widgetParallaxFrame) {
                widgetParallaxFrame = window.requestAnimationFrame(updateWidgetParallax);
            }
        });
        messages.addEventListener("pointerleave", () => {
            widgetPointerX = 0;
            widgetPointerY = 0;
            if (!widgetParallaxFrame) {
                widgetParallaxFrame = window.requestAnimationFrame(updateWidgetParallax);
            }
        });
    }

    const clearButton = document.getElementById("cashlyWidgetClear");
    if (clearButton && clearUrl) {
        clearButton.addEventListener("click", () => {
            showWidgetConfirmation(
                "Clear Entire Conversation?",
                "This hides all messages in this chat. Your income, expenses, budgets, and receipts will remain unchanged.",
                "Clear Conversation",
                async () => {
                    try {
                        const data = await requestJson(clearUrl, {
                            method: "POST",
                            headers: {
                                "Content-Type": "application/json",
                                "X-CSRFToken": csrfToken(),
                            },
                            body: "{}",
                        });
                        const decoration = messages.querySelector(".cashly-widget-decoration");
                        Array.from(messages.children).forEach(child => {
                            if (child !== typing && child !== decoration) child.remove();
                        });
                        showWidgetToast(data.reply || "Conversation cleared.");
                    } catch (error) {
                        showWidgetToast(error.message || "Conversation could not be cleared.", true);
                    }
                },
            );
        });
    }

    document.addEventListener("click", event => {
        if (!event.target.closest(".cashly-widget-msg-menu-wrap")) {
            messages.querySelectorAll(".cashly-widget-msg-menu").forEach(menu => {
                menu.hidden = true;
                const button = menu.previousElementSibling;
                button?.setAttribute("aria-expanded", "false");
            });
        }
    });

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
    document.getElementById("cashlyWidgetUploadBill")?.addEventListener("click", () => {
        attachmentInput?.click();
    });
    document.querySelectorAll("[data-widget-message]").forEach(button => {
        button.addEventListener("click", () => sendMessage(button.dataset.widgetMessage || ""));
    });
});
