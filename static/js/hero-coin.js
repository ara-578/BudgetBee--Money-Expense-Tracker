const canvas = document.querySelector("[data-coin-canvas]");
const stage = document.querySelector("[data-coin-stage]");
let THREE;

if (canvas && stage) {
    initializeCoin();
}

async function initializeCoin() {
    const reducedMotion = window.matchMedia(
        "(prefers-reduced-motion: reduce)"
    ).matches;

    try {
        const context = canvas.getContext("webgl2", {
            alpha: true,
            antialias: true,
            powerPreference: "low-power",
        });
        if (!context) {
            return;
        }

        THREE = await import("three");
        const renderer = new THREE.WebGLRenderer({
            canvas,
            context,
            alpha: true,
            antialias: true,
            powerPreference: "low-power",
        });
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
        renderer.setClearColor(0x000000, 0);
        renderer.outputColorSpace = THREE.SRGBColorSpace;

        const scene = new THREE.Scene();
        const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 30);
        camera.position.set(0, 0, 7.4);

        scene.add(new THREE.AmbientLight(0xfff0cc, 1.8));

        const keyLight = new THREE.DirectionalLight(0xffedb5, 4.2);
        keyLight.position.set(-3.5, 4, 5);
        scene.add(keyLight);

        const rimLight = new THREE.PointLight(0x8be3b0, 18, 12);
        rimLight.position.set(3.2, 1.2, 3.2);
        scene.add(rimLight);

        const warmLight = new THREE.PointLight(0xffc767, 13, 10);
        warmLight.position.set(-3, -2.5, 2.5);
        scene.add(warmLight);

        const sideMaterial = new THREE.MeshPhysicalMaterial({
            color: 0x9a6d25,
            metalness: 0.95,
            roughness: 0.24,
            clearcoat: 0.8,
        });
        const faceMaterial = new THREE.MeshPhysicalMaterial({
            map: createFaceTexture(canvas.dataset.coinEmblem),
            metalness: 0.72,
            roughness: 0.29,
            clearcoat: 0.95,
            clearcoatRoughness: 0.16,
        });
        const rimMaterial = new THREE.MeshStandardMaterial({
            color: 0xf1d17b,
            metalness: 0.96,
            roughness: 0.2,
        });

        const coin = new THREE.Group();
        const body = new THREE.Mesh(
            new THREE.CylinderGeometry(1.48, 1.48, 0.24, 96, 1, false),
            [sideMaterial, faceMaterial, faceMaterial]
        );
        body.rotation.x = Math.PI / 2;
        body.castShadow = true;
        body.receiveShadow = true;
        coin.add(body);

        const frontRim = new THREE.Mesh(
            new THREE.TorusGeometry(1.43, 0.045, 12, 96),
            rimMaterial
        );
        frontRim.position.z = 0.135;
        coin.add(frontRim);

        const backRim = frontRim.clone();
        backRim.position.z = -0.135;
        coin.add(backRim);

        const engravedRing = new THREE.Mesh(
            new THREE.TorusGeometry(1.24, 0.012, 8, 96),
            rimMaterial
        );
        engravedRing.position.z = 0.137;
        coin.add(engravedRing);

        const coinPivot = new THREE.Group();
        coinPivot.add(coin);
        coin.position.x = 0;
        scene.add(coinPivot);

        const satellites = [
            createSatellite(-1.92, 1.12, -0.45, 0.34),
            createSatellite(1.9, -1.02, -0.8, 0.25),
        ];
        satellites.forEach((satellite) => scene.add(satellite));

        const pointer = { x: 0, y: 0 };
        const target = { x: 0, y: 0 };
        let frameId = 0;

        const resize = () => {
            const bounds = stage.getBoundingClientRect();
            if (!bounds.width || !bounds.height) {
                return;
            }
            renderer.setSize(bounds.width, bounds.height, false);
            camera.aspect = bounds.width / bounds.height;
            camera.updateProjectionMatrix();
            if (reducedMotion) {
                renderer.render(scene, camera);
            }
        };

        if ("ResizeObserver" in window) {
            const resizeObserver = new ResizeObserver(resize);
            resizeObserver.observe(stage);
        } else {
            window.addEventListener("resize", resize, { passive: true });
        }
        resize();
        stage.classList.add("has-webgl");

        if (!reducedMotion && window.matchMedia("(pointer: fine)").matches) {
            stage.addEventListener("pointermove", (event) => {
                const bounds = stage.getBoundingClientRect();
                target.x = ((event.clientX - bounds.left) / bounds.width - 0.5) * 0.42;
                target.y = ((event.clientY - bounds.top) / bounds.height - 0.5) * 0.3;
            }, { passive: true });

            stage.addEventListener("pointerleave", () => {
                target.x = 0;
                target.y = 0;
            }, { passive: true });
        }

        let isStageVisible = !("IntersectionObserver" in window);
        const render = (time) => {
            frameId = 0;
            if (document.hidden || !isStageVisible) {
                return;
            }

            pointer.x += (target.x - pointer.x) * 0.035;
            pointer.y += (target.y - pointer.y) * 0.035;

            coinPivot.rotation.y = reducedMotion ? 0.22 : time * 0.0001 + pointer.x;
            coinPivot.rotation.x = pointer.y;
            coin.rotation.z = pointer.y * 0.18;

            satellites.forEach((satellite, index) => {
                if (!reducedMotion) {
                    satellite.rotation.y += index === 0 ? 0.002 : -0.0025;
                    satellite.position.y = satellite.userData.baseY
                        + Math.sin(time * 0.0007 + index * 2) * 0.12;
                }
            });

            renderer.render(scene, camera);
            frameId = window.requestAnimationFrame(render);
        };

        const startRendering = () => {
            if (!reducedMotion && !document.hidden && isStageVisible && !frameId) {
                frameId = window.requestAnimationFrame(render);
            }
        };
        const stopRendering = () => {
            window.cancelAnimationFrame(frameId);
            frameId = 0;
        };

        if (reducedMotion) {
            renderer.render(scene, camera);
        } else {
            if ("IntersectionObserver" in window) {
                const stageObserver = new IntersectionObserver((entries) => {
                    isStageVisible = entries[0].isIntersecting;
                    if (isStageVisible) {
                        startRendering();
                    } else {
                        stopRendering();
                    }
                });
                stageObserver.observe(stage);
            }
            startRendering();
            document.addEventListener("visibilitychange", () => {
                if (document.hidden) {
                    stopRendering();
                } else {
                    startRendering();
                }
            });
        }
    } catch (error) {
        console.warn("BudgetBee 3D coin unavailable; keeping the CSS coin visible.", error);
    }
}

function createSatellite(x, y, z, scale) {
    const group = new THREE.Group();
    const material = new THREE.MeshPhysicalMaterial({
        color: 0xd9b85c,
        metalness: 0.92,
        roughness: 0.25,
        clearcoat: 0.9,
    });
    const disc = new THREE.Mesh(
        new THREE.CylinderGeometry(0.42, 0.42, 0.12, 48, 1, false),
        [material, material, material]
    );
    disc.rotation.x = Math.PI / 2;
    group.add(disc);

    const edge = new THREE.Mesh(
        new THREE.TorusGeometry(0.38, 0.035, 8, 48),
        material
    );
    edge.position.z = 0.07;
    group.add(edge);

    group.position.set(x, y, z);
    group.userData.baseY = y;
    group.scale.setScalar(scale);
    return group;
}

function createFaceTexture(emblemUrl) {
    const size = 512;
    const textureCanvas = document.createElement("canvas");
    textureCanvas.width = size;
    textureCanvas.height = size;
    const context = textureCanvas.getContext("2d");
    const gradient = context.createRadialGradient(220, 170, 35, 256, 256, 330);
    gradient.addColorStop(0, "#f7e6ac");
    gradient.addColorStop(0.48, "#d9b85c");
    gradient.addColorStop(1, "#9a6d25");
    context.fillStyle = gradient;
    context.fillRect(0, 0, size, size);

    context.strokeStyle = "rgba(255, 246, 207, .8)";
    context.lineWidth = 5;
    context.beginPath();
    context.arc(256, 256, 230, 0, Math.PI * 2);
    context.stroke();
    context.strokeStyle = "rgba(107, 77, 29, .72)";
    context.lineWidth = 3;
    context.beginPath();
    context.arc(256, 256, 208, 0, Math.PI * 2);
    context.stroke();

    const seal = context.createRadialGradient(216, 205, 18, 256, 256, 152);
    seal.addColorStop(0, "#286044");
    seal.addColorStop(1, "#123a27");
    context.fillStyle = seal;
    context.beginPath();
    context.arc(256, 250, 145, 0, Math.PI * 2);
    context.fill();
    context.strokeStyle = "#f0d47e";
    context.lineWidth = 4;
    context.beginPath();
    context.arc(256, 250, 129, 0, Math.PI * 2);
    context.stroke();

    const texture = new THREE.CanvasTexture(textureCanvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    texture.anisotropy = 4;

    const emblem = new Image();
    emblem.addEventListener("load", () => {
        context.drawImage(emblem, 124, 118, 264, 264);
        texture.needsUpdate = true;
    });
    emblem.addEventListener("error", () => {
        console.warn("BudgetBee coin emblem could not be loaded.", emblemUrl);
    });
    emblem.src = emblemUrl;

    return texture;
}
