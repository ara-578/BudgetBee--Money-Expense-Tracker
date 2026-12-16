(() => {
    const roaming = document.querySelector("[data-cashly-roaming]");
    if (!roaming) {
        return;
    }

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reducedMotion) {
        return;
    }

    const speech = roaming.querySelector("[data-roaming-speech]");
    const pauseButton = roaming.querySelector("[data-roaming-pause]");
    const activities = [
        ["idle", "Hey! I'm Cashly!"],
        ["running", "Let's save smarter!"],
        ["exercise", "Ready to track your money?"],
        ["dancing", "Your financial buddy is here!"],
        ["celebrating", "Great saving, you did it!"],
        ["sleeping", "Saving my energy... Zzz"],
    ];

    let index = 0;
    let paused = false;
    let timer = null;

    const setActivity = (nextIndex) => {
        if (paused) {
            return;
        }
        index = nextIndex % activities.length;
        const [activity, message] = activities[index];
        roaming.dataset.activity = activity;
        roaming.classList.remove("is-speaking");
        if (speech) {
            window.setTimeout(() => {
                speech.textContent = message;
                roaming.classList.add("is-speaking");
                window.setTimeout(() => roaming.classList.remove("is-speaking"), 3300);
            }, 100);
        }
    };

    const startTimer = () => {
        window.clearInterval(timer);
        timer = window.setInterval(() => setActivity(index + 1), 6500);
    };

    roaming.dataset.activity = "idle";
    startTimer();

    roaming.querySelector("[data-roaming-robot-body]")
        ?.addEventListener("pointerenter", () => setActivity(4), { passive: true });

    pauseButton?.addEventListener("click", () => {
        paused = !paused;
        roaming.classList.toggle("is-paused", paused);
        pauseButton.textContent = paused ? "▶" : "Ⅱ";
        pauseButton.setAttribute(
            "aria-label",
            paused ? "Resume Cashly animations" : "Pause Cashly animations",
        );
        pauseButton.title = paused ? "Resume animations" : "Pause animations";
        if (!paused) {
            setActivity(index);
            startTimer();
        }
    });

    document.addEventListener("visibilitychange", () => {
        if (document.hidden) {
            window.clearInterval(timer);
        } else if (!paused) {
            startTimer();
        }
    });
})();
