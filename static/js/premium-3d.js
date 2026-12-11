(() => {
    const canvas = document.querySelector("[data-premium-3d]");
    const stage = canvas && canvas.closest("[data-coin-stage]");
    if (!canvas || !stage) {
        return;
    }

    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
        return;
    }

    const coarsePointer = window.matchMedia("(pointer: coarse)").matches;
    const initialize = async () => {
        let THREE;
        try {
            THREE = await import(
                "https://cdn.jsdelivr.net/npm/three@0.169.0/build/three.module.js"
            );
        } catch (error) {
            console.warn("BudgetBee 3D coin unavailable; showing the static fallback.", error);
            return;
        }

        let renderer;
        try {
            renderer = new THREE.WebGLRenderer({
                canvas,
                alpha: true,
                antialias: window.devicePixelRatio < 2,
                powerPreference: "low-power",
            });
        } catch (error) {
            console.warn("WebGL is unavailable; showing the static coin fallback.", error);
            return;
        }

        renderer.setClearColor(0x000000, 0);
        renderer.setPixelRatio(
            Math.min(window.devicePixelRatio || 1, coarsePointer ? 1.25 : 1.75)
        );
        renderer.outputColorSpace = THREE.SRGBColorSpace;
        renderer.toneMapping = THREE.ACESFilmicToneMapping;
        renderer.toneMappingExposure = 1.12;

        const scene = new THREE.Scene();
        scene.environment = createStudioEnvironment(THREE);
        const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 40);
        camera.position.set(0, 0, 5.35);

        scene.add(new THREE.AmbientLight(0xffe6aa, 1.25));
        const keyLight = new THREE.DirectionalLight(0xfff0c2, 4.2);
        keyLight.position.set(-3.8, 4.5, 5);
        scene.add(keyLight);
        const fillLight = new THREE.PointLight(0x9bd5a7, 16, 14);
        fillLight.position.set(3.2, -1.5, 3.5);
        scene.add(fillLight);
        const rimLight = new THREE.PointLight(0xffb83f, 19, 12);
        rimLight.position.set(-3, 1.5, -2.5);
        scene.add(rimLight);

        const coin = new THREE.Group();
        const thickness = 0.22;
        const radius = 1.34;
        const edgeMaterial = new THREE.MeshStandardMaterial({
            color: 0xb7862e,
            metalness: 0.94,
            roughness: 0.24,
            envMapIntensity: 1.65,
        });
        const frontMaterial = new THREE.MeshStandardMaterial({
            color: 0xf3ce79,
            map: createCoinFaceTexture(THREE, false),
            metalness: 0.83,
            roughness: 0.3,
            envMapIntensity: 1.45,
        });
        const backMaterial = new THREE.MeshStandardMaterial({
            color: 0xf0c86c,
            map: createCoinFaceTexture(THREE, true),
            metalness: 0.83,
            roughness: 0.31,
            envMapIntensity: 1.45,
        });
        const body = new THREE.Mesh(
            new THREE.CylinderGeometry(radius, radius, thickness, 192, 1, false),
            [edgeMaterial, frontMaterial, backMaterial]
        );
        body.rotation.x = Math.PI / 2;
        coin.add(body);

        const reededEdge = new THREE.Mesh(
            createReededEdgeGeometry(THREE, radius + 0.004, thickness, 768, 96),
            edgeMaterial
        );
        reededEdge.rotation.x = Math.PI / 2;
        coin.add(reededEdge);

        const rimMaterial = new THREE.MeshStandardMaterial({
            color: 0xffe39a,
            metalness: 0.9,
            roughness: 0.28,
            envMapIntensity: 1.55,
        });
        const innerRimMaterial = new THREE.MeshStandardMaterial({
            color: 0x9a6a22,
            metalness: 0.88,
            roughness: 0.34,
            envMapIntensity: 1.25,
        });
        addCoinRims(THREE, coin, radius, thickness, rimMaterial, innerRimMaterial);

        coin.rotation.set(0, 0, 0);
        scene.add(coin);

        const particleGeometry = createParticles(THREE, coarsePointer ? 28 : 48);
        const particles = new THREE.Points(
            particleGeometry,
            new THREE.PointsMaterial({
                color: 0xf5cf73,
                size: coarsePointer ? 0.022 : 0.026,
                transparent: true,
                opacity: 0.56,
                sizeAttenuation: true,
                depthWrite: false,
            })
        );
        scene.add(particles);

        const pointer = { x: 0 };
        if (!coarsePointer) {
            stage.addEventListener("pointermove", (event) => {
                const bounds = stage.getBoundingClientRect();
                pointer.x = ((event.clientX - bounds.left) / bounds.width - 0.5) * 2;
            }, { passive: true });
            stage.addEventListener("pointerleave", () => {
                pointer.x = 0;
                pointer.y = 0;
            }, { passive: true });
        }

        let visible = true;
        let frameId = 0;
        const resize = () => {
            const width = stage.clientWidth;
            const height = stage.clientHeight;
            if (!width || !height) {
                return;
            }
            renderer.setSize(width, height, false);
            camera.aspect = width / height;
            camera.position.z = width < 520 ? 5.6 : 5.35;
            camera.updateProjectionMatrix();
        };
        window.addEventListener("resize", resize, { passive: true });
        resize();

        const stop = () => {
            if (frameId) {
                window.cancelAnimationFrame(frameId);
                frameId = 0;
            }
        };
        const render = (time) => {
            if (!visible || document.hidden) {
                frameId = 0;
                return;
            }

            coin.rotation.y = time * 0.0002 + pointer.x * 0.1;
            coin.rotation.x = 0;
            coin.rotation.z = 0;
            coin.position.y = Math.sin(time * 0.00075) * 0.105;
            particles.rotation.y = time * 0.000025;
            particles.rotation.x = Math.sin(time * 0.00016) * 0.035;
            keyLight.position.x = -3.8 + Math.sin(time * 0.00035) * 0.45;
            fillLight.position.y = -1.5 + Math.cos(time * 0.00028) * 0.35;

            renderer.render(scene, camera);
            frameId = window.requestAnimationFrame(render);
        };
        const start = () => {
            if (!visible || document.hidden || frameId) {
                return;
            }
            frameId = window.requestAnimationFrame(render);
        };

        if ("IntersectionObserver" in window) {
            const observer = new IntersectionObserver((entries) => {
                visible = entries[0].isIntersecting;
                if (visible) {
                    start();
                } else {
                    stop();
                }
            }, { rootMargin: "120px", threshold: 0 });
            observer.observe(stage);
        }
        document.addEventListener("visibilitychange", () => {
            if (document.hidden) {
                stop();
            } else {
                start();
            }
        });
        canvas.addEventListener("webglcontextlost", (event) => {
            event.preventDefault();
            canvas.classList.remove("is-ready");
            visible = false;
            stop();
        });
        canvas.addEventListener("webglcontextrestored", () => {
            visible = true;
            canvas.classList.add("is-ready");
            start();
        });

        canvas.classList.add("is-ready");
        start();
    };

    if ("IntersectionObserver" in window) {
        const loader = new IntersectionObserver((entries) => {
            if (entries[0].isIntersecting) {
                loader.disconnect();
                initialize();
            }
        }, { rootMargin: "180px", threshold: 0 });
        loader.observe(stage);
    } else {
        initialize();
    }
})();

function createStudioEnvironment(THREE) {
    const source = document.createElement("canvas");
    source.width = 512;
    source.height = 256;
    const context = source.getContext("2d");
    const background = context.createLinearGradient(0, 0, 0, source.height);
    background.addColorStop(0, "#514326");
    background.addColorStop(0.23, "#18211a");
    background.addColorStop(0.5, "#756037");
    background.addColorStop(0.68, "#172019");
    background.addColorStop(1, "#392a17");
    context.fillStyle = background;
    context.fillRect(0, 0, source.width, source.height);

    const softbox = context.createLinearGradient(105, 0, 185, 0);
    softbox.addColorStop(0, "rgba(255,255,255,0)");
    softbox.addColorStop(0.45, "rgba(255,245,205,0.78)");
    softbox.addColorStop(1, "rgba(255,255,255,0)");
    context.fillStyle = softbox;
    context.fillRect(96, 0, 90, source.height);
    context.fillStyle = "rgba(186, 218, 179, 0.4)";
    context.fillRect(346, 22, 24, 152);

    const texture = createCanvasTexture(THREE, source);
    texture.mapping = THREE.EquirectangularReflectionMapping;
    return texture;
}

function createCoinFaceTexture(THREE, reverse) {
    const source = document.createElement("canvas");
    source.width = 768;
    source.height = 768;
    const context = source.getContext("2d");
    const center = 384;
    const gold = context.createRadialGradient(252, 220, 20, center, center, 540);
    gold.addColorStop(0, "#fff0b0");
    gold.addColorStop(0.35, "#e6c46c");
    gold.addColorStop(0.7, "#bd8d35");
    gold.addColorStop(1, "#704719");
    context.fillStyle = gold;
    context.fillRect(0, 0, source.width, source.height);

    context.lineCap = "round";
    drawFaceCircle(context, center, 354, "rgba(255,244,198,.88)", 8);
    drawFaceCircle(context, center, 338, "rgba(101,68,21,.78)", 4);
    drawFaceCircle(context, center, 312, "rgba(255,238,172,.72)", 3);
    drawFaceCircle(context, center, 270, "rgba(114,76,23,.68)", 3);
    drawFaceCircle(context, center, 250, "rgba(255,240,186,.58)", 2);

    for (let index = 0; index < 72; index += 1) {
        const angle = (index / 72) * Math.PI * 2;
        const inner = index % 6 === 0 ? 318 : 326;
        const outer = 334;
        context.beginPath();
        context.moveTo(
            center + Math.cos(angle) * inner,
            center + Math.sin(angle) * inner
        );
        context.lineTo(
            center + Math.cos(angle) * outer,
            center + Math.sin(angle) * outer
        );
        context.lineWidth = index % 6 === 0 ? 4 : 2;
        context.strokeStyle = "rgba(255,244,198,.78)";
        context.stroke();
    }

    const seal = context.createRadialGradient(326, 302, 8, center, center, 230);
    seal.addColorStop(0, "rgba(255,242,190,.48)");
    seal.addColorStop(1, "rgba(124,80,22,.24)");
    context.fillStyle = seal;
    context.beginPath();
    context.arc(center, center, 228, 0, Math.PI * 2);
    context.fill();
    drawFaceCircle(context, center, 228, "rgba(255,239,181,.74)", 4);

    const emblem = new Path2D();
    emblem.roundRect(258, 298, 252, 148, 29);
    context.save();
    context.lineJoin = "round";
    context.lineWidth = 19;
    context.strokeStyle = "rgba(104,67,18,.72)";
    context.stroke(emblem);
    context.translate(-3, -4);
    context.lineWidth = 12;
    context.strokeStyle = "rgba(255,242,190,.9)";
    context.stroke(emblem);
    context.restore();

    const trend = new Path2D();
    trend.moveTo(292, 408);
    trend.lineTo(345, 369);
    trend.lineTo(388, 390);
    trend.lineTo(466, 320);
    trend.moveTo(428, 320);
    trend.lineTo(466, 320);
    trend.lineTo(466, 358);
    context.save();
    context.lineCap = "round";
    context.lineJoin = "round";
    context.lineWidth = 20;
    context.strokeStyle = "rgba(111,72,18,.82)";
    context.stroke(trend);
    context.translate(-3, -4);
    context.lineWidth = 12;
    context.strokeStyle = "rgba(255,246,207,.96)";
    context.stroke(trend);
    context.restore();

    context.textAlign = "center";
    context.textBaseline = "middle";
    context.font = reverse
        ? "700 40px Georgia, serif"
        : "700 52px Georgia, serif";
    context.fillStyle = "rgba(79,48,13,.94)";
    context.fillText(reverse ? "GROW WITH INTENT" : "BUDGETBEE", center, 538);
    context.font = "600 24px Georgia, serif";
    context.fillStyle = "rgba(255,242,190,.86)";
    context.fillText(reverse ? "BUDGETBEE" : "SMARTER FINANCES", center, 572);

    const rotatedSource = document.createElement("canvas");
    rotatedSource.width = source.height;
    rotatedSource.height = source.width;
    const rotatedContext = rotatedSource.getContext("2d");
    rotatedContext.translate(0, rotatedSource.height);
    rotatedContext.rotate(-Math.PI / 2);
    rotatedContext.drawImage(source, 0, 0);

    const texture = createCanvasTexture(THREE, rotatedSource);
    texture.anisotropy = 8;
    return texture;
}

function createCanvasTexture(THREE, source) {
    const uploadSource = document.createElement("canvas");
    uploadSource.width = source.width;
    uploadSource.height = source.height;
    const uploadContext = uploadSource.getContext("2d");
    uploadContext.translate(0, source.height);
    uploadContext.scale(1, -1);
    uploadContext.drawImage(source, 0, 0);

    const texture = new THREE.CanvasTexture(uploadSource);
    texture.flipY = false;
    texture.colorSpace = THREE.SRGBColorSpace;
    return texture;
}

function drawFaceCircle(context, center, radius, color, width) {
    context.beginPath();
    context.arc(center, center, radius, 0, Math.PI * 2);
    context.lineWidth = width;
    context.strokeStyle = color;
    context.stroke();
}

function createReededEdgeGeometry(THREE, radius, thickness, segments, grooves) {
    const positions = [];
    const indices = [];
    for (let index = 0; index <= segments; index += 1) {
        const angle = (index / segments) * Math.PI * 2;
        const ridgedRadius = radius + Math.cos(angle * grooves) * 0.006;
        const x = Math.cos(angle) * ridgedRadius;
        const z = Math.sin(angle) * ridgedRadius;
        positions.push(x, -thickness / 2, z, x, thickness / 2, z);
        if (index < segments) {
            const lower = index * 2;
            const upper = lower + 1;
            indices.push(lower, upper, lower + 2, upper, upper + 2, lower + 2);
        }
    }

    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute(
        "position",
        new THREE.Float32BufferAttribute(positions, 3)
    );
    geometry.setIndex(indices);
    geometry.computeVertexNormals();
    return geometry;
}

function addCoinRims(THREE, coin, radius, thickness, highlight, shadow) {
    const rimOffset = thickness / 2 + 0.006;
    [1, -1].forEach((side) => {
        const faceRim = new THREE.Mesh(
            new THREE.RingGeometry(radius - 0.09, radius - 0.025, 160),
            highlight
        );
        faceRim.position.z = side * rimOffset;
        if (side < 0) {
            faceRim.rotation.y = Math.PI;
        }
        coin.add(faceRim);

        const innerRim = new THREE.Mesh(
            new THREE.RingGeometry(radius - 0.145, radius - 0.135, 160),
            shadow
        );
        innerRim.position.z = side * (rimOffset + 0.0005);
        if (side < 0) {
            innerRim.rotation.y = Math.PI;
        }
        coin.add(innerRim);
    });
}

function createParticles(THREE, count) {
    const positions = [];
    for (let index = 0; index < count; index += 1) {
        const angle = Math.random() * Math.PI * 2;
        const distance = 1.48 + Math.random() * 1.02;
        positions.push(
            Math.cos(angle) * distance,
            (Math.random() - 0.5) * 3.6,
            (Math.random() - 0.5) * 1.2
        );
    }

    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute(
        "position",
        new THREE.Float32BufferAttribute(positions, 3)
    );
    return geometry;
}
