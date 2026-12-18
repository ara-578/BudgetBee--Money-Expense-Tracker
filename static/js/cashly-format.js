(() => {
    function appendInlineText(container, value) {
        const pattern = /(\*\*|__)(.+?)\1|\[([^\]]+)\]\([^)]+\)|(₹\s*[0-9][0-9,]*(?:\.[0-9]{1,2})?|\b(?:INR|Rs\.?)\s*[0-9][0-9,]*(?:\.[0-9]{1,2})?)/gi;
        let lastIndex = 0;
        let match;
        while ((match = pattern.exec(value)) !== null) {
            if (match.index > lastIndex) {
                container.appendChild(document.createTextNode(
                    value.slice(lastIndex, match.index).replace(/[*`_]/g, "")
                ));
            }
            if (match[3]) {
                container.appendChild(document.createTextNode(match[3]));
            } else {
                const strong = document.createElement("strong");
                strong.textContent = (match[2] || match[4]).replace(/[*`_]/g, "");
                container.appendChild(strong);
            }
            lastIndex = pattern.lastIndex;
        }
        if (lastIndex < value.length) {
            container.appendChild(document.createTextNode(
                value.slice(lastIndex).replace(/[*`_]/g, "")
            ));
        }
    }

    function formatBubble(bubble) {
        const text = bubble.textContent || "";
        const fragment = document.createDocumentFragment();
        let list = null;
        let listType = "";

        const sourceLines = text.includes("\n")
            ? text.split(/\r?\n/)
            : text.split(/(?<=[.!?])\s+(?=[A-Z₹])/);

        sourceLines.forEach(rawLine => {
            const line = rawLine.trim();
            if (!line) {
                list = null;
                listType = "";
                return;
            }

            const heading = line.match(/^#{1,6}\s+(.+)$/);
            const emphasizedHeading = line.match(/^\*\*(.+)\*\*$/);
            const bullet = line.match(/^(?:[-*+]|\u2022)\s+(.+)$/);
            const numbered = line.match(/^\d+[.)]\s+(.+)$/);
            if (bullet || numbered) {
                const nextType = numbered ? "ol" : "ul";
                if (!list || listType !== nextType) {
                    list = document.createElement(nextType);
                    if (/^#\d+\s+·/.test((bullet || numbered)[1])) {
                        list.classList.add("cashly-transaction-list");
                    }
                    fragment.appendChild(list);
                    listType = nextType;
                }
                const item = document.createElement("li");
                appendInlineText(item, (bullet || numbered)[1]);
                list.appendChild(item);
                return;
            }

            list = null;
            listType = "";
            const keyValue = line.match(/^([^:]{1,45}):\s*(.+)$/);
            if (keyValue) {
                const row = document.createElement("div");
                row.className = "cashly-response-row";
                const label = document.createElement("span");
                label.className = "cashly-response-label";
                const value = document.createElement("span");
                value.className = "cashly-response-value";
                appendInlineText(label, keyValue[1].trim());
                appendInlineText(value, keyValue[2].trim());
                row.appendChild(label);
                row.appendChild(value);
                fragment.appendChild(row);
                return;
            }

            const block = document.createElement(
                heading || emphasizedHeading ? "h3" : "div"
            );
            if (!heading && !emphasizedHeading) {
                block.className = "cashly-response-line";
            }
            appendInlineText(
                block,
                heading ? heading[1] : emphasizedHeading ? emphasizedHeading[1] : line
            );
            fragment.appendChild(block);
        });

        bubble.replaceChildren(fragment);
        bubble.classList.add("cashly-rich-text");
    }

    window.CashlyFormat = { formatBubble };
})();
