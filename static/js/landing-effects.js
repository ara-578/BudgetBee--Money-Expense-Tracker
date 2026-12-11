(() => {
    const reducedMotion = window.matchMedia(
        "(prefers-reduced-motion: reduce)"
    ).matches;
    const gsap = window.gsap;
    const ScrollTrigger = window.ScrollTrigger;

    if (reducedMotion || !gsap || !ScrollTrigger) {
        return;
    }

    gsap.registerPlugin(ScrollTrigger);

    const hero = document.querySelector(".premium-hero");
    const coinStage = document.querySelector("[data-coin-stage]");

    if (hero && coinStage) {
        gsap.to(coinStage, {
            yPercent: 12,
            ease: "none",
            scrollTrigger: {
                trigger: hero,
                start: "top top",
                end: "bottom top",
                scrub: 0.8,
            },
        });
    }

    gsap.utils.toArray("[data-depth]").forEach((element) => {
        const depth = Number(element.dataset.depth);
        const section = element.closest("section");
        if (!section || !Number.isFinite(depth)) {
            return;
        }

        gsap.to(element, {
            y: () => Math.round(depth * 52),
            ease: "none",
            scrollTrigger: {
                trigger: section,
                start: "top bottom",
                end: "bottom top",
                scrub: 1,
            },
        });
    });

    const showcaseImage = document.querySelector(".showcase-image-wrap img");
    const showcase = document.querySelector(".landing-showcase");
    if (showcaseImage && showcase) {
        gsap.fromTo(
            showcaseImage,
            { scale: 1.08 },
            {
                scale: 1,
                ease: "none",
                scrollTrigger: {
                    trigger: showcase,
                    start: "top bottom",
                    end: "center center",
                    scrub: 1,
                },
            }
        );
    }

    const heroBackground = document.querySelector(".hero-background img");
    if (hero && heroBackground) {
        gsap.to(heroBackground, {
            yPercent: -7,
            ease: "none",
            scrollTrigger: {
                trigger: hero,
                start: "top top",
                end: "bottom top",
                scrub: 1.4,
            },
        });
    }

    gsap.utils.toArray(
        ".landing-intro, .landing-feature-card, .landing-showcase, "
        + ".monthly-glance, .landing-tool-card, .landing-closing"
    ).forEach((element, index) => {
        gsap.fromTo(
            element,
            { y: 38 + (index % 3) * 8, opacity: 0.72 },
            {
                y: 0,
                opacity: 1,
                duration: 0.9,
                ease: "power2.out",
                scrollTrigger: {
                    trigger: element,
                    start: "top 88%",
                    once: true,
                },
            }
        );
    });

    if (window.matchMedia("(pointer: fine)").matches) {
        gsap.utils.toArray(
            ".landing-feature-card, .landing-tool-card, "
            + ".monthly-glance-card, "
            + ".button"
        ).forEach((element) => {
            element.addEventListener("pointermove", (event) => {
                const bounds = element.getBoundingClientRect();
                const x = (event.clientX - bounds.left) / bounds.width - 0.5;
                const y = (event.clientY - bounds.top) / bounds.height - 0.5;
                gsap.to(element, {
                    rotateX: y * -5,
                    rotateY: x * 6,
                    y: -3,
                    duration: 0.25,
                    overwrite: true,
                    transformPerspective: 900,
                });
            }, { passive: true });

            element.addEventListener("pointerleave", () => {
                gsap.to(element, {
                    rotateX: 0,
                    rotateY: 0,
                    y: 0,
                    duration: 0.45,
                    overwrite: true,
                });
            }, { passive: true });
        });
    }
})();
