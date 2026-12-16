(() => {
    if (window.lucide) {
        window.lucide.createIcons();
    }

    const themeButtons = document.querySelectorAll("[data-theme-toggle]");
    const savedTheme = window.localStorage.getItem("budgetbee-theme");
    const serverTheme = document.documentElement.dataset.theme;
    const initialTheme = savedTheme === "light" || savedTheme === "dark"
        ? savedTheme
        : serverTheme === "light"
            ? "light"
            : "dark";

    const applyTheme = (theme) => {
        const isDark = theme === "dark";
        document.documentElement.dataset.theme = theme;
        const themeColor = document.querySelector('meta[name="theme-color"]');
        if (themeColor) {
            themeColor.content = isDark ? "#0C100F" : "#F5F7F5";
        }
        themeButtons.forEach((button) => {
            button.setAttribute("aria-pressed", String(isDark));
            button.setAttribute(
                "aria-label",
                `Switch to ${isDark ? "light" : "dark"} mode`
            );
            const icon = button.querySelector("[data-theme-icon]");
            if (icon) {
                icon.innerHTML = isDark
                    ? '<path d="M20.2 15.2A8.5 8.5 0 0 1 8.8 3.8 8.5 8.5 0 1 0 20.2 15.2Z"></path>'
                    : '<circle cx="12" cy="12" r="4"></circle><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"></path>';
            }
        });
    };

    applyTheme(initialTheme);
    themeButtons.forEach((button) => {
        button.addEventListener("click", () => {
            const nextTheme = document.documentElement.dataset.theme === "dark"
                ? "light"
                : "dark";
            window.localStorage.setItem("budgetbee-theme", nextTheme);
            applyTheme(nextTheme);
            const themeUrl = document.body.dataset.profileThemeUrl;
            const csrfInput = document.querySelector('[name="csrfmiddlewaretoken"]');
            if (themeUrl && csrfInput) {
                fetch(themeUrl, {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                        "X-CSRFToken": csrfInput.value
                    },
                    body: JSON.stringify({ theme: nextTheme })
                }).catch(() => {});
            }
        });
    });

    const reducedMotion = window.matchMedia(
        "(prefers-reduced-motion: reduce)"
    ).matches;
    const layout = document.querySelector("[data-app-layout]");
    const sidebarToggle = document.querySelector("[data-sidebar-toggle]");

    if (layout && sidebarToggle) {
        const mobileBreakpoint = window.matchMedia("(max-width: 800px)");
        const applyMobileInitialState = () => {
            if (mobileBreakpoint.matches) {
                layout.classList.add("sidebar-collapsed");
                sidebarToggle.setAttribute("aria-expanded", "false");
                sidebarToggle.setAttribute("aria-label", "Open navigation");
            } else {
                layout.classList.remove("sidebar-collapsed");
                sidebarToggle.setAttribute("aria-expanded", "true");
                sidebarToggle.setAttribute("aria-label", "Collapse navigation");
            }
        };
        applyMobileInitialState();
        if (typeof mobileBreakpoint.addEventListener === "function") {
            mobileBreakpoint.addEventListener("change", applyMobileInitialState);
        } else {
            mobileBreakpoint.addListener(applyMobileInitialState);
        }
        sidebarToggle.addEventListener("click", () => {
            const collapsed = layout.classList.toggle("sidebar-collapsed");
            sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
            sidebarToggle.setAttribute(
                "aria-label",
                collapsed ? "Expand navigation" : "Collapse navigation"
            );
        });
    }

    const profileMenus = document.querySelectorAll(".profile-nav-menu");
    profileMenus.forEach((menu) => {
        menu.addEventListener("toggle", () => {
            if (!menu.open) return;
            profileMenus.forEach((other) => {
                if (other !== menu) other.open = false;
            });
        });
    });
    const navbarProfileMenus = document.querySelectorAll(".navbar-profile-menu");
    navbarProfileMenus.forEach((menu) => {
        menu.addEventListener("toggle", () => {
            if (!menu.open) return;
            navbarProfileMenus.forEach((other) => {
                if (other !== menu) other.open = false;
            });
            profileMenus.forEach((other) => {
                other.open = false;
            });
        });
    });
    document.addEventListener("click", (event) => {
        profileMenus.forEach((menu) => {
            if (!menu.contains(event.target)) menu.open = false;
        });
        document.querySelectorAll(".navbar-profile-menu").forEach((menu) => {
            if (!menu.contains(event.target)) menu.open = false;
        });
    });
    document.addEventListener("keydown", (event) => {
        if (event.key !== "Escape") return;
        profileMenus.forEach((menu) => {
            menu.open = false;
        });
        document.querySelectorAll(".navbar-profile-menu").forEach((menu) => {
            menu.open = false;
        });
    });

    const revealCards = document.querySelectorAll(
        ".stat-card, .analytics-card, .analytics-summary-card, .analytics-panel, "
        + ".table-card, .filter-card, .delete-card, "
        + ".budget-summary-card, .budget-form-card, .budget-delete-card, "
        + ".budget-panel, .budget-category-card, .savings-summary-card, "
        + ".savings-goal-card, .savings-form-card, .savings-empty, "
        + ".budget-empty, .insight-card, .insight-summary"
    );
    revealCards.forEach((card) => card.setAttribute("data-reveal", ""));

    const revealItems = document.querySelectorAll("[data-reveal]");
    if (revealItems.length && !reducedMotion && "IntersectionObserver" in window) {
        document.documentElement.classList.add("ui-motion-ready");
        const revealObserver = new IntersectionObserver((entries, observer) => {
            entries.forEach((entry) => {
                if (entry.isIntersecting) {
                    entry.target.classList.add("is-visible");
                    observer.unobserve(entry.target);
                }
            });
        }, { threshold: 0.12 });
        revealItems.forEach((item) => revealObserver.observe(item));
    }

    const counters = document.querySelectorAll("[data-counter]");
    const numberFormat = new Intl.NumberFormat("en-IN", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
    });

    counters.forEach((counter) => {
        const target = Number(counter.dataset.counter);
        if (!Number.isFinite(target) || reducedMotion) {
            return;
        }

        const duration = 850;
        const startedAt = performance.now();
        counter.textContent = numberFormat.format(0);

        const animate = (now) => {
            const progress = Math.min((now - startedAt) / duration, 1);
            const eased = 1 - Math.pow(1 - progress, 3);
            counter.textContent = numberFormat.format(target * eased);
            if (progress < 1) {
                requestAnimationFrame(animate);
            }
        };

        requestAnimationFrame(animate);
    });

    if (!reducedMotion && window.matchMedia("(pointer: fine)").matches) {
        document.addEventListener("pointermove", (event) => {
            const surface = event.target.closest(".landing-hero, .main-content");
            if (!surface) {
                return;
            }

            const bounds = surface.getBoundingClientRect();
            surface.style.setProperty("--pointer-x", `${event.clientX - bounds.left}px`);
            surface.style.setProperty("--pointer-y", `${event.clientY - bounds.top}px`);
        }, { passive: true });
    }

    if (
        !reducedMotion
        && window.matchMedia("(hover: hover) and (pointer: fine)").matches
    ) {
        const tiltCards = document.querySelectorAll(
            ".stat-card, .analytics-card, .analytics-summary-card, "
            + ".analytics-panel, .budget-summary-card, .budget-panel, "
            + ".budget-category-card, .savings-summary-card, .savings-goal-card, "
            + ".insight-card, .table-card, .filter-card, .delete-card"
        );

        tiltCards.forEach((card) => {
            card.classList.add("tilt-card");
            card.addEventListener("pointermove", (event) => {
                if (event.pointerType === "touch") {
                    return;
                }

                const bounds = card.getBoundingClientRect();
                if (!bounds.width || !bounds.height) {
                    return;
                }

                const x = (event.clientX - bounds.left) / bounds.width;
                const y = (event.clientY - bounds.top) / bounds.height;
                card.style.setProperty("--tilt-x", `${((0.5 - y) * 4).toFixed(2)}deg`);
                card.style.setProperty("--tilt-y", `${((x - 0.5) * 4).toFixed(2)}deg`);
            }, { passive: true });

            card.addEventListener("pointerleave", () => {
                card.style.removeProperty("--tilt-x");
                card.style.removeProperty("--tilt-y");
            }, { passive: true });
        });
    }
})();
